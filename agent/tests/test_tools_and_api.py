"""测试聚合业务工具、优惠精算、管理员物理裁剪、零 Token 脉搏与 FastAPI 真流式端到端链路。"""

from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.auth import UserIdentity
from app.engine.orchestrator import stream_coach_chat
from app.engine.pulse import build_coach_pulse
from app.main import app
from app.tools.coach_tools import get_coach_snapshot
from app.tools.registry import select_tools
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


def test_progressive_tool_disclosure_and_admin_pruning(user_identity: UserIdentity, admin_identity: UserIdentity):
    normal_tools = {t["function"]["name"] for t in select_tools(user_identity, "今天练啥")}
    assert "search_gear_and_deals" not in normal_tools
    assert "admin_audit_overview" not in normal_tools

    shop_tools = {t["function"]["name"] for t in select_tools(user_identity, "想买个护膝看看有没有优惠券")}
    assert "search_gear_and_deals" in shop_tools
    assert "calc_best_deal" in shop_tools
    assert "admin_audit_overview" not in shop_tools

    admin_tools = {t["function"]["name"] for t in select_tools(admin_identity, "巡检一下异常记录")}
    assert "admin_audit_overview" in admin_tools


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
