"""后台两阶段闲置记忆整理流水线（MySQL 8 + Redis 7 分布式多实例协调版）。

架构要点：
1. 增量脏队列走 Redis `dirty_users` ZSET + `dirty_ver:{uid}` Lua 无竞态收尾，配合每 30 分钟 MySQL 扫漏兜底防 Redis 重启丢队列；
2. 后台 Worker 抢锁（`worker:lock:{uid}` NX EX 70）与配额（`quota:{s1|s2}:{uid}:{yyyyMMdd}`）遇 Redis 故障严格 Fail-Closed；
3. Stage 2 原子 CAS：`INSERT IGNORE` + `UPDATE coach_user_meta SET notes_revision = notes_revision + 1 WHERE user_id = ? AND notes_revision = :expected_rev`（0 行直接 ROLLBACK），LLM 调用全程零 DB 连接占用；
4. Stage 2 连续失败 3 次移入独立死信表 `coach_stage1_failed`（无 `(user_id, conv_id)` 唯一键，不锁死该会话后续提取）；
5. 每日低峰淘汰使用 `idx_status_expires` 与覆盖索引 `idx_status_user`（`HAVING COUNT(*) > 30`）按单用户小事务执行，并同步分批清 >7 天终态票据与 >30 天拒绝记录。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from ..actions.ticket_store import cleanup_expired_tickets
from ..config import settings
from ..db.engine import session_scope
from ..db.models import (
    CoachConversation,
    CoachNote,
    CoachStage1Failed,
    CoachStage1Pending,
    CoachUserMeta,
)
from ..db.redis_client import (
    RedisUnavailableError,
    acquire_daily_sweep_lock,
    acquire_worker_lock,
    enqueue_dirty_user,
    finalize_dirty_user,
    get_dirty_user_ver,
    get_dirty_users_map,
    get_ready_dirty_users,
    release_daily_sweep_lock,
    release_worker_lock,
)
from ..engine.hooks import validate_note_content
from .conv_store import get_conversation, list_conversations, list_messages
from .health_store import add_proposal, read_health
from .memory_store import (
    cleanup_expired_rejected_notes,
    ensure_user_meta,
    get_daily_consolidate_count,
    get_daily_extract_count,
    get_extract_watermark,
    get_notes_revision,
    get_recent_rejected_notes,
    increment_daily_consolidate_count,
    increment_daily_extract_count,
    make_slug,
    read_index,
    record_session_summary,
    retire_note_in_session,
    retire_stale_notes,
    save_note_in_session,
    search_notes,
    set_extract_watermark,
)
from .models import ALLOWED_NOTE_TYPES
from .sandbox import utcnow, validate_user_id

logger = logging.getLogger(__name__)

MAX_STAGE2_ATTEMPTS = 3

STAGE1_SYSTEM = """你是悦动 AI 运动教练的后台记忆提取员（Stage 1）。
请阅读用户一段已经结束的对话，只提炼“后端业务数据库查不到、但未来多轮对话有价值”的稳定信息。

四类允许提取的笔记（必须是用户本人的情况，帮亲友/父母问的一律忽略！）：
- profile：作息习惯、运动喜好、回答风格偏好（不含身高体重/体能基础、长期可用器械与伤病红线）
- feedback：用户纠正或否定过的排课/建议习惯（必须写清 why 原话原因 和 how_to_apply 适用边界）
- goal：带期限的阶段运动目标
- episode：近期体感反馈或临时日程（如跑完小腿紧、本周出差没带器械，带 expires YYYY-MM-DD）

严格排除清单（绝对禁止提取）：
- 积分、排名、连签天数、运动打卡记录与时长、优惠券、订单、商品价格库存
- 一次性任务或普通科普、密码/Token/手机号/邮箱/身份证
- 非用户本人（帮父母/朋友/同事问的）
- 对话中已标注「[system_notice] 本轮已即时处理记忆」的内容（快通道已当场记入或淡出，严禁重复提取）
- 「用户近期主动撤销/删除清单」中的主题（用户刚明确拒绝过，严禁再次提取）

