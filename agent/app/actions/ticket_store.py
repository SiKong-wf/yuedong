"""Action Ticket 确认卡存储与确定性幂等执行器。

设计价值：
1. 权限分级：所有 L2 敏感写操作（运动打卡/删除、领券、下单/秒杀/支付/取消、改 HEALTH.md）
   绝不由模型直接执行，必须签发 Ticket 推送到前端由用户亲手点「确认」；
2. 严格幂等：状态机 pending -> executing -> succeeded/cancelled/failed，天然防连点重放，
   运动记录按票据和子项序号去重，部分失败可继续；
3. 零模型延迟：用户点确认后直连确定性 Python 执行器，不重跑大模型（<150ms）。
"""

import asyncio
import time
import uuid
from typing import Any

from ..auth import UserIdentity
from ..config import settings
from ..gateway_client import GatewayClient, GatewayError, gateway_client
from ..workspace.health_store import apply_health_patch
from ..workspace.sandbox import atomic_write_json, read_json, safe_join, user_lock, utcnow_iso


def _tickets_path(user_id: int):
    return safe_join(user_id, "_tickets.json")


def _load_tickets(user_id: int) -> dict[str, dict[str, Any]]:
    data = read_json(_tickets_path(user_id), {})
    return data if isinstance(data, dict) else {}


def _save_tickets(user_id: int, tickets: dict[str, dict[str, Any]]) -> None:
    # 清理过期超过 24 小时的旧 Ticket，防止文件无限增长
    cutoff = time.time() - 86400
    pruned = {
        tid: item
        for tid, item in tickets.items()
        if isinstance(item, dict) and float(item.get("createdTs") or 0) >= cutoff
    }
    atomic_write_json(_tickets_path(user_id), pruned)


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
    """签发一张待确认的 Action Ticket，返回前端可直接渲染的 Action Card 结构。"""
    now_ts = time.time()
    ticket_id = f"act_{uuid.uuid4().hex[:16]}"
    card = {
        "ticketId": ticket_id,
        "actionType": action_type,
        "title": title,
        "summary": summary,
        "warning": warning,
        "details": details or [],
        "payload": payload,
        "status": "pending",
        "createdAt": utcnow_iso(),
        "createdTs": now_ts,
        "expiresTs": now_ts + max(60, settings.action_ticket_ttl_seconds),
        "result": None,
    }
    async with user_lock(user_id):
        tickets = _load_tickets(user_id)
        tickets[ticket_id] = card
        _save_tickets(user_id, tickets)
    return _public_card(card)


def list_pending_tickets(user_id: int) -> list[dict[str, Any]]:
    now_ts = time.time()
    result: list[dict[str, Any]] = []
    for item in _load_tickets(user_id).values():
        if item.get("status") == "pending" and float(item.get("expiresTs") or 0) > now_ts:
            result.append(_public_card(item))
    result.sort(key=lambda c: str(c.get("createdAt") or ""), reverse=True)
    return result


def hydrate_messages_action_cards(user_id: int, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """用 _tickets.json 中的最新状态回填历史消息里的 actionCards，防止刷新后回退成 pending。"""
    if not messages:
        return messages
    tickets = _load_tickets(user_id)
    now_ts = time.time()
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
            tid = card.get("ticketId")
            live = tickets.get(tid) if tid else None
            if live is not None:
                merged = _public_card(live)
                if merged["status"] == "executing" and now_ts - live.get("startedTs", 0) >= 120:
                    merged["status"] = "failed"
                if merged["status"] in {"pending", "failed"} and float(live.get("expiresTs") or 0) <= now_ts:
                    merged["status"] = "expired"
                updated_cards.append(merged)
            else:
                # 已被 24 小时清理掉的旧 pending 卡片，直接标为已过期
                copied = dict(card)
                if copied.get("status") == "pending":
                    copied["status"] = "expired"
                updated_cards.append(copied)
        new_msg = dict(msg)
        new_msg["actionCards"] = updated_cards
        hydrated.append(new_msg)
    return hydrated


def _public_card(card: dict[str, Any]) -> dict[str, Any]:
    return {
        "ticketId": card["ticketId"],
        "actionType": card["actionType"],
        "title": card["title"],
        "summary": card["summary"],
        "warning": card.get("warning") or "",
        "details": card.get("details") or [],
        "status": card["status"],
        "createdAt": card.get("createdAt"),
        "result": card.get("result"),
    }


async def confirm_or_cancel_ticket(
    identity: UserIdentity,
    ticket_id: str,
    *,
    confirm: bool = True,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """确认或取消 Action Ticket；状态机保证同一张卡片绝不会重复执行。"""
    client = gw or gateway_client
    user_id = identity.user_id

    async with user_lock(user_id):
        tickets = _load_tickets(user_id)
        card = tickets.get(ticket_id)
        if card is None:
            raise KeyError("确认卡不存在或已失效")

        status = card.get("status")
        # 幂等重放：已经成功的卡片直接回放首次结果，绝不重复调后端写接口
        if status == "succeeded":
            return _public_card(card)
        if status == "cancelled":
            return _public_card(card)
        if status == "executing" and time.time() - card.get("startedTs", 0) < 120:
            raise RuntimeError("该操作正在执行中，请勿重复点击")
        if float(card.get("expiresTs") or 0) < time.time():
            card["status"] = "expired"
            _save_tickets(user_id, tickets)
            raise RuntimeError("确认卡已过期，请让教练重新生成")

        if not confirm:
            card["status"] = "cancelled"
            card["result"] = {"message": "已取消"}
            _save_tickets(user_id, tickets)
            return _public_card(card)

        attempt = uuid.uuid4().hex
        card.update(status="executing", attempt=attempt, startedTs=time.time())
        _save_tickets(user_id, tickets)
        action_type = str(card["actionType"])
        payload = dict(card.get("payload") or {})

    # 在锁外执行外部 HTTP / 文件写入，避免阻塞同一用户的其他读请求
    try:
        async def checkpoint():
            async with user_lock(user_id):
                current = _load_tickets(user_id)
                if current.get(ticket_id, {}).get("attempt") != attempt:
                    raise RuntimeError("本次任务已经由另一次确认接管")
                current[ticket_id].update(payload=payload, startedTs=time.time())
                _save_tickets(user_id, current)

        exec_result = await _execute_action(identity, ticket_id, action_type, payload, client, checkpoint)
    except Exception as exc:
        async with user_lock(user_id):
            tickets = _load_tickets(user_id)
            if tickets.get(ticket_id, {}).get("attempt") == attempt:
                tickets[ticket_id]["status"] = "failed"
                tickets[ticket_id]["result"] = {"error": str(exc)}
                _save_tickets(user_id, tickets)
        raise

    async with user_lock(user_id):
        tickets = _load_tickets(user_id)
        if tickets.get(ticket_id, {}).get("attempt") == attempt:
            tickets[ticket_id]["payload"] = payload
            tickets[ticket_id]["status"] = "succeeded"
            tickets[ticket_id]["result"] = exec_result
            _save_tickets(user_id, tickets)
            return _public_card(tickets[ticket_id])
    return {"ticketId": ticket_id, "status": "succeeded", "result": exec_result}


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
            # 若目标运动还不存在，确认时自动先创建再打卡
            if not user_sport_id and item.get("createSportName"):
                # 上次可能已经创建运动类型，但响应丢失。
                sports = await client.get("/api/sport/my-types", token)
                user_sport_id = next((s["id"] for s in sports or []
                                      if s.get("name") == item["createSportName"]), None)
                if not user_sport_id:
                    user_sport_id = await client.post(
                        "/api/sport/my-types", token,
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
