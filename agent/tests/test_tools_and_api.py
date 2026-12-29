"""测试聚合业务工具、优惠精算、管理员物理裁剪、零 Token 脉搏与 FastAPI 真流式端到端链路。"""

from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.auth import UserIdentity
from app.engine.orchestrator import stream_coach_chat
from app.engine.pulse import build_coach_pulse
from app.main import app
from app.tools.coach_tools import get_coach_snapshot
from app.tools.registry import resolve_tools_for_turn
from app.tools.shop_tools import calc_best_deal
from app.workspace.plan_store import save_plan
from conftest import FakeGatewayClient, make_stream_chunks


async def test_coach_snapshot_and_plan_reconciliation(user_identity: UserIdentity):
    now = datetime.now()
    await save_plan(
        user_identity.user_id,
        title="减脂课表",
        items=[
            {"day": "周一", "sport": "慢跑", "target_min": 40},
            {"day": "周四", "sport": "哑铃力量", "target_min": 30},
        ],
    )
    gw = FakeGatewayClient(
        {
            ("GET", "/api/sport/my-types"): [{"id": 1, "name": "慢跑", "icon": "🏃"}],
            ("GET", "/api/sport/records/page"): {
                "list": [
                    {
                        "id": 100,
                        "userSportId": 1,
                        "sportName": "慢跑",
                        "duration": 2400,
                        "submitTime": now.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                ]
            },
            ("GET", "/api/points/today"): {
                "totalPoints": 5,
                "items": [{"type": 1, "typeName": "运动积分", "points": 4, "maxPoints": 100}],
            },
            ("GET", "/api/sign-records"): {"month": now.strftime("%Y-%m"), "signedDays": [], "continuousDays": 6},
            ("GET", "/api/boards/total/my-rank"): {"seasonId": 1, "seasonName": "12月赛季", "myRank": 12, "myPoints": 88},
        }
    )

    snap = await get_coach_snapshot(user_identity, gw=gw)
    assert snap["todayPoints"]["sportRemainingCap"] == 96
    assert snap["sign"]["signedToday"] is False
    assert snap["sign"]["milestone"]["nextTargetDays"] == 7
    assert snap["sign"]["milestone"]["daysNeeded"] == 1
    assert snap["planProgress"]["completedItems"] == 1
    assert snap["planProgress"]["totalItems"] == 2
    assert snap["planProgress"]["completionRate"] == 57


async def test_calc_best_deal_compares_seckill_and_coupons(user_identity: UserIdentity):
    gw = FakeGatewayClient(
        {
            ("GET", "/api/products/105"): {"id": 105, "name": "运动护膝", "price": 12000, "stock": 20},
            ("GET", "/api/user-coupons/page"): {
                "list": [
                    {"id": 501, "couponId": 1, "name": "85折券", "discountType": 2, "discountValue": 85, "status": 1}
                ]
            },
            ("GET", "/api/user-coupons/available"): [
                {"id": 2, "name": "无门槛减30元", "discountType": 1, "discountValue": 3000, "available": True, "received": False}
            ],
            ("GET", "/api/seckill/list"): [
                {"id": 88, "productId": 105, "seckillPrice": 8500, "availableStock": 5, "perUserLimit": 1, "myBought": 0}
            ],
        }
    )

    deal = await calc_best_deal(user_identity, product_id=105, quantity=1, gw=gw)
    # 120元原价 vs 85折(102元) vs 无门槛减30(90元) vs 秒杀(85元) -> 秒杀最优
    assert deal["bestOption"]["strategy"] == "seckill"
    assert deal["bestOption"]["payFen"] == 8500
    assert deal["bestOption"]["payYuan"] == "¥85.00"


async def test_progressive_tool_disclosure_and_admin_pruning(user_identity: UserIdentity, admin_identity: UserIdentity):
    user_decision = await resolve_tools_for_turn(user_identity, "今天练啥")
    user_tools = {t["function"]["name"] for t in user_decision.tools}
    assert "search_gear_and_deals" not in user_tools
    assert "admin_audit_overview" not in user_tools
    assert "read_tool_result" in user_tools
    assert "search_gear_and_deals" in user_decision.tool_catalog
    assert "admin_audit_overview" not in user_decision.tool_catalog

    admin_decision = await resolve_tools_for_turn(admin_identity, "巡检一下异常记录")
    assert "admin_audit_overview" in admin_decision.tool_catalog

    admin_full = await resolve_tools_for_turn(admin_identity, "巡检一下异常记录", strategy="full")
    admin_full_tools = {t["function"]["name"] for t in admin_full.tools}
    assert "admin_audit_overview" in admin_full_tools


async def test_coach_pulse_generates_dynamic_capsules(user_identity: UserIdentity):
    now = datetime.now()
    unpaid_created = (now - timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    gw = FakeGatewayClient(
        {
            ("GET", "/api/points/today"): {"totalPoints": 0, "items": [{"type": 1, "points": 0, "maxPoints": 100}]},
            ("GET", "/api/sign-records"): {"month": now.strftime("%Y-%m"), "signedDays": [], "continuousDays": 6},
            ("GET", "/api/sport/records/page"): {"list": []},
            ("GET", "/api/orders/page"): {"list": [{"orderNo": "YD202612060001", "createTime": unpaid_created}]},
            ("GET", "/api/boards/total/my-rank"): {"seasonName": "12月赛季", "myRank": 8, "myPoints": 120},
        }
    )
    pulse = await build_coach_pulse(user_identity, gw=gw, now=now)
    tags = [c["tag"] for c in pulse["capsules"]]
    assert "🔥 连签冲刺" in tags
    assert "⏰ 待付订单" in tags


async def test_true_streaming_orchestrator_with_tool_and_notice(user_identity: UserIdentity):
    gw = FakeGatewayClient(
        {
            ("POST", "/api/sign-records"): {"signDays": 7, "signPoints": 1, "rewardPoints": 10, "totalPoints": 11},
        }
    )

    call_count = {"n": 0}

    class FakeLLM:
        class _Completions:
            async def create(self, **kwargs):
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return make_stream_chunks(tool_calls=[{"name": "check_in_today", "arguments": "{}"}])
                return make_stream_chunks(text="已经帮你完成今日签到，恭喜满 7 天拿到 11 分！")

        chat = SimpleNamespace(completions=_Completions())

    events = []
    async for ev in stream_coach_chat(user_identity, "帮我签个到", llm_client=FakeLLM(), gw=gw):
        events.append(ev)

    event_types = [e["event"] for e in events]
    assert event_types[0] == "start"
    assert "tool" in event_types
    assert "notice" in event_types
    assert event_types.count("delta") >= 2  # 确认逐段流式增量输出
    assert event_types[-1] == "done"
    assert "11 分" in events[-1]["data"]["answer"]


def test_fastapi_endpoints_auth_and_workspace_crud():
    client = TestClient(app)
    # 健康检查公开可达
    assert client.get("/agent/health").status_code == 200
    # 缺少网关身份头必须 401
    assert client.get("/agent/conversations").status_code == 401

    headers = {"Authorization": "Bearer demo-token", "X-User-Id": "2", "X-User-Role": "USER"}
    created = client.post("/agent/conversations", json={"title": "测试对话", "incognito": False}, headers=headers)
    assert created.status_code == 200
    conv_id = created.json()["id"]

    # 保存与读取健康档案
    h_put = client.put(
        "/agent/workspace/health",
        json={"basicInfo": "176cm 74kg", "equipment": ["哑铃"], "forbiddenActions": ["跳绳"], "conditions": []},
        headers=headers,
    )
    assert h_put.status_code == 200
    h_get = client.get("/agent/workspace/health", headers=headers)
    assert "跳绳" in h_get.json()["health"]["forbiddenActions"]

    # 切换无痕并删除会话
    assert client.patch(f"/agent/conversations/{conv_id}", json={"incognito": True}, headers=headers).json()["incognito"] is True
    assert client.delete(f"/agent/conversations/{conv_id}", headers=headers).status_code == 200


async def test_concurrent_read_only_tools_run_in_parallel(user_identity: UserIdentity, monkeypatch):
    """验证同轮多个 L0 只读工具并发执行（peak=2 且工具阶段耗时≈单次），写工具保持严格串行（peak=1）。"""
    import asyncio
    import time
    from app.engine import orchestrator as orch_mod
    from app.tools.registry import ToolExecResult

    active = {"cur": 0, "peak": 0}
    tool_window = {"start": None, "end": 0.0}

    async def slow_dispatch(name, args, identity, **kwargs):
        now = time.perf_counter()
        if tool_window["start"] is None:
            tool_window["start"] = now
        active["cur"] += 1
        active["peak"] = max(active["peak"], active["cur"])
        await asyncio.sleep(0.10)
        active["cur"] -= 1
        tool_window["end"] = time.perf_counter()
        return ToolExecResult(output_json='{"ok": true}', exec_ms=100)

    monkeypatch.setattr(orch_mod, "dispatch_tool", slow_dispatch)

    step = {"n": 0}

    class FakeParallelLLM:
        async def _create(self, **kwargs):
            step["n"] += 1
            if step["n"] == 1:
                return make_stream_chunks(
                    tool_calls=[
                        {"name": "search_knowledge", "arguments": '{"query":"积分"}'},
                        {"name": "get_leaderboard_gap", "arguments": "{}"},
                    ]
                )
            return make_stream_chunks(text="已并发查完规则与榜单。")

        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self._create))

    res = await orch_mod.run_coach_chat(user_identity, "查下积分规则和我的排名", llm_client=FakeParallelLLM())
    tool_span = tool_window["end"] - (tool_window["start"] or 0.0)
    assert active["peak"] == 2
    assert tool_span < 0.17
    assert "并发查完" in res["answer"]

    # 含写工具（check_in_today）同轮调用必须退回串行（peak=1）
    active["cur"] = 0
    active["peak"] = 0
    step["n"] = 0

    class FakeSerialWriteLLM:
        async def _create(self, **kwargs):
            step["n"] += 1
            if step["n"] == 1:
                return make_stream_chunks(
                    tool_calls=[
                        {"name": "check_in_today", "arguments": "{}"},
                        {"name": "get_leaderboard_gap", "arguments": "{}"},
                    ]
                )
            return make_stream_chunks(text="已顺序完成签到和榜单查询。")

        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self._create))

    await orch_mod.run_coach_chat(user_identity, "签个到并看排名", llm_client=FakeSerialWriteLLM())
    assert active["peak"] == 1


