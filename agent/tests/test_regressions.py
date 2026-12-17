import pytest
from app.actions.ticket_store import create_ticket, confirm_or_cancel_ticket
from app.gateway_client import GatewayError
from app.tools.coach_tools import get_coach_snapshot, get_leaderboard_gap
from app.tools.registry import dispatch_tool
from app.tools.shop_tools import calc_best_deal
from app.workspace.conv_store import append_message, create_conversation, set_incognito
from app.workspace.lifecycle import extract_session_stage1, consolidate_user_stage2
from app.workspace.memory_store import get_extract_watermark
from app.workspace.plan_store import save_plan, read_plan
from app.workspace.sandbox import safe_join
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
        return {"candidates":[],"health_signals":[],"session_summary":"hello"}
    await extract_session_stage1(uid,cid,llm_caller=extract)
    assert "private-one" not in captured[0]

async def test_memory_batch_keeps_start(user_identity):
    uid = user_identity.user_id
    cid = (await create_conversation(uid))["id"]
    for i in range(62):
        await append_message(uid, cid, role="user" if i%2==0 else "assistant",content=f"turn-{i}")
    captured = []
    async def extract(system, prompt, size):
        captured.append(prompt)
        return {"candidates":[],"health_signals":[],"session_summary":"hello"}
    await extract_session_stage1(uid,cid,llm_caller=extract)
    assert "turn-0" in captured[0] or get_extract_watermark(uid,cid) < 1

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
    assert safe_join(uid, "_stage1", f"{cid}.json").exists()

async def test_plan_notes_round_trip(user_identity):
    uid = user_identity.user_id
    await save_plan(uid, title="Track", notes="example", items=[{"sport":"run","day":"Mon"}])
    first = read_plan(uid)
    await save_plan(uid, title="Track", notes=first.notes, items=[{"sport":"run","day":"Mon"}])
    assert read_plan(uid).notes == "example"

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
        ("POST", "/api/user-coupons/42/receive"): {"userCouponId": "981"},
        ("GET", "/api/user-coupons/receipts/981"): check,
        ("POST", "/api/orders"): {"id": "200"},
    })
    ticket = await create_ticket(user_identity.user_id, action_type="order_create", title="order",
                                 summary="test", payload={"productId": 12, "receiveCouponId": 42})
    with pytest.raises(GatewayError):
        await confirm_or_cancel_ticket(user_identity, ticket["ticketId"], gw=gw)
    assert len(gw.calls) == 2
    await confirm_or_cancel_ticket(user_identity, ticket["ticketId"], gw=gw)
    assert [call["method"] for call in gw.calls] == ["POST", "GET", "GET", "POST"]
    assert gw.calls[-1]["json"]["userCouponId"] == 981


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
