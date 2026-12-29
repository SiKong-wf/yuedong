import pytest
from sqlalchemy import select
from app.actions.ticket_store import create_ticket, confirm_or_cancel_ticket
from app.db.engine import session_scope
from app.db.models import CoachStage1Pending
from app.gateway_client import GatewayError
from app.tools.coach_tools import get_coach_snapshot, get_leaderboard_gap
from app.tools.registry import dispatch_tool
from app.tools.shop_tools import calc_best_deal
from app.workspace.conv_store import append_message, create_conversation, set_incognito
from app.workspace.lifecycle import extract_session_stage1, consolidate_user_stage2
from app.workspace.memory_store import get_extract_watermark
from app.workspace.plan_store import save_plan, read_plan
from conftest import FakeGatewayClient

async def test_retry_after_partial_write(user_identity):
    accepted = []
    attempts = []
    def submit(params, json_body):
        sid = json_body["userSportId"]
        attempts.append(sid)
        if sid == 12 and attempts.count(sid) == 1:
            raise GatewayError("temporary")
        accepted.append(sid)
        return len(accepted)
    gw = FakeGatewayClient({("POST", "/api/sport/records"): submit})
    card = await create_ticket(user_identity.user_id, action_type="sport_record_create", title="test", summary="test",
        payload={"items": [{"userSportId": s, "durationSec":600} for s in (11,12)]})
    with pytest.raises(GatewayError):
        await confirm_or_cancel_ticket(user_identity,card["ticketId"],gw=gw)
    await confirm_or_cancel_ticket(user_identity,card["ticketId"],gw=gw)
    assert accepted == [11, 12]
    assert attempts == [11, 12, 12]
    assert gw.calls[1]["json"]["requestId"] == gw.calls[2]["json"]["requestId"]

async def test_snapshot_omits_plan_in_incognito(user_identity):
    await save_plan(user_identity.user_id, title="example-plan-122", items=[{"sport":"run","day":"Mon"}])
    result = await dispatch_tool("get_coach_snapshot", {}, user_identity, incognito=True, gw=FakeGatewayClient())
    assert "example-plan-122" not in result.output_json

async def test_switch_to_normal_does_not_reprocess_old_turns(user_identity):
    uid = user_identity.user_id
    cid = (await create_conversation(uid, incognito=True))["id"]
    for content in ("private-one", "private-two"):
        await append_message(uid, cid, role="user",content=content)
    await set_incognito(uid, cid, False)
    for content in ("new-one", "new-two"):
        await append_message(uid, cid, role="user",content=content)
    captured = []
    async def extract(system, prompt, size):
        captured.append(prompt)
        return {"candidates": [], "health_signals": []}
    await extract_session_stage1(uid,cid,llm_caller=extract)
    assert "private-one" not in captured[0]


async def test_normal_incognito_normal_preserves_normal_context_and_isolates_private(user_identity):
    from app.engine.context_builder import build_messages
    from app.workspace.conv_store import get_conversation

    uid = user_identity.user_id
    cid = (await create_conversation(uid, incognito=False))["id"]
    await append_message(uid, cid, role="user", content="normal-before-1")
    await append_message(uid, cid, role="assistant", content="normal-before-2")

    # 切入无痕：只看本次无痕消息，屏蔽先前普通消息
    conv_inc1 = await set_incognito(uid, cid, True)
    assert conv_inc1 is not None
    await append_message(uid, cid, role="user", content="secret-round1-u")
    await append_message(uid, cid, role="assistant", content="secret-round1-a")
    msgs_inc1 = await build_messages(uid, conv_inc1, "secret-round1-next")
    joined_inc1 = "\n".join(m["content"] for m in msgs_inc1)
    assert "secret-round1-u" in joined_inc1
    assert "secret-round1-a" in joined_inc1
    assert "normal-before-1" not in joined_inc1
    assert "normal-before-2" not in joined_inc1

    # 切回普通：保留先前普通消息，挖掉中间无痕消息
    conv_norm = await set_incognito(uid, cid, False)
    assert conv_norm is not None
    await append_message(uid, cid, role="user", content="normal-after-1")
    msgs_norm = await build_messages(uid, conv_norm, "normal-after-1")
    joined_norm = "\n".join(m["content"] for m in msgs_norm)
    assert "normal-before-1" in joined_norm
    assert "normal-before-2" in joined_norm
    assert "normal-after-1" in joined_norm
    assert "secret-round1-u" not in joined_norm
    assert "secret-round1-a" not in joined_norm

    # 再次切入无痕：屏蔽普通消息以及上一次无痕消息
    conv_inc2 = await set_incognito(uid, cid, True)
    assert conv_inc2 is not None
    await append_message(uid, cid, role="user", content="secret-round2-u")
    msgs_inc2 = await build_messages(uid, conv_inc2, "secret-round2-u")
    joined_inc2 = "\n".join(m["content"] for m in msgs_inc2)
    assert "secret-round2-u" in joined_inc2
    assert "secret-round1-u" not in joined_inc2
    assert "normal-before-1" not in joined_inc2
    assert "normal-after-1" not in joined_inc2

    # 切回普通后后台记忆提取：保留前后全部普通消息，精准排除所有无痕消息
    await set_incognito(uid, cid, False)
    captured = []

    async def extract(system, prompt, size):
        captured.append(prompt)
        return {"candidates": [], "health_signals": []}

    await extract_session_stage1(uid, cid, llm_caller=extract)
    assert len(captured) == 1
    assert "normal-before-1" in captured[0]
    assert "normal-after-1" in captured[0]
    assert "secret-round1-u" not in captured[0]
    assert "secret-round2-u" not in captured[0]
    conv_latest = await get_conversation(uid, cid)
    assert conv_latest is not None and "legacyPrivateUntil" not in conv_latest


