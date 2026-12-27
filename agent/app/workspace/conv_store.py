"""会话与消息存储：coach_conversation + coach_message（窄热表）+ coach_message_extra（垂直副表）。

设计要点：
- 所有单条读写 WHERE 必带 AND user_id = :auth_uid 防水平越权；
- append_message 短事务内 FOR UPDATE 锁父会话行分配 seq，client_message_id 空串强转 NULL；
- 流式中断重发自愈：重复 client_message_id 若无后续 assistant 消息（且外层生成锁已释放），复用原 user 消息续跑；
- LLM 热路径 list_messages(include_extra=False) 只查窄热表 coach_message，绝不 JOIN coach_message_extra；
- feedback 列直接融合在 coach_message 中，淘汰 .feedback.json。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.exc import IntegrityError

from ..db.engine import fmt_utc_iso, session_scope
from ..db.models import CoachConversation, CoachMessage, CoachMessageExtra, CoachStage1Pending
from .sandbox import ConversationBusyError, validate_conv_id, validate_user_id

FEEDBACK_VALUES = ("up", "down")


def _conv_to_dict(row: CoachConversation) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "title": row.title,
        "incognito": bool(row.incognito),
        "messageCount": int(row.message_count or 0),
        "lastSeq": int(row.last_seq or 0),
        "modeStartSeq": int(row.mode_start_seq or 0),
        "extractWatermark": int(row.extract_watermark or 0),
        "compactSummary": row.compact_summary or "",
        "compactUntilSeq": int(row.compact_until_seq or 0),
        "lastMessageAt": fmt_utc_iso(row.last_message_at),
        "createdAt": fmt_utc_iso(row.created_at),
    }
    if row.task_state is not None:
        out["taskState"] = row.task_state
    return out


def _msg_to_dict(msg: CoachMessage, extra: CoachMessageExtra | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": int(msg.seq),
        "seq": int(msg.seq),
        "role": msg.role,
        "content": msg.content,
        "status": msg.status,
        "steps": list(extra.steps) if (extra is not None and isinstance(extra.steps, list)) else [],
        "notices": list(extra.notices) if (extra is not None and isinstance(extra.notices, list)) else [],
        "actionCards": list(extra.action_cards) if (extra is not None and isinstance(extra.action_cards, list)) else [],
        "clientMessageId": msg.client_message_id,
        "incognito": bool(msg.incognito),
        "elapsedMs": int(msg.elapsed_ms) if msg.elapsed_ms is not None else None,
        "usage": extra.usage_json if (extra is not None and extra.usage_json) else None,
        "feedback": msg.feedback,
        "createdAt": fmt_utc_iso(msg.created_at),
    }
    if msg.trace_id is not None:
        out["traceId"] = msg.trace_id
    return out


async def list_conversations(user_id: int, limit: int = 50) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    lim = max(1, min(int(limit), 100))
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachConversation)
                .where(CoachConversation.user_id == uid)
                .order_by(CoachConversation.last_message_at.desc(), CoachConversation.id.desc())
                .limit(lim)
            )
        ).scalars().all()
        return [_conv_to_dict(r) for r in rows]


async def get_conversation(user_id: int, conv_id: str) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachConversation).where(
                    CoachConversation.id == cid,
                    CoachConversation.user_id == uid,
                )
            )
        ).scalar_one_or_none()
        return _conv_to_dict(row) if row is not None else None


async def create_conversation(
    user_id: int,
    *,
    title: str = "新对话",
    incognito: bool = False,
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    cid = uuid.uuid4().hex
    clean_title = (title or "新对话").strip()[:60] or "新对话"

    async with session_scope() as session:
        await session.execute(
            mysql_insert(CoachConversation).values(
                id=cid,
                user_id=uid,
                title=clean_title,
                incognito=1 if incognito else 0,
                message_count=0,
                last_seq=0,
                mode_start_seq=0,
                extract_watermark=0,
                compact_summary="",
                compact_until_seq=0,
                task_state=None,
                last_message_at=func.utc_timestamp(3),
                created_at=func.utc_timestamp(3),
            )
        )
        row = (
            await session.execute(
                select(CoachConversation).where(
                    CoachConversation.id == cid,
                    CoachConversation.user_id == uid,
                )
            )
        ).scalar_one()
        return _conv_to_dict(row)


async def rename_conversation(user_id: int, conv_id: str, title: str) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    clean_title = (title or "").strip()[:60] or "新对话"
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachConversation)
                .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        row.title = clean_title
        await session.flush()
        return _conv_to_dict(row)


async def set_incognito(user_id: int, conv_id: str, incognito: bool) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    target_val = 1 if incognito else 0
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachConversation)
                .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        if int(row.incognito) != target_val:
            row.mode_start_seq = int(row.last_seq or 0)
            row.task_state = None
        row.incognito = target_val
        await session.flush()
        return _conv_to_dict(row)


async def delete_conversation(user_id: int, conv_id: str) -> bool:
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    async with session_scope() as session:
        exists = (
            await session.execute(
                select(CoachConversation.id)
                .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if exists is None:
            return False

        await session.execute(
            delete(CoachMessageExtra).where(
                CoachMessageExtra.conv_id == cid,
                CoachMessageExtra.user_id == uid,
            )
        )
        await session.execute(
            delete(CoachMessage).where(
                CoachMessage.conv_id == cid,
                CoachMessage.user_id == uid,
            )
        )
        await session.execute(
            delete(CoachStage1Pending).where(
                CoachStage1Pending.conv_id == cid,
                CoachStage1Pending.user_id == uid,
            )
        )
        await session.execute(
            delete(CoachConversation).where(
                CoachConversation.id == cid,
                CoachConversation.user_id == uid,
            )
        )
        return True


async def list_messages(
    user_id: int,
    conv_id: str,
    *,
    after_seq: int = 0,
    limit: int = 100,
    oldest_first: bool = False,
    exclude_private: bool = False,
    only_private: bool = False,
    include_extra: bool = False,
) -> list[dict[str, Any]]:
    """按 seq 升序读取单会话消息；默认 include_extra=False 仅查窄热表，绝不 JOIN coach_message_extra。"""
    if exclude_private and only_private:
        raise ValueError("exclude_private 与 only_private 不能同时为 True")
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    count = max(1, min(int(limit), 500))

    async with session_scope() as session:
        filters = [
            CoachMessage.user_id == uid,
            CoachMessage.conv_id == cid,
            CoachMessage.seq > int(after_seq),
        ]
        if exclude_private:
            filters.append(CoachMessage.incognito == 0)
        elif only_private:
            filters.append(CoachMessage.incognito == 1)

        order_col = CoachMessage.seq.asc() if oldest_first else CoachMessage.seq.desc()

        if include_extra:
            stmt = (
                select(CoachMessage, CoachMessageExtra)
                .outerjoin(CoachMessageExtra, CoachMessageExtra.message_id == CoachMessage.id)
                .where(*filters)
                .order_by(order_col)
                .limit(count)
            )
            pairs = (await session.execute(stmt)).all()
            items = [_msg_to_dict(m, ex) for m, ex in pairs]
        else:
            stmt = (
                select(CoachMessage)
                .where(*filters)
                .order_by(order_col)
                .limit(count)
            )
            msgs = (await session.execute(stmt)).scalars().all()
            items = [_msg_to_dict(m, None) for m in msgs]

    return items if oldest_first else items[::-1]


def _normalize_client_message_id(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = str(raw).strip()
    return cleaned[:64] if cleaned else None


async def append_message(
    user_id: int,
    conv_id: str,
    *,
    role: str,
    content: str,
    status: str = "completed",
    steps: list[dict[str, Any]] | None = None,
    notices: list[dict[str, Any]] | None = None,
    action_cards: list[dict[str, Any]] | None = None,
    client_message_id: str | None = None,
    elapsed_ms: int | None = None,
    usage: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """短事务向单会话追加消息（FOR UPDATE 锁父行分配 seq；支持重复 client_message_id 中断自愈）。"""
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    clean_cmid = _normalize_client_message_id(client_message_id)
    has_extra = bool(steps or notices or action_cards or usage)

    is_incognito = False
    reused = False
    msg_dict: dict[str, Any]

    async with session_scope() as session:
        conv = (
            await session.execute(
                select(CoachConversation)
                .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if conv is None:
            raise KeyError(f"会话不存在：{cid}")

        is_incognito = bool(conv.incognito)

        # 重复 client_message_id 检测与流式中断自愈
        if role == "user" and clean_cmid is not None:
            existing = (
                await session.execute(
                    select(CoachMessage).where(
                        CoachMessage.conv_id == cid,
                        CoachMessage.user_id == uid,
                        CoachMessage.client_message_id == clean_cmid,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                has_reply = (
                    await session.execute(
                        select(CoachMessage.id)
                        .where(
                            CoachMessage.conv_id == cid,
                            CoachMessage.user_id == uid,
                            CoachMessage.role == "assistant",
                            CoachMessage.seq > existing.seq,
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if has_reply is not None:
                    raise ConversationBusyError("该消息已收到，请刷新会话查看结果")
                # 流式中断重发自愈：无后续 assistant 消息且当前已拿到生成锁 -> 复用原 user 消息续跑
                reused = True
                msg_dict = _msg_to_dict(existing, None)

        if not reused:
            next_seq = int(conv.last_seq or 0) + 1
            msg_row = CoachMessage(
                conv_id=cid,
                user_id=uid,
                seq=next_seq,
                role=str(role)[:16],
                content=content,
                status=str(status or "completed")[:16],
                client_message_id=clean_cmid,
                incognito=1 if is_incognito else 0,
                elapsed_ms=int(elapsed_ms) if elapsed_ms is not None else None,
                trace_id=str(trace_id)[:64] if trace_id is not None else None,
                feedback=None,
                created_at=func.utc_timestamp(3),
            )
            session.add(msg_row)
            try:
                await session.flush()
            except IntegrityError as exc:
                raise ConversationBusyError("该消息已收到，请刷新会话查看结果") from exc

            extra_row: CoachMessageExtra | None = None
            if has_extra:
                extra_row = CoachMessageExtra(
                    message_id=msg_row.id,
                    conv_id=cid,
                    user_id=uid,
                    steps=steps if steps else None,
                    notices=notices if notices else None,
                    action_cards=action_cards if action_cards else None,
                    usage_json=usage if usage else None,
                )
                session.add(extra_row)

            conv.last_seq = next_seq
            conv.message_count = int(conv.message_count or 0) + 1
            conv.last_message_at = func.utc_timestamp(3)
            if role == "user" and conv.title in ("新对话", "") and content.strip():
                conv.title = " ".join(content.strip().split())[:28]

            await session.flush()
            await session.refresh(msg_row)
            msg_dict = _msg_to_dict(msg_row, extra_row)

    if role == "user" and not is_incognito and not reused:
        from .lifecycle import mark_user_dirty

        await mark_user_dirty(uid)

    return msg_dict


async def update_compaction(user_id: int, conv_id: str, summary: str, until_seq: int) -> None:
    """保存会话内 /compact 滚动折叠摘要（仅在超上下文预算时触发，保护 Prefix Cache）。"""
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    async with session_scope() as session:
        await session.execute(
            update(CoachConversation)
            .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
            .values(
                compact_summary=(summary or "").strip()[:2400],
                compact_until_seq=int(until_seq),
            )
        )


async def update_task_state(user_id: int, conv_id: str, task_state: dict[str, Any] | None) -> None:
    """持久化会话级任务态（如活跃商城领域、候选商品有序列表与已选商品）。"""
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    async with session_scope() as session:
        await session.execute(
            update(CoachConversation)
            .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
            .values(task_state=task_state if task_state else None)
        )


async def clear_task_state_if_matches(user_id: int, conv_id: str, task_id: str) -> bool:
    """按 taskId 条件清空会话 task_state（行锁校验），防止旧订单回调误删用户新开的任务态。"""
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    clean_tid = str(task_id or "").strip()
    if not clean_tid:
        return False
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachConversation)
                .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None or not isinstance(row.task_state, dict):
            return False
        if str(row.task_state.get("taskId") or "").strip() != clean_tid:
            return False
        row.task_state = None
        await session.flush()
        return True


async def get_feedback_map(user_id: int, conv_id: str) -> dict[str, str]:
    """读取整段会话的反馈映射 `{seq(str): rating}`（直读 coach_message.feedback）。"""
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachMessage.seq, CoachMessage.feedback).where(
                    CoachMessage.conv_id == cid,
                    CoachMessage.user_id == uid,
                    CoachMessage.feedback.is_not(None),
                )
            )
        ).all()
        return {
            str(int(seq)): str(fb)
            for seq, fb in rows
            if str(fb) in FEEDBACK_VALUES
        }


async def set_message_feedback(
    user_id: int,
    conv_id: str,
    seq: int,
    rating: str | None,
) -> dict[str, str]:
    """给某条 assistant 消息打赞或踩；rating=None 取消反馈。"""
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    if rating is not None and rating not in FEEDBACK_VALUES:
        raise ValueError(f"非法的反馈类型：{rating!r}")

    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachMessage)
                .where(
                    CoachMessage.conv_id == cid,
                    CoachMessage.user_id == uid,
                    CoachMessage.seq == int(seq),
                    CoachMessage.role == "assistant",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise KeyError(f"消息不存在或不支持反馈：seq={seq}")
        row.feedback = rating
        await session.flush()

    return await get_feedback_map(uid, cid)
