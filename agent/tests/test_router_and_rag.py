"""测试数据库驱动的延迟工具目录、混合 RAG（BM25+语义向量+RRF+精排）与下单实时价格库存核验。"""

import json
import re
from types import SimpleNamespace

from app.auth import UserIdentity
from app.engine.orchestrator import run_coach_chat
from app.tools.coach_tools import search_knowledge
from app.tools.registry import dispatch_tool, resolve_tools_for_turn
from app.tools.shop_tools import propose_shop_action
from app.tools.tool_store import set_tool_enabled, upsert_tool_entry
from conftest import FakeGatewayClient, make_stream_chunks
from evals.run_eval import evaluate_rag, evaluate_routing


async def test_orchestrator_deferred_tools_and_tool_result_recall_flow(user_identity: UserIdentity):
    """端到端验证延迟工具目录 + read_tool_result 两轮导购：Turn1 搜索写外置骨架，Turn2 按句柄回查 productId 再算价。"""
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
            msgs = list(kwargs.get("messages") or [])
            seen_calls.append({
                "tools": list(kwargs.get("tools") or []),
                "messages": msgs,
            })
            if self.step == 1:
                return make_stream_chunks(
                    tool_calls=[{"name": "get_tool_doc", "arguments": '{"names":["search_gear_and_deals"]}'}]
                )
            if self.step == 2:
                return make_stream_chunks(
                    tool_calls=[{
                        "name": "run_tool",
                        "arguments": '{"name":"search_gear_and_deals","args":{"keyword":"跑鞋"}}',
                    }]
                )
            if self.step == 3:
                return make_stream_chunks(text="为你找到 2 双跑鞋：1. 碳板跑鞋 2. 缓震慢跑鞋")
            if self.step == 4:
                tail_text = msgs[-1]["content"]
                m = re.search(r"(tr_[a-f0-9]{12})\(search_gear_and_deals", tail_text)
                assert m is not None, f"Turn2 队尾未找到 search_gear_and_deals 句柄：{tail_text}"
                return make_stream_chunks(
                    tool_calls=[{"name": "read_tool_result", "arguments": json.dumps({"ref_id": m.group(1)})}]
                )
            if self.step == 5:
                return make_stream_chunks(
                    tool_calls=[{
                        "name": "run_tool",
                        "arguments": '{"name":"calc_best_deal","args":{"product_id":102,"quantity":1}}',
                    }]
                )
            return make_stream_chunks(text="第二双缓震慢跑鞋目前最低实付 ¥299.00。")

        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self._create))

    llm = FakeTwoTurnLLM()
    r1 = await run_coach_chat(user_identity, "帮我看一下跑鞋", llm_client=llm, gw=gw)
    conv_id = r1["conversation_id"]
    assert r1["route_reason"] == "deferred_db_catalog"

    r2 = await run_coach_chat(user_identity, "第二双怎么买最划算", conversation_id=conv_id, llm_client=llm, gw=gw)
    assert "299.00" in r2["answer"]

    # Turn 1 与 Turn 2 传给模型的 tools 列表完全稳定一致（核心 + get_tool_doc + run_tool + read_tool_result），保护 Prefix KV Cache
    turn1_tool_names = [t["function"]["name"] for t in seen_calls[0]["tools"]]
    turn2_req = seen_calls[3]
    turn2_tool_names = [t["function"]["name"] for t in turn2_req["tools"]]
    assert turn1_tool_names == turn2_tool_names
    assert {"get_tool_doc", "run_tool", "read_tool_result"} <= set(turn2_tool_names)
    assert "calc_best_deal" not in turn2_tool_names
    assert "calc_best_deal" in turn2_req["messages"][1]["content"]
    assert "[可回查历史工具存档" in turn2_req["messages"][-1]["content"]