async def test_compact_skips_incognito_and_preserves_summary_across_toggle(
    user_identity,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.config import settings
    from app.engine.compactor import compact_conversation, should_auto_compact
    from app.engine.context_builder import build_messages
    from app.workspace.conv_store import get_conversation

    monkeypatch.setattr(settings, "deepseek_api_key", "")

    uid = user_identity.user_id
    cid = (await create_conversation(uid, incognito=False))["id"]
    for i in range(6):
        role = "user" if i % 2 == 0 else "assistant"
        await append_message(uid, cid, role=role, content=f"普通训练记录-{i}")

    res1 = await compact_conversation(uid, cid, keep_recent=2)
    assert res1["compacted"] is True
    assert res1["compactUntilSeq"] == 4

    # 切入无痕：不暴露普通摘要、禁止落盘压缩
    conv_inc = await set_incognito(uid, cid, True)
    assert conv_inc is not None
    assert await should_auto_compact(uid, conv_inc) is False
    for i in range(6):
        role = "user" if i % 2 == 0 else "assistant"
        await append_message(uid, cid, role=role, content=f"无痕隐私内容-{i}")
    res_inc = await compact_conversation(uid, cid, keep_recent=2)
    assert res_inc["compacted"] is False
    msgs_inc = await build_messages(uid, conv_inc, "无痕继续问")
    joined_inc = "\n".join(m["content"] for m in msgs_inc)
    assert "普通训练记录" not in joined_inc

    # 切回普通：原摘要完好保留，后续压缩仅折叠普通消息、绝不混入无痕内容
    conv_norm = await set_incognito(uid, cid, False)
    assert conv_norm is not None
    assert conv_norm["compactUntilSeq"] == 4
    assert "普通训练记录-0" in conv_norm["compactSummary"]
    for i in range(4):
        role = "user" if i % 2 == 0 else "assistant"
        await append_message(uid, cid, role=role, content=f"后续普通记录-{i}")
    res2 = await compact_conversation(uid, cid, keep_recent=2)
    assert res2["compacted"] is True
    assert "无痕隐私内容" not in res2["summary"]
    conv_after = await get_conversation(uid, cid)
    assert conv_after is not None and "无痕隐私内容" not in conv_after["compactSummary"]

async def test_memory_batch_keeps_start(user_identity):
    uid = user_identity.user_id
    cid = (await create_conversation(uid))["id"]
    for i in range(62):
        await append_message(uid, cid, role="user" if i%2==0 else "assistant",content=f"turn-{i}")
    captured = []
    async def extract(system, prompt, size):
        captured.append(prompt)
        return {"candidates": [], "health_signals": []}
    await extract_session_stage1(uid,cid,llm_caller=extract)
    assert "turn-0" in captured[0] or await get_extract_watermark(uid,cid) < 1

async def test_empty_result_keeps_pending_batch(user_identity):
    uid = user_identity.user_id
    cid = (await create_conversation(uid))["id"]
    await append_message(uid,cid,role="user",content="example")
    async def extract(*args):
        return {"candidates":[{"type":"profile","title":"test","body":"abc"}]}
    async def invalid(*args):
        return {}
    await extract_session_stage1(uid,cid,llm_caller=extract)
    await consolidate_user_stage2(uid,llm_caller=invalid)
    async with session_scope() as session:
        pending = (
            await session.execute(
                select(CoachStage1Pending).where(
                    CoachStage1Pending.user_id == uid,
                    CoachStage1Pending.conv_id == cid,
                )
            )
        ).scalar_one_or_none()
    assert pending is not None

async def test_plan_notes_round_trip(user_identity):
    uid = user_identity.user_id
    await save_plan(uid, title="Track", notes="example", items=[{"sport":"run","day":"Mon"}])
    first = await read_plan(uid)
    await save_plan(uid, title="Track", notes=first.notes, items=[{"sport":"run","day":"Mon"}])
    assert (await read_plan(uid)).notes == "example"

async def test_gap_unranked(user_identity):
    gw = FakeGatewayClient({("GET", "/api/boards/total"): {"myRank":0,"myPoints":0,"list":[{"rank":1,"points":20}]}})
    data = await get_leaderboard_gap(user_identity,gw=gw)
    assert data["gapAnalysis"]["pointsToSurpass"] == 21

async def test_reversal_restores_quota(user_identity):
    gw = FakeGatewayClient({("GET", "/api/points/today"): {"totalPoints":0,"items":[
        {"type":1,"points":30,"maxPoints":100},{"type":4,"points":-30,"maxPoints":0}]}})
    data = await get_coach_snapshot(user_identity,gw=gw)
    assert data["todayPoints"]["sportRemainingCap"] == 100

async def test_future_event_is_not_available_today(user_identity):
    gw = FakeGatewayClient({("GET", "/api/products/1"): {"price":5000,"stock":1},
        ("GET","/api/seckill/list"):[{"productId":1,"id":7,"seckillPrice":1000,"availableStock":1,
            "startTime":"2099-11-20 10:00:00","endTime":"2099-11-20 11:00:00","perUserLimit":1}]})
    data = await calc_best_deal(user_identity, 1, gw=gw)
    assert data["bestOption"]["strategy"] == "normal_no_coupon"


async def test_resume_receipt_before_order(user_identity):
    states = iter(["QUEUING", "ISSUED"])

    def check(**kwargs):
        state = next(states)
        if state == "QUEUING":
            raise GatewayError("connection lost")
        return {"status": state}

    gw = FakeGatewayClient({
        ("POST", "/api/user-coupons/42/token"): {"requestId": "pt1.cpn.nonce.sig"},
        ("POST", "/api/user-coupons/42/receive"): {"userCouponId": "981"},
        ("GET", "/api/user-coupons/receipts/981"): check,
        ("POST", "/api/orders"): {"id": "200"},
    })
    ticket = await create_ticket(user_identity.user_id, action_type="order_create", title="order",
                                 summary="test", payload={"productId": 12, "receiveCouponId": 42})
    with pytest.raises(GatewayError):
        await confirm_or_cancel_ticket(user_identity, ticket["ticketId"], gw=gw)
    assert [c["path"] for c in gw.calls] == [
        "/api/user-coupons/42/token",
        "/api/user-coupons/42/receive",
        "/api/user-coupons/receipts/981",
    ]
    assert gw.calls[1]["params"]["requestId"] == "pt1.cpn.nonce.sig"
    await confirm_or_cancel_ticket(user_identity, ticket["ticketId"], gw=gw)
    assert [call["method"] for call in gw.calls] == ["POST", "POST", "GET", "GET", "POST"]
    assert gw.calls[-1]["json"]["userCouponId"] == 981


async def test_seckill_token_reused_on_network_retry_and_cleared_on_biz_error(user_identity):
    # 1. 网络超时（biz_code is None）：重试必须复用同一个 pt1 令牌，不再重复调 /token
    sale_tokens = iter(["pt1.sale.1.sig", "pt1.sale.unexpected.sig"])
    order_attempts = 0

    def submit_timeout(params, json_body):
        nonlocal order_attempts
        order_attempts += 1
        if order_attempts == 1:
            raise GatewayError("gateway timeout")
        return {"orderId": 9001, "requestId": json_body["requestId"]}

    gw_net = FakeGatewayClient({
        ("POST", "/api/seckill/7/token"): lambda params, json_body: {"requestId": next(sale_tokens)},
        ("POST", "/api/seckill/7/order"): submit_timeout,
    })
    t1 = await create_ticket(
        user_identity.user_id,
        action_type="seckill_order",
        title="秒杀",
        summary="秒杀测试",
        payload={"seckillId": 7, "quantity": 1},
    )
    with pytest.raises(GatewayError):
        await confirm_or_cancel_ticket(user_identity, t1["ticketId"], gw=gw_net)
    done1 = await confirm_or_cancel_ticket(user_identity, t1["ticketId"], gw=gw_net)
    assert done1["status"] == "succeeded"
    assert [c["path"] for c in gw_net.calls] == [
        "/api/seckill/7/token",
        "/api/seckill/7/order",
        "/api/seckill/7/order",
    ]
    assert gw_net.calls[1]["json"]["requestId"] == "pt1.sale.1.sig"
    assert gw_net.calls[2]["json"]["requestId"] == "pt1.sale.1.sig"

    # 2. 明确业务拒单（biz_code != None）：清理缓存令牌，再次确认重新签发新令牌
    biz_tokens = iter(["pt1.sale.old.sig", "pt1.sale.fresh.sig"])
    biz_attempts = 0

    def submit_biz(params, json_body):
        nonlocal biz_attempts
        biz_attempts += 1
        if biz_attempts == 1:
            raise GatewayError("秒杀活动尚未开始", status_code=200, biz_code=409)
        return {"orderId": 9002, "requestId": json_body["requestId"]}

    gw_biz = FakeGatewayClient({
        ("POST", "/api/seckill/8/token"): lambda params, json_body: {"requestId": next(biz_tokens)},
        ("POST", "/api/seckill/8/order"): submit_biz,
    })
    t2 = await create_ticket(
        user_identity.user_id,
        action_type="seckill_order",
        title="秒杀",
        summary="业务拒单后重签",
        payload={"seckillId": 8, "quantity": 2},
    )
    with pytest.raises(GatewayError):
        await confirm_or_cancel_ticket(user_identity, t2["ticketId"], gw=gw_biz)
    done2 = await confirm_or_cancel_ticket(user_identity, t2["ticketId"], gw=gw_biz)
    assert done2["status"] == "succeeded"
    assert [c["path"] for c in gw_biz.calls] == [
        "/api/seckill/8/token",
        "/api/seckill/8/order",
        "/api/seckill/8/token",
        "/api/seckill/8/order",
    ]
    assert gw_biz.calls[1]["json"]["requestId"] == "pt1.sale.old.sig"
    assert gw_biz.calls[3]["json"]["requestId"] == "pt1.sale.fresh.sig"


async def test_coupon_token_reused_on_network_retry(user_identity):
    cpn_tokens = iter(["pt1.cpn.1.sig", "pt1.cpn.unexpected.sig"])
    receive_attempts = 0

    def receive_flaky(params, json_body):
        nonlocal receive_attempts
        receive_attempts += 1
        if receive_attempts == 1:
            raise GatewayError("network timeout")
        return {"userCouponId": "777"}

    gw = FakeGatewayClient({
        ("POST", "/api/user-coupons/55/token"): lambda params, json_body: {"requestId": next(cpn_tokens)},
        ("POST", "/api/user-coupons/55/receive"): receive_flaky,
        ("GET", "/api/user-coupons/receipts/777"): {"status": "ISSUED"},
    })
    ticket = await create_ticket(
        user_identity.user_id,
        action_type="coupon_receive",
        title="领券",
        summary="领券超时重试复用令牌",
        payload={"couponId": 55},
    )
    with pytest.raises(GatewayError):
        await confirm_or_cancel_ticket(user_identity, ticket["ticketId"], gw=gw)
    done = await confirm_or_cancel_ticket(user_identity, ticket["ticketId"], gw=gw)
    assert done["status"] == "succeeded"
    assert [c["path"] for c in gw.calls] == [
        "/api/user-coupons/55/token",
        "/api/user-coupons/55/receive",
        "/api/user-coupons/55/receive",
        "/api/user-coupons/receipts/777",
    ]
    assert gw.calls[1]["params"]["requestId"] == "pt1.cpn.1.sig"
    assert gw.calls[2]["params"]["requestId"] == "pt1.cpn.1.sig"


async def test_plan_reads_every_page():
    from datetime import datetime
    from app.workspace.plan_store import fetch_records

    def records(params, json_body):
        assert params["beginTime"] == "2026-12-14 00:00:00"
        assert params["endTime"] == "2026-12-20 23:59:59"
        return {"pages": 2, "list": list(range(30)) if params["pageNo"] == 1 else [30]}

    gw = FakeGatewayClient({("GET", "/api/sport/records/page"): records})
    result = await fetch_records(gw, "token", datetime(2026, 12, 14), datetime(2026, 12, 20))
    assert result["list"] == list(range(31))


async def test_gateway_client_sends_internal_source_token_only_with_bearer():
    import httpx
    from app.gateway_client import GatewayClient

    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        return httpx.Response(200, json={"code": 200, "msg": "ok", "data": {"ok": True}})

    client = GatewayClient(base_url="http://gateway.test", internal_source_token="agent-internal-secret")
    client._client = httpx.AsyncClient(base_url="http://gateway.test", transport=httpx.MockTransport(handler))
    try:
        # 已认证请求：同时携带 Authorization Bearer 与 X-Internal-Source-Token
        await client.get("/api/sport/my-types", token="jwt-123")
        # 未认证请求：不携带内部源令牌，防止蹭白名单
        await client.get("/api/seckill/list", token=None)
    finally:
        await client.close()

    assert seen_headers[0].get("authorization") == "Bearer jwt-123"
    assert seen_headers[0].get("x-internal-source-token") == "agent-internal-secret"
    assert "x-internal-source-token" not in seen_headers[1]


async def test_auto_compact_triggers_by_message_count_before_limit(
    user_identity,
    monkeypatch: pytest.MonkeyPatch,
):
    """短对话在撞到 chat_recent_messages SQL LIMIT 前应由条数上限提前触发自动压缩，防止每轮滑窗破坏 KV Cache。"""
    from app.config import settings
    from app.engine.compactor import auto_compact_message_limit, should_auto_compact
    from app.workspace.conv_store import get_conversation

    monkeypatch.setattr(settings, "chat_recent_messages", 24)
    monkeypatch.setattr(settings, "chat_max_context_chars", 20000)
    uid = user_identity.user_id
    cid = (await create_conversation(uid, title="短对话条数压缩"))["id"]
    trigger_count = auto_compact_message_limit()
    assert trigger_count == 20

    for i in range(trigger_count - 1):
        role = "user" if i % 2 == 0 else "assistant"
        await append_message(uid, cid, role=role, content=f"短句-{i}")

    conv_before = await get_conversation(uid, cid)
    assert conv_before is not None
    assert await should_auto_compact(uid, conv_before, fixed_prefix_chars=2000) is False

    await append_message(uid, cid, role="assistant", content="短句触发边界")
    conv_at_limit = await get_conversation(uid, cid)
    assert conv_at_limit is not None
    assert await should_auto_compact(uid, conv_at_limit, fixed_prefix_chars=2000) is True


async def test_auto_compact_respects_dynamic_remaining_budget_for_full_workspace(
    user_identity,
    monkeypatch: pytest.MonkeyPatch,
):
    """工作区较满时，自动压缩应按扣除固定前缀后的剩余历史预算 85% 触发，早于 build_messages 的 pop(0)。"""
    from app.config import settings
    from app.engine.compactor import should_auto_compact
    from app.workspace.conv_store import get_conversation

    monkeypatch.setattr(settings, "chat_recent_messages", 24)
    monkeypatch.setattr(settings, "chat_max_context_chars", 16000)
    uid = user_identity.user_id
    cid = (await create_conversation(uid, title="满工作区动态预算"))["id"]

    # 10 条 × 780 字 = 7,800 字（未达 20 条上限，且远低于旧版固定 13,600 字门槛）
    for i in range(10):
        role = "user" if i % 2 == 0 else "assistant"
        await append_message(uid, cid, role=role, content=f"m{i}:" + "训" * 777)

    conv = await get_conversation(uid, cid)
    assert conv is not None
    # 固定前缀轻（2,000 字）-> 剩余 14,000 * 0.85 = 11,900 -> 不触发
    assert await should_auto_compact(uid, conv, fixed_prefix_chars=2000) is False
    # 固定前缀重（7,000 字）-> 剩余 9,000 * 0.85 = 7,650 -> 在撞 9,000 pop(0) 前准时触发
    assert await should_auto_compact(uid, conv, fixed_prefix_chars=7000) is True


async def test_compact_summary_prompt_and_injection_contract(user_identity):
    """验证 COMPACT_SYSTEM 禁留旧工具结果/ID/句柄、fallback 清洗 tr_* 与 build_messages 边界声明。"""
    from app.engine.compactor import COMPACT_SYSTEM, _extractive_fallback_summary
    from app.engine.context_builder import build_messages
    from app.workspace.conv_store import get_conversation, update_compaction

    assert "600 字" in COMPACT_SYSTEM
    assert "tr_*" in COMPACT_SYSTEM
    assert "productId" in COMPACT_SYSTEM
    assert "禁止保留任何工具查询结果" in COMPACT_SYSTEM

    fb = _extractive_fallback_summary(
        "旧摘要提及 tr_abcdef123456 存档",
        [{"role": "assistant", "content": "请参考 tr_1234567890ab 中的内容"}],
    )
    assert "tr_abcdef123456" not in fb
    assert "tr_1234567890ab" not in fb
    assert "[已清理存档]" in fb

    uid = user_identity.user_id
    cid = (await create_conversation(uid, title="摘要边界声明"))["id"]
    await update_compaction(uid, cid, "用户偏好夜跑，预算 500 元内。", 8)
    conv = await get_conversation(uid, cid)
    assert conv is not None
    msgs = await build_messages(uid, conv, "继续")
    summary_sys = next(m["content"] for m in msgs if m["role"] == "system" and "覆盖至第 8 条消息" in m["content"])
    assert "历史工具结果已清理" in summary_sys
    assert "重新调用工具查询" in summary_sys


async def test_auto_compact_cleans_folded_tool_results_and_keeps_recent(
    user_identity,
    monkeypatch: pytest.MonkeyPatch,
):
    """端到端验证条数自动压缩同步清理被折叠消息的 coach_tool_result，同时保留未折叠区句柄。"""
    import json
    from types import SimpleNamespace
    from app.config import settings
    from app.engine.compactor import auto_compact_message_limit
    from app.engine.orchestrator import run_coach_chat
    from app.workspace.conv_store import get_conversation
    from app.workspace.tool_result_store import get_tool_result_by_ref, save_turn_tool_results
    from tests.conftest import make_stream_chunks

    monkeypatch.setattr(settings, "chat_recent_messages", 24)
    monkeypatch.setattr(settings, "chat_max_context_chars", 20000)
    uid = user_identity.user_id
    cid = (await create_conversation(uid, title="自动压缩清存档"))["id"]
    trigger_count = auto_compact_message_limit()

    early_msg = None
    recent_msg = None
    for i in range(trigger_count - 1):
        role = "user" if i % 2 == 0 else "assistant"
        row = await append_message(uid, cid, role=role, content=f"简短对话-{i}")
        if i == 1:
            early_msg = row
        if i == trigger_count - 2:
            recent_msg = row

    assert early_msg is not None and recent_msg is not None
    early_ref = (
        await save_turn_tool_results(
            uid,
            cid,
            message_id=early_msg["dbId"],
            message_seq=early_msg["seq"],
            incognito=False,
            full_steps=[
                {
                    "tool": "search_gear_and_deals",
                    "arguments": {"keyword": "跑鞋"},
                    "result": json.dumps({"products": [{"productId": 101, "name": "旧跑鞋"}]}),
                }
            ],
        )
    )[0]["refId"]
    recent_ref = (
        await save_turn_tool_results(
            uid,
            cid,
            message_id=recent_msg["dbId"],
            message_seq=recent_msg["seq"],
            incognito=False,
            full_steps=[
                {
                    "tool": "search_gear_and_deals",
                    "arguments": {"keyword": "护膝"},
                    "result": json.dumps({"products": [{"productId": 202, "name": "新护膝"}]}),
                }
            ],
        )
    )[0]["refId"]

    seen_chat_messages: list[list[dict]] = []

    class FakeAutoCompactLLM:
        async def _create(self, **kwargs):
            if kwargs.get("stream") is False:
                assert kwargs.get("max_tokens") == 1000
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="摘要：用户偏好夜跑，正在看运动装备。"))]
                )
            seen_chat_messages.append(list(kwargs.get("messages") or []))
            return make_stream_chunks(text="好的，我们继续。")

        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self._create))

    out = await run_coach_chat(
        user_identity,
        "触发第20条自动压缩",
        conversation_id=cid,
        llm_client=FakeAutoCompactLLM(),
    )
    assert any(n.get("kind") == "context_compacted" for n in out["notices"])

    conv_after = await get_conversation(uid, cid)
    assert conv_after is not None and conv_after["compactUntilSeq"] == trigger_count - 6
    # 被折叠的早期工具存档已物理清理，保留区工具存档完好
    assert await get_tool_result_by_ref(uid, cid, early_ref) is None
    assert await get_tool_result_by_ref(uid, cid, recent_ref) is not None

    assert seen_chat_messages
    tail = seen_chat_messages[0][-1]["content"]
    assert early_ref not in tail
    assert recent_ref in tail