async def test_conversation_compact_manual_http_and_auto_threshold(user_identity: UserIdentity, monkeypatch):
    """验证 /compact 手动指令、HTTP 压缩接口与超预算自动压缩闭环。"""
    from app.config import settings
    from app.engine.orchestrator import run_coach_chat
    from app.workspace.conv_store import append_message, create_conversation, get_conversation

    conv = await create_conversation(user_identity.user_id, title="长对话测试")
    cid = conv["id"]
    for i in range(12):
        role = "user" if i % 2 == 0 else "assistant"
        await append_message(user_identity.user_id, cid, role=role, content=f"第{i+1}条历史内容：" + ("训练复盘细节" * 40))

    class FakeCompactLLM:
        async def _create(self, **kwargs):
            if kwargs.get("stream") is False:
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="压缩摘要：已讨论 12 条训练复盘。"))])
            return make_stream_chunks(text="收到，已按压缩后的上下文继续。")

        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self._create))

    # 1. 手动输入 /compact 指令
    comp_out = await run_coach_chat(user_identity, "/compact", conversation_id=cid, llm_client=FakeCompactLLM())
    assert comp_out["compacted"] is True
    assert comp_out["folded_count"] == 8
    updated = await get_conversation(user_identity.user_id, cid)
    assert updated is not None and updated["compactUntilSeq"] == 8
    assert "压缩摘要" in updated["compactSummary"]

    # 2. 自动阈值触发压缩（调低预算模拟逼近上限）
    for i in range(10):
        role = "user" if i % 2 == 0 else "assistant"
        await append_message(user_identity.user_id, cid, role=role, content=f"新增{i}：" + ("配速与心率记录" * 35))
    monkeypatch.setattr(settings, "chat_max_context_chars", 2400)
    auto_out = await run_coach_chat(user_identity, "总结下接下来怎么练", conversation_id=cid, llm_client=FakeCompactLLM())
    assert any(n.get("kind") == "context_compacted" for n in auto_out["notices"])
    updated2 = await get_conversation(user_identity.user_id, cid)
    assert updated2 is not None and updated2["compactUntilSeq"] > 8

    # 3. HTTP 接口 POST /agent/conversations/{id}/compact
    client = TestClient(app)
    headers = {"Authorization": "Bearer demo-token", "X-User-Id": str(user_identity.user_id), "X-User-Role": "USER"}
    http_res = client.post(f"/agent/conversations/{cid}/compact?keep_recent=2", headers=headers)
    assert http_res.status_code == 200
    assert http_res.json()["ok"] is True