async def test_db_tool_registry_catalog_expansion_disable_and_guards(
    user_identity: UserIdentity,
    admin_identity: UserIdentity,
):
    """验证数据库表驱动扩容无需改系统提示词、热停用即时拦截，以及权限/无痕双层硬守门。"""
    # 1. 普通用户默认：eager 核心 + 3 个元工具，目录含商城与记忆，绝不含管理员工具
    d_user = await resolve_tools_for_turn(user_identity, "今天练什么", strategy="deferred")
    tool_names = {t["function"]["name"] for t in d_user.tools}
    assert {"get_coach_snapshot", "search_knowledge", "get_tool_doc", "run_tool", "read_tool_result"} <= tool_names
    assert "search_gear_and_deals" not in tool_names
    assert "admin_audit_overview" not in tool_names
    assert "search_gear_and_deals" in d_user.tool_catalog
    assert "admin_audit_overview" not in d_user.tool_catalog

    # 2. 管理员目录包含 admin_audit_overview；普通用户调 get_tool_doc / run_tool 查管理员工具必须被拒
    d_admin = await resolve_tools_for_turn(admin_identity, "看看巡检", strategy="deferred")
    assert "admin_audit_overview" in d_admin.tool_catalog

    doc_denied = await dispatch_tool("get_tool_doc", {"names": ["admin_audit_overview"]}, user_identity)
    doc_denied_data = json.loads(doc_denied.output_json)
    assert doc_denied_data["docs"] == []
    assert doc_denied_data["denied"][0]["tool"] == "admin_audit_overview"

    run_denied = await dispatch_tool("run_tool", {"name": "admin_audit_overview", "args": {}}, user_identity)
    assert run_denied.status == "blocked"
    assert run_denied.hook["rule"] == "admin_guard"

    # 3. 无痕模式：目录与 get_tool_doc / run_tool 均物理拦截记忆工具，且不加载 get_coach_snapshot
    d_inc = await resolve_tools_for_turn(user_identity, "帮我记一下", incognito=True, strategy="deferred")
    inc_names = {t["function"]["name"] for t in d_inc.tools}
    assert "get_coach_snapshot" not in inc_names
    assert "save_note" not in d_inc.tool_catalog
    assert "search_gear_and_deals" in d_inc.tool_catalog
    inc_doc = await dispatch_tool("get_tool_doc", {"names": ["save_note"]}, user_identity, incognito=True)
    assert json.loads(inc_doc.output_json)["denied"][0]["tool"] == "save_note"
    inc_run = await dispatch_tool(
        "run_tool",
        {"name": "save_note", "args": {"note_type": "profile", "title": "x", "body": "y"}},
        user_identity,
        incognito=True,
    )
    assert inc_run.status == "blocked"
    assert inc_run.hook["rule"] == "incognito_guard"

    # 4. 表内动态新增一条自定义工具 -> 无需改动系统提示词即可自动出现在目录与 get_tool_doc 中
    await upsert_tool_entry(
        tool_name="custom_vo2max_calc",
        short_desc="估算最大摄氧量与训练配速区间",
        full_schema={
            "type": "function",
            "function": {
                "name": "custom_vo2max_calc",
                "description": "估算最大摄氧量",
                "parameters": {
                    "type": "object",
                    "properties": {"cooper_meters": {"type": "integer"}},
                    "required": ["cooper_meters"],
                },
            },
        },
        category="training",
        mount_mode="deferred",
    )
    d_after_add = await resolve_tools_for_turn(user_identity, "测一下有氧能力", strategy="deferred")
    assert "custom_vo2max_calc" in d_after_add.tool_catalog
    assert "估算最大摄氧量与训练配速区间" in d_after_add.tool_catalog
    doc_custom = await dispatch_tool("get_tool_doc", {"names": ["custom_vo2max_calc"]}, user_identity)
    doc_custom_data = json.loads(doc_custom.output_json)
    assert doc_custom_data["docs"][0]["name"] == "custom_vo2max_calc"
    assert "cooper_meters" in doc_custom_data["docs"][0]["parameters"]["properties"]

    # 5. run_tool 缺必填参数 -> 自动返回 missingRequired 与 parameters schema 方便自愈
    missing_res = await dispatch_tool("run_tool", {"name": "calc_best_deal", "args": {}}, user_identity)
    missing_data = json.loads(missing_res.output_json)
    assert missing_res.status == "error"
    assert "product_id" in missing_data["missingRequired"]
    assert "parameters" in missing_data

    # 6. 表内热停用工具 -> 目录消失，且 get_tool_doc / run_tool 立即拦截
    await set_tool_enabled("calc_best_deal", False)
    d_disabled = await resolve_tools_for_turn(user_identity, "帮我算下优惠", strategy="deferred")
    assert "calc_best_deal" not in d_disabled.tool_catalog
    run_disabled = await dispatch_tool("run_tool", {"name": "calc_best_deal", "args": {"product_id": 102}}, user_identity)
    assert run_disabled.status == "blocked"
    assert run_disabled.hook["rule"] == "tool_disabled"


async def test_hybrid_rag_outperforms_legacy_bigram_and_returns_citations():
    """验证混合 RAG 返回结构化引用来源，并在口语同义改写查询上显著优于旧字符匹配。"""
    res = await search_knowledge("打球把脚崴了肿起来能不能马上热敷揉一揉", limit=3, mode="hybrid_rerank")
    assert res["mode"] == "hybrid_rerank"
    assert len(res["chunks"]) >= 1
    top = res["chunks"][0]
    assert top["source"] == "injury-prevention.md"
    assert "踝关节扭伤" in top["heading"]
    assert top["citation"].startswith("[injury-prevention.md § ")

    rag_eval = evaluate_rag()
    assert rag_eval["modes"]["hybrid_rerank"]["recall_at_3"] >= 0.95
    assert rag_eval["modes"]["hybrid_rerank"]["mrr"] > rag_eval["modes"]["legacy_bigram"]["mrr"]

    routing_eval = await evaluate_routing()
    assert routing_eval["strategies"]["deferred"]["shop_recall"] == 1.0
    assert routing_eval["strategies"]["deferred"]["avg_tools_mounted"] < routing_eval["strategies"]["full"]["avg_tools_mounted"]


async def test_propose_order_checks_live_price_and_stock(user_identity: UserIdentity):
    """验证签发下单确认卡前实时核验商品价格与库存，绝不轻信任何旧快照。"""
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