如果用户提到了本人新的伤病、疼痛禁忌、旧伤康复，或与已有健康档案不同的基础体能画像、长期可用器械增删，放进 health_signals（不要放进 candidates，绝不直接改健康档案）。
只输出严格 JSON：
{
  "candidates": [
    {"type":"profile|feedback|goal|episode","title":"不超过20字","hook":"一句钩子","body":"详细内容","why":"用户原话或触发原因","how_to_apply":"下次怎么套用","expires":null}
  ],
  "health_signals": [
    {"kind":"add|update|resolve","part":"部位(纯条件/器械变更可留空)","description":"情况描述","forbidden_actions":[],"safe_alternatives":[],"basic_info":"","equipment":[],"remove_equipment":[]}
  ],
  "session_summary": "不超过60字的本次对话主题与进展简述"
}
没有新信息时 candidates 和 health_signals 输出空数组。"""

STAGE2_SYSTEM = """你是悦动 AI 运动教练的记忆整合员（Stage 2）。
你会看到该用户当前的 MEMORY.md 目录页、可能相关的已有手记完整正文、近期被用户撤销/删除清单，以及新提取的候选条目 candidates。
请做增量去重与整合，输出要执行的操作列表 ops：
- add：真正新增且与目录、相关完整正文均不重复的条目（严禁重新 add 近期被用户撤销/删除的主题）；
- update：补充或修正已有 slug（含相关完整正文中的长尾条目），必须保留原文中仍有效的旧细节，仅做增量补充或修正，严禁丢失未过时信息；
- retire：某条旧 slug 已被新事实取代。
如果候选都已存在、属于已撤销主题或毫无长期价值，输出 {"ops":[]}。
只输出严格 JSON：
{"ops":[{"op":"add|update|retire","slug":"update/retire时必填已有slug","type":"profile|feedback|goal|episode","title":"...","hook":"...","body":"...","why":"...","how_to_apply":"...","expires":null}]}"""


async def mark_user_dirty(
    user_id: int,
    *,
    ready_at: float | None = None,
    bump_epoch: bool = True,
) -> None:
    """将活跃用户登记到 Redis 增量脏队列（Fail-Open；Redis 故障由每 30 分钟 MySQL 扫漏兜底）。"""
    uid = int(user_id)
    if uid <= 0:
        return
    target_ts = float(
        ready_at
        if ready_at is not None
        else (utcnow().timestamp() + max(1, settings.memory_idle_minutes) * 60.0)
    )
    await enqueue_dirty_user(uid, target_ts, bump_ver=bump_epoch)


async def get_dirty_users() -> dict[int, float]:
    """返回当前 Redis 脏队列映射 `{user_id: ready_at_timestamp}`（用于监控与测试）。"""
    return await get_dirty_users_map()


async def run_mysql_dirty_reconcile(*, now: datetime | None = None) -> int:
    """每 30 分钟 MySQL 扫漏兜底：防 Redis 重启/淘汰丢脏队列。

    1) `coach_stage1_pending` 所有待整合用户立刻入队（ready_at=0）；
    2) `coach_conversation` 中非无痕、近 30 天内活跃且 `last_seq > extract_watermark` 的用户按闲置时间回补入队。
    """
    ref_now = now or utcnow()
    idle_sec = max(1, int(settings.memory_idle_minutes)) * 60.0
    cutoff_naive = (ref_now - timedelta(days=30)).astimezone(timezone.utc).replace(tzinfo=None)
    reconciled: dict[int, float] = {}

    async with session_scope() as session:
        pending_uids = (
            await session.execute(select(CoachStage1Pending.user_id).distinct())
        ).scalars().all()
        for uid in pending_uids:
            reconciled[int(uid)] = 0.0

        conv_rows = (
            await session.execute(
                select(
                    CoachConversation.user_id,
                    func.min(CoachConversation.last_message_at),
                )
                .where(
                    CoachConversation.incognito == 0,
                    CoachConversation.last_message_at >= cutoff_naive,
                    CoachConversation.last_seq > CoachConversation.extract_watermark,
                )
                .group_by(CoachConversation.user_id)
            )
        ).all()
        for uid, earliest_dt in conv_rows:
            uid_int = int(uid)
            if uid_int in reconciled:
                continue
            if earliest_dt is not None:
                ts = earliest_dt.replace(tzinfo=timezone.utc).timestamp() + idle_sec
                reconciled[uid_int] = ts

    enqueued = 0
    for uid, ready_ts in reconciled.items():
        if await enqueue_dirty_user(uid, ready_ts, bump_ver=False):
            enqueued += 1
    return enqueued


def _parse_json_obj(raw: str) -> dict[str, Any]:
    text_val = (raw or "").strip()
    if text_val.startswith("```"):
        text_val = re.sub(r"^```[a-zA-Z]*\s*", "", text_val)
        text_val = re.sub(r"\s*```$", "", text_val)
    start = text_val.find("{")
    end = text_val.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        data = json.loads(text_val[start : end + 1])
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


async def _call_json_llm(system_prompt: str, user_prompt: str, max_tokens: int = 1200) -> dict[str, Any]:
    if not settings.deepseek_api_key:
        return {}
    from ..engine.orchestrator import _default_llm_client

    client = _default_llm_client()
    resp = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0,
        max_tokens=max_tokens,
        response_format={"type": "json_object"},
    )
    content = (resp.choices[0].message.content or "") if resp.choices else ""
    return _parse_json_obj(content)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    raw = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _clean_signal_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if str(x or "").strip()]


def _has_health_signal_content(sig: Any) -> bool:
    if not isinstance(sig, dict):
        return False
    return bool(
        str(sig.get("part") or "").strip()
        or str(sig.get("description") or "").strip()
        or str(sig.get("basic_info") or sig.get("basicInfo") or "").strip()
        or _clean_signal_list(sig.get("forbidden_actions") or sig.get("forbiddenActions"))
        or _clean_signal_list(sig.get("safe_alternatives") or sig.get("safeAlternatives"))
        or _clean_signal_list(sig.get("equipment"))
        or _clean_signal_list(sig.get("remove_equipment") or sig.get("removeEquipment"))
    )


def _is_noop_health_signal(sig: dict[str, Any], health: Any) -> bool:
    """若信号仅涉及基础画像/器械且相对当前健康档案无任何净变化，跳过冗余提案。"""
    has_condition_fields = bool(
        str(sig.get("part") or "").strip()
        or str(sig.get("description") or "").strip()
        or _clean_signal_list(sig.get("forbidden_actions") or sig.get("forbiddenActions"))
        or _clean_signal_list(sig.get("safe_alternatives") or sig.get("safeAlternatives"))
    )
    if has_condition_fields:
        return False

    new_basic = str(sig.get("basic_info") or sig.get("basicInfo") or "").strip()
    basic_changed = bool(new_basic) and new_basic != (health.basic_info or "").strip()

    cur_eq = {e.strip().lower() for e in (health.equipment or []) if e and e.strip()}
    add_eq = _clean_signal_list(sig.get("equipment"))
    rem_eq = _clean_signal_list(sig.get("remove_equipment") or sig.get("removeEquipment"))
    add_changed = any(e.lower() not in cur_eq for e in add_eq)
    rem_changed = any(e.lower() in cur_eq for e in rem_eq)
    return not (basic_changed or add_changed or rem_changed)


async def _is_conversation_eligible(user_id: int, conv: dict[str, Any], now: datetime) -> bool:
    """Codex 风格多道门槛：跳过无痕、活跃中、太老、新消息不足的会话。"""
    if conv.get("incognito"):
        return False
    last_dt = _parse_iso(conv.get("lastMessageAt"))
    if last_dt is None:
        return False
    idle_delta = now - last_dt
    if idle_delta < timedelta(minutes=settings.memory_idle_minutes):
        return False
    if idle_delta > timedelta(days=30):
        return False

    conv_id = str(conv.get("id") or "")
    watermark = int(conv.get("extractWatermark") or 0)
    last_seq = int(conv.get("lastSeq") or 0)
    if last_seq <= watermark:
        return False
    msgs = await list_messages(user_id, conv_id, after_seq=watermark, limit=100, exclude_private=True)
    user_turns = sum(1 for m in msgs if m.get("role") == "user")
    return user_turns >= settings.memory_min_new_user_turns or bool(watermark and msgs)


async def _compute_next_dirty_ready_ts(user_id: int, now: datetime) -> float | None:
    """计算该用户本轮整理后是否仍需留在脏集；返回 None 表示已全部处理完毕可移出。"""
    today_str = now.strftime("%Y-%m-%d")
    daily_limit = max(1, int(settings.memory_daily_max_extractions_per_user))

    async with session_scope() as session:
        has_pending = (
            await session.execute(
                select(CoachStage1Pending.id)
                .where(CoachStage1Pending.user_id == user_id)
                .limit(1)
            )
        ).scalar_one_or_none()

    if has_pending is not None:
        if await get_daily_consolidate_count(user_id, today_str) >= daily_limit:
            return now.timestamp() + 3600.0
        return now.timestamp()

    idle_delta_req = timedelta(minutes=settings.memory_idle_minutes)
    earliest: float | None = None
    extract_quota_hit = await get_daily_extract_count(user_id, today_str) >= daily_limit
    for conv in await list_conversations(user_id, limit=50):
        if conv.get("incognito"):
            continue
        last_dt = _parse_iso(conv.get("lastMessageAt"))
        if last_dt is None or (now - last_dt) > timedelta(days=30):
            continue
        conv_id = str(conv.get("id") or "")
        watermark = int(conv.get("extractWatermark") or 0)
        if int(conv.get("lastSeq") or 0) <= watermark:
            continue
        msgs = await list_messages(user_id, conv_id, after_seq=watermark, limit=100, exclude_private=True)
        user_turns = sum(1 for m in msgs if m.get("role") == "user")
        if not (user_turns >= settings.memory_min_new_user_turns or bool(watermark and msgs)):
            continue
        if (now - last_dt) < idle_delta_req:
            ready_ts = (last_dt + idle_delta_req).timestamp()
        elif extract_quota_hit:
            ready_ts = now.timestamp() + 3600.0
        else:
            ready_ts = now.timestamp()
        if earliest is None or ready_ts < earliest:
            earliest = ready_ts
    return earliest


def _format_rejected_block(rejected: list[dict[str, Any]]) -> str:
    if not rejected:
        return ""
    lines = ["用户近期主动撤销/删除的记忆清单（严禁再次提取或重新 add）："]
    for item in rejected[-20:]:
        title = str(item.get("title") or item.get("slug") or "").strip()
        hook = str(item.get("hook") or "").strip()
        slug = str(item.get("slug") or "").strip()
        hook_part = f" — {hook}" if hook else ""
        lines.append(f"- [{slug}] {title}{hook_part}")
    return "\n".join(lines)


async def _collect_related_notes_block(
    user_id: int,
    candidates: list[dict[str, Any]],
    *,
    max_notes: int = 5,
) -> str:
    """按候选内容检索最相关的已有手记完整正文（含长尾），避免 Stage 2 update 盲写覆盖丢细节。"""
    picked: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        query = " ".join(
            part
            for part in (
                str(cand.get("title") or "").strip(),
                str(cand.get("hook") or "").strip(),
                str(cand.get("body") or "").strip()[:60],
            )
            if part
        )
        if not query:
            continue
        for hit in await search_notes(user_id, query, include_retired=False, limit=3):
            slug = str(hit.get("slug") or "").strip()
            if slug and slug not in picked:
                picked[slug] = hit
                if len(picked) >= max_notes:
                    break
        if len(picked) >= max_notes:
            break

    if not picked:
        return ""

    blocks: list[str] = ["可能相关的已有手记完整正文（update 时必须保留仍有效的原有细节，严禁盲目覆盖丢失）："]
    for slug, note in picked.items():
        lines = [
            f"### [{slug}] ({note.get('type')}) {note.get('title')}",
            f"- hook: {note.get('hook') or ''}",
            f"- body: {str(note.get('body') or '')[:600]}",
        ]
        if note.get("why"):
            lines.append(f"- why: {note.get('why')}")
        if note.get("howToApply"):
            lines.append(f"- how_to_apply: {note.get('howToApply')}")
        if note.get("expires"):
            lines.append(f"- expires: {note.get('expires')}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


async def _mark_stage1_failure(user_id: int, pending_ids: list[int], reason: str) -> None:
    """记录 Stage 2 瞬时失败重试次数；达 3 次后移入 coach_stage1_failed（无唯一键）并删 pending。"""
    if not pending_ids:
        return
    uid = validate_user_id(user_id)
    clean_err = str(reason or "unknown")[:255]
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachStage1Pending)
                .where(
                    CoachStage1Pending.user_id == uid,
                    CoachStage1Pending.id.in_(pending_ids),
                )
                .with_for_update()
            )
        ).scalars().all()
        for row in rows:
            next_attempts = int(row.attempts or 0) + 1
            if next_attempts >= MAX_STAGE2_ATTEMPTS:
                await session.execute(
                    mysql_insert(CoachStage1Failed).values(
                        user_id=uid,
                        conv_id=row.conv_id,
                        until_seq=int(row.until_seq or 0),
                        candidates=row.candidates if isinstance(row.candidates, list) else [],
                        attempts=next_attempts,
                        last_error=clean_err,
                        failed_at=func.utc_timestamp(3),
                    )
                )
                await session.execute(
                    delete(CoachStage1Pending).where(
                        CoachStage1Pending.id == row.id,
                        CoachStage1Pending.user_id == uid,
                    )
                )
                logger.warning(
                    "Stage2 连续失败 %s 次，已隔离毒丸至 coach_stage1_failed user=%s conv=%s reason=%s",
                    next_attempts,
                    uid,
                    row.conv_id,
                    clean_err,
                )
            else:
                row.attempts = next_attempts
                row.last_error = clean_err
                row.updated_at = func.utc_timestamp(3)
        await session.flush()


async def extract_session_stage1(
    user_id: int,
    conv_id: str,
    *,
    llm_caller=_call_json_llm,
) -> dict[str, Any] | None:
    """Stage 1：读取水位之后完整对话（过滤工具原始 JSON），产出候选并暂存 coach_stage1_pending。"""
    uid = validate_user_id(user_id)
    conv = await get_conversation(uid, conv_id)
    if not conv or conv.get("incognito"):
        return None
    watermark = await get_extract_watermark(uid, conv_id)

    async with session_scope() as session:
        existing_pending = (
            await session.execute(
                select(CoachStage1Pending.id).where(
                    CoachStage1Pending.user_id == uid,
                    CoachStage1Pending.conv_id == conv_id,
                )
            )
        ).scalar_one_or_none()
    if existing_pending is not None:
        return None

    today_str = utcnow().strftime("%Y-%m-%d")
    daily_limit = max(1, int(settings.memory_daily_max_extractions_per_user))
    try:
        if await get_daily_extract_count(uid, today_str) >= daily_limit:
            logger.info("后台记忆抽取达到当日配额上限 user=%s limit=%s", uid, daily_limit)
            return None
    except RedisUnavailableError as exc:
        logger.warning("Redis 配额不可用，Stage 1 Fail-Closed 跳过 user=%s err=%s", uid, exc)
        return None

    msgs = await list_messages(
        uid,
        conv_id,
        after_seq=watermark,
        limit=60,
        oldest_first=True,
        exclude_private=True,
        include_extra=True,
    )
    if not msgs:
        return None

    transcript_lines: list[str] = []
    for m in msgs:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(m.get("content") or "").strip()
        if content:
            transcript_lines.append(f"[{m.get('seq')}][{role}] {content[:800]}")
        for notice in (m.get("notices") or []):
            if isinstance(notice, dict) and notice.get("kind") in ("memory_saved", "memory_forgotten"):
                ntext = str(notice.get("text") or "").strip()
                if ntext:
                    transcript_lines.append(f"[{m.get('seq')}][system_notice] 本轮已即时处理记忆：{ntext}")
    if not transcript_lines:
        return None

    health = await read_health(uid)
    rejected_block = _format_rejected_block(await get_recent_rejected_notes(uid))
    prompt_parts = [f"已有健康档案摘要：\n{health.raw_markdown[:800] or '（空）'}"]
    if rejected_block:
        prompt_parts.append(rejected_block)
    prompt_parts.append("本次待提取对话：\n" + "\n".join(transcript_lines))
    prompt = "\n\n".join(prompt_parts)

    # 零 DB 连接占用期间调 LLM
    data = await llm_caller(STAGE1_SYSTEM, prompt, 1200)
    max_seq = int(msgs[-1].get("seq") or watermark)
    if not isinstance(data.get("candidates"), list) or not all(isinstance(c, dict) for c in data["candidates"]):
        return None
    if not isinstance(data.get("health_signals", []), list):
        return None
    latest = await get_conversation(uid, conv_id)
    if not latest or latest.get("incognito"):
        return None

    summary = str(data.get("session_summary") or "").strip()
    if summary:
        await record_session_summary(uid, conv_id, summary)

    for sig in (data.get("health_signals") or [])[:3]:
        if _has_health_signal_content(sig) and not _is_noop_health_signal(sig, health):
            await add_proposal(uid, sig, source=f"stage1:{conv_id}")

    candidates = [c for c in (data.get("candidates") or []) if isinstance(c, dict)]
    if candidates:
        async with session_scope() as session:
            stmt = mysql_insert(CoachStage1Pending).values(
                user_id=uid,
                conv_id=conv_id,
                until_seq=max_seq,
                candidates=candidates,
                attempts=0,
                last_error="",
                updated_at=func.utc_timestamp(3),
            )
            stmt = stmt.on_duplicate_key_update(
                until_seq=stmt.inserted.until_seq,
                candidates=stmt.inserted.candidates,
                attempts=0,
                last_error="",
                updated_at=func.utc_timestamp(3),
            )
            await session.execute(stmt)
        await mark_user_dirty(uid, ready_at=0.0, bump_epoch=False)
    await set_extract_watermark(uid, conv_id, max_seq)
    try:
        await increment_daily_extract_count(uid, today_str)
    except RedisUnavailableError:
        pass
    return {"candidates": candidates, "session_summary": summary}


async def consolidate_user_stage2(
    user_id: int,
    *,
    llm_caller=_call_json_llm,
) -> int:
    """Stage 2：收集 coach_stage1_pending -> 零 DB 连接调 LLM -> 原子 CAS 单事务落盘与清理。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        pending_rows = (
            await session.execute(
                select(CoachStage1Pending)
                .where(CoachStage1Pending.user_id == uid)
                .order_by(CoachStage1Pending.id.asc())
            )
        ).scalars().all()
    if not pending_rows:
        return 0

    today_str = utcnow().strftime("%Y-%m-%d")
    daily_limit = max(1, int(settings.memory_daily_max_extractions_per_user))
    try:
        if await get_daily_consolidate_count(uid, today_str) >= daily_limit:
            logger.info("后台记忆 Stage2 达到当日配额上限 user=%s limit=%s", uid, daily_limit)
            return 0
    except RedisUnavailableError as exc:
        logger.warning("Redis 配额不可用，Stage 2 Fail-Closed 跳过 user=%s err=%s", uid, exc)
        return 0

    valid_ids: list[int] = []
    invalid_ids: list[int] = []
    all_candidates: list[dict[str, Any]] = []
    for row in pending_rows:
        if not isinstance(row.candidates, list):
            invalid_ids.append(row.id)
            continue
        valid_ids.append(row.id)
        for c in row.candidates:
            if isinstance(c, dict):
                all_candidates.append(c)

    if invalid_ids:
        await _mark_stage1_failure(uid, invalid_ids, "invalid_stage1_payload")
    if not valid_ids:
        return 0

    if not all_candidates:
        async with session_scope() as session:
            await session.execute(
                delete(CoachStage1Pending).where(
                    CoachStage1Pending.user_id == uid,
                    CoachStage1Pending.id.in_(valid_ids),
                )
            )
        return 0

    rev_before = await get_notes_revision(uid)
    current_index = await read_index(uid)
    related_block = await _collect_related_notes_block(uid, all_candidates)
    rejected = await get_recent_rejected_notes(uid)
    rejected_block = _format_rejected_block(rejected)

    prompt_parts = [f"当前目录页 MEMORY.md：\n{current_index}"]
    if related_block:
        prompt_parts.append(related_block)
    if rejected_block:
        prompt_parts.append(rejected_block)
    prompt_parts.append(
        f"新提取的候选记忆：\n{json.dumps(all_candidates, ensure_ascii=False, indent=2)}"
    )
    prompt = "\n\n".join(prompt_parts)

    # 零 DB 连接占用期间调 LLM
    try:
        result = await llm_caller(STAGE2_SYSTEM, prompt, 1200)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Stage2 LLM 调用失败 user=%s err=%s", uid, exc)
        await _mark_stage1_failure(uid, valid_ids, f"llm_error: {exc}")
        return 0
    finally:
        try:
            await increment_daily_consolidate_count(uid, today_str)
        except RedisUnavailableError:
            pass

    ops = result.get("ops") if isinstance(result, dict) else None
    if not isinstance(ops, list) or not all(
        isinstance(op, dict) and op.get("op") in {"add", "update", "retire"} for op in ops
    ):
        await _mark_stage1_failure(uid, valid_ids, "invalid_ops_schema")
        return 0

    rejected_slugs = {str(r.get("slug") or "").strip().lower() for r in rejected if r.get("slug")}
    rejected_titles = {str(r.get("title") or "").strip().lower() for r in rejected if r.get("title")}

    # 单短事务原子 CAS：INSERT IGNORE + UPDATE notes_revision = notes_revision + 1 WHERE notes_revision = :expected_rev
    applied = 0
    try:
        async with session_scope() as session:
            await ensure_user_meta(session, uid)
            cas_res = await session.execute(
                update(CoachUserMeta)
                .where(
                    CoachUserMeta.user_id == uid,
                    CoachUserMeta.notes_revision == rev_before,
                )
                .values(
                    notes_revision=CoachUserMeta.notes_revision + 1,
                    updated_at=func.utc_timestamp(3),
                )
            )
            if int(cas_res.rowcount or 0) == 0:
                await session.rollback()
                logger.info(
                    "Stage2 原子 CAS 检测到并发手记修改（expected_rev=%s），回滚并保留 pending 等待下轮重试 user=%s",
                    rev_before,
                    uid,
                )
                return 0

            for op in ops:
                action = str(op.get("op") or "").lower()
                if action == "retire":
                    slug = str(op.get("slug") or "").strip()
                    if not slug:
                        continue
                    if await retire_note_in_session(
                        session, uid, slug, record_rejection=False, bump_revision=False
                    ):
                        applied += 1
                    else:
                        logger.info("Stage2 跳过不存在的 retire slug user=%s slug=%s", uid, slug)
                elif action in ("add", "update"):
                    note_type = str(op.get("type") or "profile").lower()
                    if note_type not in ALLOWED_NOTE_TYPES:
                        logger.info("Stage2 跳过非法笔记类型 user=%s type=%s", uid, note_type)
                        continue
                    title = str(op.get("title") or "").strip()
                    body = str(op.get("body") or "").strip()
                    why = str(op.get("why") or "").strip()
                    how = str(op.get("how_to_apply") or "").strip()
                    raw_slug = str(op.get("slug") or "").strip() or None
                    err = validate_note_content(note_type, title, body, why, how)
                    if err:
                        logger.info("Stage2 跳过违规候选 user=%s reason=%s", uid, err)
                        continue
                    if action == "add":
                        candidate_slug = make_slug(note_type, title, raw_slug)
                        if (
                            candidate_slug in rejected_slugs
                            or (raw_slug and raw_slug.lower() in rejected_slugs)
                            or title.lower() in rejected_titles
                        ):
                            logger.info(
                                "Stage2 拦截近期已撤销/删除记忆复活 user=%s slug=%s title=%s",
                                uid,
                                candidate_slug,
                                title,
                            )
                            continue
                    await save_note_in_session(
                        session,
                        uid,
                        note_type=note_type,
                        title=title,
                        hook=str(op.get("hook") or "").strip(),
                        body=body,
                        why=why,
                        how_to_apply=how,
                        slug=raw_slug,
                        expires=str(op.get("expires") or "").strip() or None,
                        clear_rejection=False,
                        bump_revision=False,
                    )
                    applied += 1

            await session.execute(
                delete(CoachStage1Pending).where(
                    CoachStage1Pending.user_id == uid,
                    CoachStage1Pending.id.in_(valid_ids),
                )
            )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Stage2 落盘异常 user=%s", uid)
        await _mark_stage1_failure(uid, valid_ids, f"apply_error: {exc}")
        return 0

    return applied


