"""测试多轮指代工具路由、会话任务态持久化、混合 RAG（BM25+语义向量+RRF+精排）与离线评测防退化。"""

import json
from types import SimpleNamespace

from app.auth import UserIdentity
from app.engine.orchestrator import run_coach_chat
from app.rag.retriever import get_retriever
from app.tools.coach_tools import search_knowledge
from app.tools.registry import route_tools, select_tools
from app.workspace.conv_store import get_conversation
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
