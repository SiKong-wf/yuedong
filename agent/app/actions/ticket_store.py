"""Action Ticket 确认卡存储（MySQL 8 `coach_action_ticket`）与确定性幂等执行器。

设计价值：
1. 权限分级：所有 L2 敏感写操作必须签发 Ticket 由用户确认；
2. 跨实例强幂等：短事务 `SELECT ... WHERE ticket_id = ? AND user_id = ? FOR UPDATE` + `attempt` 围栏，
   外部调网关与 `pt1.*` HMAC 防伪令牌轮询全程零 DB 连接占用；
3. 每日分批清理 >7 天终态票据（`idx_created_at`）。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from ..auth import UserIdentity
from ..config import settings
from ..db.engine import fmt_utc_iso, session_scope
from ..db.models import CoachActionTicket
from ..gateway_client import GatewayClient, GatewayError, gateway_client
from ..workspace.conv_store import clear_task_state_if_matches
from ..workspace.health_store import apply_health_patch
from ..workspace.sandbox import utcnow_naive, validate_user_id

logger = logging.getLogger(__name__)


def _row_to_public_card(row: CoachActionTicket) -> dict[str, Any]:
    return {
        "ticketId": row.ticket_id,
        "actionType": row.action_type,
        "title": row.title,
        "summary": row.summary,
        "warning": row.warning or "",
        "details": list(row.details) if isinstance(row.details, list) else [],
        "status": row.status,
        "createdAt": fmt_utc_iso(row.created_at),
        "result": row.result,
    }


async def create_ticket(
    user_id: int,
    *,
    action_type: str,
    title: str,
    summary: str,
    payload: dict[str, Any],
    warning: str = "",
    details: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """签发一张待确认的 Action Ticket，短事务落库 `coach_action_ticket`。"""
    uid = validate_user_id(user_id)
    ticket_id = f"act_{uuid.uuid4().hex[:16]}"
    ttl_sec = max(60, int(settings.action_ticket_ttl_seconds))

    async with session_scope() as session:
        await session.execute(
            mysql_insert(CoachActionTicket).values(
                ticket_id=ticket_id,
                user_id=uid,
                action_type=str(action_type)[:40],
                title=str(title or "")[:120],
                summary=str(summary or "")[:500],
                warning=str(warning or "")[:500],
                details=list(details or []),
                status="pending",
                attempt=None,
                payload=dict(payload),
                result=None,
                expires_at=func.date_add(func.utc_timestamp(3), text(f"INTERVAL {ttl_sec} SECOND")),
                started_at=None,
                created_at=func.utc_timestamp(3),
            )
        )
        row = (
            await session.execute(
                select(CoachActionTicket).where(
                    CoachActionTicket.ticket_id == ticket_id,
                    CoachActionTicket.user_id == uid,
                )
            )
        ).scalar_one()
        return _row_to_public_card(row)


async def list_pending_tickets(user_id: int) -> list[dict[str, Any]]:
    """查询用户当前未过期的 pending 确认卡（走 idx_user_status_exp）。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachActionTicket)
                .where(
                    CoachActionTicket.user_id == uid,
                    CoachActionTicket.status == "pending",
                    CoachActionTicket.expires_at > func.utc_timestamp(3),
                )
                .order_by(CoachActionTicket.created_at.desc())
            )
        ).scalars().all()
        return [_row_to_public_card(r) for r in rows]