async def _run_user_lifecycle_pass(
    user_id: int,
    now: datetime,
    *,
    llm_caller=_call_json_llm,
) -> tuple[int, int, int]:
    """单用户串行执行：闲置会话 Stage 1 提取 → 用户级 Stage 2 原子 CAS 整合 → 过期/冷门淡出。"""
    extracted = 0
    convs = await list_conversations(user_id, limit=50)
    for conv in convs:
        if await _is_conversation_eligible(user_id, conv, now):
            res = await extract_session_stage1(user_id, conv["id"], llm_caller=llm_caller)
            if res is not None:
                extracted += 1
    consolidated = await consolidate_user_stage2(user_id, llm_caller=llm_caller)
    retired = len(await retire_stale_notes(user_id, now=now))
    return extracted, consolidated, retired


async def run_lifecycle_pass(
    *,
    max_concurrency: int | None = None,
    user_timeout: float | None = None,
    llm_caller=_call_json_llm,
    now: datetime | None = None,
) -> dict[str, int]:
    """增量脏集巡检：Redis Fail-Closed + 有界并发 + 单用户分布式锁（NX EX 70）+ 60s 超时熔断。"""
    ref_now = now or utcnow()
    ref_ts = ref_now.timestamp()
    try:
        ready_user_ids = await get_ready_dirty_users(ref_ts, limit=500)
    except RedisUnavailableError as exc:
        logger.warning("Redis 不可用，后台增量巡检 Fail-Closed 跳过：%s", exc)
        return {"scannedUsers": 0, "extracted": 0, "consolidated": 0, "retired": 0}

    if not ready_user_ids:
        return {"scannedUsers": 0, "extracted": 0, "consolidated": 0, "retired": 0}

    concurrency = max(1, int(max_concurrency or settings.memory_worker_max_concurrency))
    timeout_sec = max(
        0.01,
        float(user_timeout if user_timeout is not None else settings.memory_user_pass_timeout_seconds),
    )
    lock_ttl = max(70, int(timeout_sec) + 10)
    sem = asyncio.Semaphore(concurrency)

    async def _guarded_user_pass(uid: int) -> tuple[int, int, int, int]:
        async with sem:
            try:
                lock_token = await acquire_worker_lock(uid, ttl=lock_ttl)
            except RedisUnavailableError as exc:
                logger.warning("Redis 抢锁失败（Fail-Closed）user=%s err=%s", uid, exc)
                return (0, 0, 0, 0)
            if lock_token is None:
                return (0, 0, 0, 0)

            failed = False
            cancelled = False
            try:
                ver_before = await get_dirty_user_ver(uid)
            except RedisUnavailableError:
                await release_worker_lock(uid, lock_token)
                return (0, 0, 0, 0)

            try:
                ext, cons, ret = await asyncio.wait_for(
                    _run_user_lifecycle_pass(uid, ref_now, llm_caller=llm_caller),
                    timeout=timeout_sec,
                )
                return (1, ext, cons, ret)
            except asyncio.TimeoutError:
                failed = True
                logger.warning("后台记忆巡检单用户超时熔断 user=%s timeout=%ss", uid, timeout_sec)
                return (1, 0, 0, 0)
            except asyncio.CancelledError:
                cancelled = True
                raise
            except Exception:
                failed = True
                logger.exception("后台记忆生命周期巡检异常 user=%s", uid)
                return (1, 0, 0, 0)
            finally:
                try:
                    if not cancelled:
                        next_ts = ref_now.timestamp() if failed else await _compute_next_dirty_ready_ts(uid, ref_now)
                        fresh_ready = ref_now.timestamp() + max(1, settings.memory_idle_minutes) * 60.0
                        await finalize_dirty_user(
                            uid,
                            ver_before=ver_before,
                            next_ts=next_ts,
                            fresh_ready_ts=fresh_ready,
                        )
                except RedisUnavailableError:
                    pass
                finally:
                    await release_worker_lock(uid, lock_token)

    results = await asyncio.gather(*(_guarded_user_pass(uid) for uid in ready_user_ids))
    return {
        "scannedUsers": sum(r[0] for r in results),
        "extracted": sum(r[1] for r in results),
        "consolidated": sum(r[2] for r in results),
        "retired": sum(r[3] for r in results),
    }


