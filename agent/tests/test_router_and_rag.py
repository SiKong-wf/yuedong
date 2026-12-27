"""测试多轮指代工具路由、会话任务态持久化、混合 RAG（BM25+语义向量+RRF+精排）与离线评测防退化。"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.actions.ticket_store import confirm_or_cancel_ticket
from app.auth import UserIdentity
from app.engine.orchestrator import run_coach_chat
from app.rag.retriever import get_retriever
from app.tools.coach_tools import search_knowledge
from app.tools.registry import route_tools, select_tools
from app.tools.router import (
    TASK_STATE_MAX_CANDIDATES,
    TASK_STATE_SCHEMA_VERSION,
    build_shop_context_hint,
    is_shop_state_active,
    sanitize_task_state,
    update_task_state_from_turn,
)
from app.tools.shop_tools import propose_shop_action
from app.workspace.conv_store import (
    clear_task_state_if_matches,
    create_conversation,
    get_conversation,
    set_incognito,
    update_task_state,
)
from conftest import FakeGatewayClient, make_stream_chunks
from evals.run_eval import evaluate_rag, evaluate_routing


def test_multiturn_shop_coreference_routing_and_topic_exit(user_identity: UserIdentity):
    """验证多轮省略指代场景下的商城工具挂载与候选商品解析，以及切换话题后自动退出挂载。"""
    task_state = {
        "activeDomain": "shop",
        "updatedAtSeq": 2,
        "candidates": [
            {"index": 1, "productId": 101, "name": "碳板竞速跑鞋", "priceYuan": "¥599.00"},
            {"index": 2, "productId": 102, "name": "云感缓震慢跑鞋", "priceYuan": "¥299.00", "seckillId": 8801},
        ],
    }

    # 旧版 keyword 策略在省略商品名时漏挂商城工具
    legacy = route_tools(user_identity, "第二双还有大一码的吗", task_state=task_state, current_seq=3, strategy="keyword")
    assert legacy.shop_mounted is False

    # 新版 context 策略正确挂载商城工具并解析出第二双 productId=102
    d1 = route_tools(user_identity, "第二双还有大一码的吗", task_state=task_state, current_seq=3, strategy="context")
    assert d1.shop_mounted is True
    assert d1.resolved_candidate is not None
    assert d1.resolved_candidate["productId"] == 102
    assert "productId=102" in d1.context_hint

    d2 = route_tools(user_identity, "就要第二双，帮我用最省钱的方式拍下", task_state=task_state, current_seq=5, strategy="context")
    assert d2.shop_mounted is True
    assert d2.resolved_candidate is not None
    assert d2.resolved_candidate["productId"] == 102

    # 显式取消购买并切换到打卡话题 -> 不再挂载商城工具
    d3 = route_tools(user_identity, "算了不买了，帮我记录今天跑步半小时", task_state=task_state, current_seq=7, strategy="context")
    assert d3.shop_mounted is False


def test_task_state_expires_after_idle_turns(user_identity: UserIdentity):
    stale_state = {
        "activeDomain": "shop",
        "updatedAtSeq": 2,
        "candidates": [{"index": 1, "productId": 101, "name": "跑鞋"}],
    }
    decision = route_tools(user_identity, "今天怎么样", task_state=stale_state, current_seq=20, strategy="context")
    assert decision.shop_mounted is False


async def test_orchestrator_persists_candidates_and_injects_tail_hint(user_identity: UserIdentity):
    """端到端验证两轮对话：Turn1 搜索写回 taskState，Turn2 指代第二双挂载商城工具并注入队尾提示。"""
    gw = FakeGatewayClient(
        {
            ("GET", "/api/products/page"): {
                "list": [
                    {"id": 101, "name": "碳板跑鞋", "categoryName": "跑鞋", "price": 59900, "stock": 10, "sold": 5},
                    {"id": 102, "name": "缓震慢跑鞋", "categoryName": "跑鞋", "price": 29900, "stock": 20, "sold": 30},
                ]
            },
            ("GET", "/api/seckill/list"): [],
            ("GET", "/api/products/102"): {"id": 102, "name": "缓震慢跑鞋", "price": 29900, "stock": 20},
            ("GET", "/api/user-coupons/page"): {"list": []},
            ("GET", "/api/user-coupons/available"): [],
        }
    )

    seen_calls: list[dict] = []

    class FakeTwoTurnLLM:
        def __init__(self) -> None:
            self.step = 0

        async def _create(self, **kwargs):
            self.step += 1
            seen_calls.append({
                "tools": list(kwargs.get("tools") or []),
                "messages": list(kwargs.get("messages") or []),
            })
            if self.step == 1:
                return make_stream_chunks(tool_calls=[{"name": "search_gear_and_deals", "arguments": '{"keyword":"跑鞋"}'}])
            if self.step == 2:
                return make_stream_chunks(text="为你找到 2 双跑鞋：1. 碳板跑鞋 2. 缓震慢跑鞋")
            if self.step == 3:
                return make_stream_chunks(tool_calls=[{"name": "calc_best_deal", "arguments": '{"product_id":102,"quantity":1}'}])
            return make_stream_chunks(text="第二双缓震慢跑鞋目前最低实付 ¥299.00。")

        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self._create))

    llm = FakeTwoTurnLLM()
    r1 = await run_coach_chat(user_identity, "帮我看一下跑鞋", llm_client=llm, gw=gw)
    conv_id = r1["conversation_id"]

    conv = await get_conversation(user_identity.user_id, conv_id)
    assert conv is not None
    assert conv["taskState"]["activeDomain"] == "shop"
    assert [c["productId"] for c in conv["taskState"]["candidates"]] == [101, 102]

    r2 = await run_coach_chat(user_identity, "第二双还有大一码的吗", conversation_id=conv_id, llm_client=llm, gw=gw)
    assert r2["shop_mounted"] is True
    # 校验 Turn 2 传给模型的工具列表包含商城工具，且队尾动态消息注入了商品上下文锚点（未破坏静态前缀）
    turn2_req = seen_calls[2]
    turn2_tool_names = {t["function"]["name"] for t in turn2_req["tools"]}
    assert "calc_best_deal" in turn2_tool_names
    assert "productId=102" in turn2_req["messages"][-1]["content"]


async def test_hybrid_rag_outperforms_legacy_bigram_and_returns_citations():
    """验证混合 RAG 返回结构化引用来源，并在口语同义改写查询上显著优于旧字符匹配。"""
    res = await search_knowledge("打球把脚崴了肿起来能不能马上热敷揉一揉", limit=3, mode="hybrid_rerank")
    assert res["mode"] == "hybrid_rerank"
    assert len(res["chunks"]) >= 1
    top = res["chunks"][0]
    assert top["source"] == "injury-prevention.md"
    assert "踝关节扭伤" in top["heading"]
    assert top["citation"].startswith("[injury-prevention.md § ")

    # 验证离线评测指标达到基线红线（防后续退化）
    rag_eval = evaluate_rag()
    assert rag_eval["modes"]["hybrid_rerank"]["recall_at_3"] >= 0.95
    assert rag_eval["modes"]["hybrid_rerank"]["mrr"] > rag_eval["modes"]["legacy_bigram"]["mrr"]

    routing_eval = evaluate_routing()
    assert routing_eval["strategies"]["context"]["shop_recall"] == 1.0
    assert routing_eval["strategies"]["context"]["routing_accuracy"] > routing_eval["strategies"]["keyword"]["routing_accuracy"]


def test_task_state_schema_version_malformed_and_time_ttl(user_identity: UserIdentity):
    """验证版本号不兼容/脏 JSON 安静降级、30 分钟时间窗口过期、防呆提示与候选裁剪。"""
    # 1. 版本号不兼容或脏结构 -> 安静返回 None，绝不抛错
    assert sanitize_task_state({"v": 99, "activeDomain": "shop", "candidates": []}) is None
    assert sanitize_task_state({"v": "bad", "activeDomain": "shop"}) is None
    assert sanitize_task_state({"activeDomain": "shop", "updatedAtSeq": "not-a-num", "candidates": "broken"}) == {
        "v": TASK_STATE_SCHEMA_VERSION,
        "activeDomain": "shop",
        "updatedAtSeq": 0,
    }
    decision_bad = route_tools(user_identity, "买第2个", task_state={"v": 2, "activeDomain": "shop"}, current_seq=4)
    assert decision_bad.resolved_candidate is None

    # 2. 超过 30 分钟未碰 -> 自动过期，不再挂载或注入提示
    expired_at = (datetime.now(timezone.utc) - timedelta(minutes=35)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    stale_time_state = {
        "v": TASK_STATE_SCHEMA_VERSION,
        "taskId": "t_old12345",
        "activeDomain": "shop",
        "updatedAtSeq": 2,
        "updatedAt": expired_at,
        "candidates": [{"index": 1, "productId": 101, "name": "护膝", "priceYuan": "¥89.00"}],
    }
    assert is_shop_state_active(stale_time_state, current_seq=4) is False
    assert build_shop_context_hint(stale_time_state, None, current_seq=4) == ""
    assert (
        update_task_state_from_turn(
            stale_time_state,
            user_message="今天天气不错",
            steps=[],
            current_seq=4,
        )
        is None
    )

    # 3. 候选裁剪（最多 8 条 + 名称截断）与防呆提示文案
    many_products = [
        {"productId": i, "name": f"超长护膝商品名{'X' * 100}-{i}", "priceYuan": "¥99.00", "stock": 5, "extraHuge": "A" * 500}
        for i in range(1, 15)
    ]
    updated = update_task_state_from_turn(
        None,
        user_message="找护膝",
        steps=[{"tool": "search_gear_and_deals", "arguments": {}, "result": json.dumps({"products": many_products})}],
        current_seq=2,
    )
    assert updated is not None
    assert updated["v"] == TASK_STATE_SCHEMA_VERSION
    assert updated["taskId"].startswith("t_")
    assert "updatedAt" in updated
    assert len(updated["candidates"]) == TASK_STATE_MAX_CANDIDATES
    assert all(len(c["name"]) <= 80 and "extraHuge" not in c for c in updated["candidates"])

    hint = build_shop_context_hint(updated, updated["candidates"][0], current_seq=3)
    assert "若已换话题请忽略" in hint
    assert "实时价格库存为准" in hint


async def test_propose_order_checks_live_price_and_stock(user_identity: UserIdentity):
    """验证签发下单确认卡前实时核验商品价格与库存，绝不轻信 task_state 旧快照。"""
    # 1. 库存不足 -> 拒绝签发确认卡
    gw_oos = FakeGatewayClient({
        ("GET", "/api/products/102"): {"id": 102, "name": "弹簧护膝", "price": 17900, "stock": 0},
    })
    res_oos, card_oos = await propose_shop_action(
        user_identity,
        action="create_order",
        product_id=102,
        product_name="旧名称护膝",
        quantity=1,
        estimated_pay_yuan="¥159.00",
        gw=gw_oos,
    )
    assert card_oos is None
    assert "库存不足" in res_oos["error"]

    # 2. 涨价后按实时价展示，不再展示旧的 ¥159.00
    gw_live = FakeGatewayClient({
        ("GET", "/api/products/102"): {"id": 102, "name": "弹簧护膝（升级款）", "price": 17900, "stock": 12},
    })
    res_ok, card_ok = await propose_shop_action(
        user_identity,
        action="create_order",
        product_id=102,
        product_name="旧名称护膝",
        quantity=1,
        estimated_pay_yuan="¥159.00",
        gw=gw_live,
    )
    assert card_ok is not None
    assert "弹簧护膝（升级款）" in card_ok["summary"]
    assert "¥179.00" in card_ok["summary"]
    assert "¥159.00" not in card_ok["summary"]


async def test_order_confirm_clears_matching_task_id_only_and_incognito_clears(user_identity: UserIdentity):
    """验证下单成功仅清空匹配 taskId 的便利贴（不误删新任务），且切换无痕会清空 task_state。"""
    conv = await create_conversation(user_identity.user_id, title="护膝选购")
    conv_id = conv["id"]

    # 1. 写入旧任务 t_knee0001 并生成绑定该 taskId 的下单卡
    await update_task_state(
        user_identity.user_id,
        conv_id,
        {
            "v": 1,
            "taskId": "t_knee0001",
            "activeDomain": "shop",
            "updatedAtSeq": 2,
            "candidates": [{"index": 1, "productId": 102, "name": "弹簧护膝", "priceYuan": "¥159.00"}],
        },
    )
    gw = FakeGatewayClient({
        ("GET", "/api/products/102"): {"id": 102, "name": "弹簧护膝", "price": 15900, "stock": 10},
        ("POST", "/api/orders"): {"id": 888, "orderNo": "ORD888"},
    })
    _, card_1 = await propose_shop_action(
        user_identity,
        action="create_order",
        product_id=102,
        quantity=1,
        gw=gw,
        conv_id=conv_id,
        task_id="t_knee0001",
    )
    assert card_1 is not None

    # 模拟并发：用户在付款确认前又新搜了跑鞋，生成了新 taskId = t_shoe0002
    await update_task_state(
        user_identity.user_id,
        conv_id,
        {
            "v": 1,
            "taskId": "t_shoe0002",
            "activeDomain": "shop",
            "updatedAtSeq": 4,
            "candidates": [{"index": 1, "productId": 201, "name": "缓震跑鞋", "priceYuan": "¥399.00"}],
        },
    )

    # 确认旧护膝订单 -> 成功，但绝不能误删新跑鞋便利贴 t_shoe0002
    done_1 = await confirm_or_cancel_ticket(user_identity, card_1["ticketId"], gw=gw)
    assert done_1["status"] == "succeeded"
    conv_after_1 = await get_conversation(user_identity.user_id, conv_id)
    assert conv_after_1 is not None
    assert conv_after_1["taskState"]["taskId"] == "t_shoe0002"

    # 2. taskId 匹配时 -> 下单成功自动清空便利贴
    cleared = await clear_task_state_if_matches(user_identity.user_id, conv_id, "t_shoe0002")
    assert cleared is True
    conv_after_clear = await get_conversation(user_identity.user_id, conv_id)
    assert conv_after_clear is not None
    assert "taskState" not in conv_after_clear

    # 3. 切换无痕模式时顺手清空 task_state
    await update_task_state(
        user_identity.user_id,
        conv_id,
        {"v": 1, "taskId": "t_temp0003", "activeDomain": "shop", "updatedAtSeq": 6},
    )
    await set_incognito(user_identity.user_id, conv_id, True)
    conv_incog = await get_conversation(user_identity.user_id, conv_id)
    assert conv_incog is not None
    assert "taskState" not in conv_incog