async def list_user_tickets_map(user_id: int, limit: int = 200) -> dict[str, dict[str, Any]]:
    """供 ops_mcp / evals 读取用户近期票据实时状态映射。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachActionTicket)
                .where(CoachActionTicket.user_id == uid)
                .order_by(CoachActionTicket.created_at.desc())
                .limit(max(1, min(limit, 500)))
            )
        ).scalars().all()
        return {
            r.ticket_id: {
                **_row_to_public_card(r),
                "payload": dict(r.payload) if isinstance(r.payload, dict) else {},
            }
            for r in rows
        }


async def hydrate_messages_action_cards(user_id: int, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """用 coach_action_ticket 中的最新状态批量回填历史消息里的 actionCards，防止刷新后回退成 pending。"""
    if not messages:
        return messages
    uid = validate_user_id(user_id)
    ticket_ids: set[str] = set()
    for msg in messages:
        cards = msg.get("actionCards")
        if isinstance(cards, list):
            for card in cards:
                if isinstance(card, dict) and card.get("ticketId"):
                    ticket_ids.add(str(card["ticketId"]))

    if not ticket_ids:
        return messages

    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachActionTicket).where(
                    CoachActionTicket.user_id == uid,
                    CoachActionTicket.ticket_id.in_(list(ticket_ids)),
                )
            )
        ).scalars().all()

    tickets_by_id = {r.ticket_id: r for r in rows}
    now_utc = utcnow_naive()
    hydrated: list[dict[str, Any]] = []
    for msg in messages:
        cards = msg.get("actionCards")
        if not isinstance(cards, list) or not cards:
            hydrated.append(msg)
            continue
        updated_cards: list[dict[str, Any]] = []
        for card in cards:
            if not isinstance(card, dict):
                continue
            tid = str(card.get("ticketId") or "")
            live = tickets_by_id.get(tid) if tid else None
            if live is not None:
                merged = _row_to_public_card(live)
                if (
                    merged["status"] == "executing"
                    and (live.started_at is None or (now_utc - live.started_at) >= timedelta(seconds=120))
                ):
                    merged["status"] = "failed"
                if merged["status"] in {"pending", "failed"} and live.expires_at <= now_utc:
                    merged["status"] = "expired"
                updated_cards.append(merged)
            else:
                copied = dict(card)
                if copied.get("status") == "pending":
                    copied["status"] = "expired"
                updated_cards.append(copied)
        new_msg = dict(msg)
        new_msg["actionCards"] = updated_cards
        hydrated.append(new_msg)
    return hydrated


async def confirm_or_cancel_ticket(
    identity: UserIdentity,
    ticket_id: str,
    *,
    confirm: bool = True,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """确认或取消 Action Ticket：短事务行锁抢占 + 锁外执行外部网关 + attempt 围栏落终态。"""
    client = gw or gateway_client
    uid = validate_user_id(identity.user_id)
    tid = str(ticket_id or "").strip()
    if not tid:
        raise KeyError("确认卡不存在或已失效")

    # 短事务 #1：行锁校验状态机并置为 executing（或直接幂等回放/取消/标过期）
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachActionTicket)
                .where(
                    CoachActionTicket.ticket_id == tid,
                    CoachActionTicket.user_id == uid,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise KeyError("确认卡不存在或已失效")

        if row.status in ("succeeded", "cancelled"):
            return _row_to_public_card(row)

        now_utc = utcnow_naive()
        if (
            row.status == "executing"
            and row.started_at is not None
            and (now_utc - row.started_at) < timedelta(seconds=120)
        ):
            raise RuntimeError("该操作正在执行中，请勿重复点击")

        if row.expires_at <= now_utc:
            row.status = "expired"
            await session.flush()
            # 显式提交过期状态后再抛错
            expired_err = RuntimeError("确认卡已过期，请让教练重新生成")
        else:
            expired_err = None

        if expired_err is None and not confirm:
            row.status = "cancelled"
            row.result = {"message": "已取消"}
            await session.flush()
            return _row_to_public_card(row)

        if expired_err is None:
            attempt = uuid.uuid4().hex
            row.status = "executing"
            row.attempt = attempt
            row.started_at = func.utc_timestamp(3)
            action_type = str(row.action_type)
            payload = dict(row.payload) if isinstance(row.payload, dict) else {}
            await session.flush()

    if expired_err is not None:
        raise expired_err

    # 锁外执行外部 HTTP / 子操作（全程零常驻 DB 连接）
    try:
        async def checkpoint() -> None:
            async with session_scope() as ck_session:
                res = await ck_session.execute(
                    update(CoachActionTicket)
                    .where(
                        CoachActionTicket.ticket_id == tid,
                        CoachActionTicket.user_id == uid,
                        CoachActionTicket.attempt == attempt,
                    )
                    .values(payload=dict(payload), started_at=func.utc_timestamp(3))
                )
                if int(res.rowcount or 0) == 0:
                    raise RuntimeError("本次任务已经由另一次确认接管")

        exec_result = await _execute_action(identity, tid, action_type, payload, client, checkpoint)
    except Exception as exc:
        async with session_scope() as err_session:
            await err_session.execute(
                update(CoachActionTicket)
                .where(
                    CoachActionTicket.ticket_id == tid,
                    CoachActionTicket.user_id == uid,
                    CoachActionTicket.attempt == attempt,
                )
                .values(status="failed", result={"error": str(exc)})
            )
        raise

    # 短事务 #2：按 attempt 围栏写入 succeeded 与最终 payload/result
    final_card: dict[str, Any] = {"ticketId": tid, "status": "succeeded", "result": exec_result}
    async with session_scope() as fin_session:
        res = await fin_session.execute(
            update(CoachActionTicket)
            .where(
                CoachActionTicket.ticket_id == tid,
                CoachActionTicket.user_id == uid,
                CoachActionTicket.attempt == attempt,
            )
            .values(payload=dict(payload), status="succeeded", result=exec_result)
        )
        if int(res.rowcount or 0) > 0:
            fin_row = (
                await fin_session.execute(
                    select(CoachActionTicket).where(
                        CoachActionTicket.ticket_id == tid,
                        CoachActionTicket.user_id == uid,
                    )
                )
            ).scalar_one()
            final_card = _row_to_public_card(fin_row)

    # 商城下单/秒杀成功后，按 taskId 条件清空原会话 task_state（不匹配时不误删新任务）
    conv_ref = str(payload.get("_convId") or "").strip()
    task_ref = str(payload.get("_taskId") or "").strip()
    if action_type in ("order_create", "seckill_order") and conv_ref and task_ref:
        try:
            await clear_task_state_if_matches(uid, conv_ref, task_ref)
        except Exception as clear_exc:  # noqa: BLE001 - 清便利贴失败绝不影响已成功订单
            logger.warning(
                "商城订单成功后清理 task_state 失败（已忽略）user=%s conv=%s task_id=%s err=%s",
                uid,
                conv_ref,
                task_ref,
                clear_exc,
            )

    return final_card


async def cleanup_expired_tickets(*, batch_size: int = 500, retention_days: int = 7) -> int:
    """每日分批清理超过 retention_days 天的终态票据，避免大事务锁表。"""
    step = max(10, min(int(batch_size), 2000))
    days = max(1, int(retention_days))
    deleted_total = 0
    while True:
        async with session_scope() as session:
            res = await session.execute(
                text(
                    "DELETE FROM coach_action_ticket "
                    "WHERE status IN ('succeeded', 'cancelled', 'failed', 'expired') "
                    "AND created_at < DATE_SUB(UTC_TIMESTAMP(3), INTERVAL :days DAY) "
                    "LIMIT :limit_n"
                ),
                {"days": days, "limit_n": step},
            )
            batch_deleted = int(res.rowcount or 0)
        deleted_total += batch_deleted
        if batch_deleted < step:
            break
        await asyncio.sleep(0.02)
    return deleted_total


async def _ensure_purchase_token(
    *,
    token_path: str,
    payload: dict[str, Any],
    payload_key: str,
    auth_token: str,
    client: GatewayClient,
    checkpoint,
) -> str:
    """签发或复用服务端 HMAC 防伪购买令牌（pt1.*），网络超时重试复用同一令牌以穿过售罄时间窗挡板。"""
    existing = str(payload.get(payload_key) or "").strip()
    if existing:
        return existing
    res = await client.post(token_path, auth_token)
    request_id = str(res.get("requestId") or "").strip() if isinstance(res, dict) else ""
    if not request_id:
        raise GatewayError("防伪请求令牌签发异常，请稍后重试")
    payload[payload_key] = request_id
    await checkpoint()
    return request_id


async def _execute_action(
    identity: UserIdentity,
    ticket_id: str,
    action_type: str,
    payload: dict[str, Any],
    client: GatewayClient,
    checkpoint,
) -> dict[str, Any]:
    token = identity.token

    if action_type == "sport_record_create":
        records_to_create = payload.get("items") or []
        created_ids: list[Any] = []
        created_sports: list[str] = []
        for index, item in enumerate(records_to_create):
            if item.get("recordId") is not None:
                created_ids.append(item["recordId"])
                continue
            user_sport_id = item.get("userSportId")
            if not user_sport_id and item.get("createSportName"):
                sports = await client.get("/api/sport/my-types", token)
                user_sport_id = next(
                    (s["id"] for s in sports or [] if s.get("name") == item["createSportName"]),
                    None,
                )
                if not user_sport_id:
                    user_sport_id = await client.post(
                        "/api/sport/my-types",
                        token,
                        json_body={"name": item["createSportName"], "icon": item.get("createSportIcon") or "🏃"},
                    )
                    created_sports.append(str(item["createSportName"]))
                item["userSportId"] = user_sport_id
                await checkpoint()
            rec_id = await client.post(
                "/api/sport/records",
                token,
                json_body={
                    "userSportId": int(user_sport_id),
                    "duration": int(item["durationSec"]),
                    "requestId": f"{ticket_id}-{index}",
                },
            )
            item["recordId"] = rec_id
            await checkpoint()
            created_ids.append(rec_id)
        return {
            "recordIds": created_ids,
            "createdSports": created_sports,
            "message": f"已完成 {len(created_ids)} 条运动打卡，积分将在几秒内异步入账",
        }

    if action_type == "sport_record_delete":
        record_id = int(payload["recordId"])
        await client.delete(f"/api/sport/records/{record_id}", token)
        return {
            "deletedRecordId": record_id,
            "message": "已删除该运动记录，对应积分与当日额度将同步冲正退还",
        }

    if action_type == "health_update":
        profile = await apply_health_patch(identity.user_id, payload)
        return {
            "health": profile.to_dict(),
            "message": "健康档案 HEALTH.md 已按你的确认更新",
        }

    if action_type == "coupon_receive" or (action_type == "order_create" and payload.get("receiveCouponId")):
        cid = int(payload.get("receiveCouponId") or payload["couponId"])
        if not payload.get("userCouponId"):
            req_id = await _ensure_purchase_token(
                token_path=f"/api/user-coupons/{cid}/token",
                payload=payload,
                payload_key="couponRequestId",
                auth_token=token,
                client=client,
                checkpoint=checkpoint,
            )
            try:
                receipt = await client.post(
                    f"/api/user-coupons/{cid}/receive",
                    token,
                    params={"requestId": req_id},
                )
            except GatewayError as exc:
                if exc.biz_code is not None:
                    payload.pop("couponRequestId", None)
                    await checkpoint()
                raise
            payload["userCouponId"] = receipt["userCouponId"]
            payload.pop("couponRequestId", None)
            await checkpoint()
        for delay in (0, 0.2, 0.4, 0.8, 1.6, 2.0):
            await asyncio.sleep(delay)
            receipt = await client.get(f"/api/user-coupons/receipts/{payload['userCouponId']}", token)
            if receipt.get("status") == "ISSUED":
                break
            if receipt.get("status") == "FAILED":
                raise GatewayError("领券失败，请重新选择优惠券")
        else:
            raise GatewayError("领券仍在排队，请稍后再次确认，系统会继续查询原申请")
        if action_type == "coupon_receive":
            return {"coupon": receipt, "message": "优惠券已到账"}

    if action_type == "order_create":
        user_coupon_id = payload.get("userCouponId")
        body: dict[str, Any] = {
            "productId": int(payload["productId"]),
            "quantity": int(payload.get("quantity") or 1),
            "requestId": ticket_id,
        }
        if user_coupon_id:
            body["userCouponId"] = int(user_coupon_id)
        order = await client.post("/api/orders", token, json_body=body)
        return {"order": order, "message": "订单创建成功（待支付，30 分钟内有效）"}

    if action_type == "order_pay":
        order_id = int(payload["orderId"])
        order = await client.post(f"/api/orders/{order_id}/pay", token)
        return {"order": order, "message": "模拟支付成功"}

    if action_type == "order_cancel":
        order_id = int(payload["orderId"])
        await client.post(f"/api/orders/{order_id}/cancel", token)
        return {"orderId": order_id, "message": "订单已取消，库存与优惠券已退回"}

    if action_type == "seckill_order":
        seckill_id = int(payload["seckillId"])
        req_id = await _ensure_purchase_token(
            token_path=f"/api/seckill/{seckill_id}/token",
            payload=payload,
            payload_key="seckillRequestId",
            auth_token=token,
            client=client,
            checkpoint=checkpoint,
        )
        try:
            data = await client.post(
                f"/api/seckill/{seckill_id}/order",
                token,
                json_body={
                    "quantity": int(payload.get("quantity") or 1),
                    "requestId": req_id,
                },
            )
        except GatewayError as exc:
            if exc.biz_code is not None:
                payload.pop("seckillRequestId", None)
                await checkpoint()
            raise
        payload.pop("seckillRequestId", None)
        return {"seckillOrder": data, "message": "秒杀抢购请求已提交"}

    raise GatewayError(f"不支持的确认卡操作类型：{action_type}")