async def run_daily_stale_sweep(
    *,
    batch_size: int = 100,
    pause_seconds: float = 0.05,
    now: datetime | None = None,
    use_distributed_lock: bool = True,
) -> dict[str, int]:
    """每日低峰分批淘汰与清理（索引筛选候选用户 + 单用户小事务 + 终态票据/过期拒绝记录分批清理）。"""
    lock_token: str | None = None
    if use_distributed_lock:
        try:
            lock_token = await acquire_daily_sweep_lock(ttl=3600)
        except RedisUnavailableError as exc:
            logger.warning("Redis 不可用，每日冷扫 Fail-Closed 跳过：%s", exc)
            return {"scannedUsers": 0, "retired": 0, "cleanedTickets": 0, "cleanedRejected": 0}
        if lock_token is None:
            return {"scannedUsers": 0, "retired": 0, "cleanedTickets": 0, "cleanedRejected": 0}

    try:
        ref_now = now or utcnow()
        ref_date = ref_now.astimezone(timezone.utc).date() if ref_now.tzinfo else ref_now.date()
        max_lines = max(5, int(settings.memory_index_max_lines))

        async with session_scope() as session:
            # 1. 到期活跃手记候选用户（走 idx_status_expires）
            expired_uids = (
                await session.execute(
                    select(CoachNote.user_id)
                    .distinct()
                    .where(
                        CoachNote.status == "active",
                        CoachNote.expires_at.is_not(None),
                        CoachNote.expires_at < ref_date,
                    )
                )
            ).scalars().all()

            # 2. 超 30 条活跃手记候选用户（走覆盖索引 idx_status_user）
            overflow_uids = (
                await session.execute(
                    select(CoachNote.user_id)
                    .where(CoachNote.status == "active")
                    .group_by(CoachNote.user_id)
                    .having(func.count(CoachNote.id) > max_lines)
                )
            ).scalars().all()

        candidate_ids = sorted({int(u) for u in expired_uids} | {int(u) for u in overflow_uids})
        step = max(1, int(batch_size))
        scanned = 0
        retired = 0

        for start in range(0, len(candidate_ids), step):
            batch = candidate_ids[start : start + step]
            for uid in batch:
                scanned += 1
                try:
                    retired += len(await retire_stale_notes(uid, now=ref_now))
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("每日冷门记忆淡出单用户异常 user=%s", uid)
            if start + step < len(candidate_ids) and pause_seconds > 0:
                await asyncio.sleep(pause_seconds)

        cleaned_tickets = await cleanup_expired_tickets(batch_size=500, retention_days=7)
        cleaned_rejected = await cleanup_expired_rejected_notes(batch_size=500, retention_days=30)
        return {
            "scannedUsers": scanned,
            "retired": retired,
            "cleanedTickets": cleaned_tickets,
            "cleanedRejected": cleaned_rejected,
        }
    finally:
        if lock_token is not None:
            await release_daily_sweep_lock(lock_token)


async def lifecycle_worker_loop() -> None:
    """随 FastAPI lifespan 启动的后台协程：高频脏队列巡检 + 30 分钟 MySQL 扫漏 + 每日低峰冷扫。"""
    interval = max(30, int(settings.memory_scan_interval_seconds))
    reconcile_interval = max(60, int(settings.memory_dirty_reconcile_interval_seconds))
    stale_interval = max(300, int(settings.memory_stale_sweep_interval_seconds))
    last_reconcile_ts = 0.0
    last_stale_ts = 0.0
    logger.info(
        "coach memory lifecycle worker started (scan=%ss, reconcile=%ss, stale=%ss)",
        interval,
        reconcile_interval,
        stale_interval,
    )
    while True:
        await asyncio.sleep(interval)
        try:
            now = utcnow()
            now_ts = now.timestamp()

            if now_ts - last_reconcile_ts >= reconcile_interval:
                reconciled = await run_mysql_dirty_reconcile(now=now)
                last_reconcile_ts = now_ts
                if reconciled:
                    logger.info("memory mysql dirty reconcile enqueued=%s", reconciled)

            stats = await run_lifecycle_pass(now=now)
            if stats.get("extracted") or stats.get("consolidated") or stats.get("retired"):
                logger.info("memory lifecycle pass stats=%s", stats)

            if now_ts - last_stale_ts >= stale_interval:
                sweep_stats = await run_daily_stale_sweep(now=now)
                last_stale_ts = now_ts
                if sweep_stats.get("retired") or sweep_stats.get("cleanedTickets"):
                    logger.info("memory daily stale sweep stats=%s", sweep_stats)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("memory lifecycle worker error")
