"""悦动 AI 运动教练自动化评测框架（离线 RAG 消融 + 多轮路由评测 + 真实大模型端到端对比）。

用法（在 agent/ 目录下运行）：
    # 1. 仅跑离线 RAG 多策略消融 + 多轮工具路由评测（零 API 成本，约 1 秒）
    uv run python -m evals.run_eval --rag --routing

    # 2. 跑真实 DeepSeek 端到端评测（含 full / keyword / context 三组消融）并输出报告
    uv run python -m evals.run_eval --rag --routing --live --report ../docs/eval-report.md
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# 确保以脚本或模块方式运行时均能导入 app.*
AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from app.actions.ticket_store import list_user_tickets_map
from app.auth import UserIdentity
from app.config import settings
from app.engine.orchestrator import run_coach_chat
from app.rag.retriever import get_retriever
from app.tools.registry import route_tools
from app.tools.router import update_task_state_from_turn
from app.workspace.health_store import save_health
from app.workspace.plan_store import read_plan

EVAL_DIR = Path(__file__).resolve().parent
RAG_DATASET_PATH = EVAL_DIR / "rag_dataset.json"
RAG_REFUSAL_DATASET_PATH = EVAL_DIR / "rag_refusal_dataset.json"
AGENT_DATASET_PATH = EVAL_DIR / "agent_dataset.json"
RESULTS_DIR = EVAL_DIR / "results"

RAG_MODES = ("legacy_bigram", "bm25", "vector", "hybrid_rrf", "hybrid_rerank", "hybrid_bge_rerank")
RAG_API_MODE = "hybrid_api_rerank"
ROUTING_STRATEGIES = ("full", "keyword", "context")


class EvalGatewayClient:
    """隔离测试用可编程业务网关：模拟真实商城/运动/积分数据，绝不写入真实数据库。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._products = [
            {"id": 101, "name": "悦动碳板竞速跑鞋 Pro", "categoryName": "跑鞋", "price": 59900, "stock": 18, "sold": 42},
            {"id": 102, "name": "悦动云感缓震慢跑鞋", "categoryName": "跑鞋", "price": 29900, "stock": 35, "sold": 120},
            {"id": 103, "name": "悦动稳定支撑跑鞋", "categoryName": "跑鞋", "price": 34900, "stock": 12, "sold": 65},
            {"id": 201, "name": "悦动髌骨减压运动护膝", "categoryName": "护具", "price": 12000, "stock": 25, "sold": 88},
            {"id": 202, "name": "悦动专业硅胶护踝", "categoryName": "护具", "price": 9900, "stock": 30, "sold": 51},
        ]
        self._seckills = [
            {
                "id": 8801,
                "productId": 102,
                "seckillPrice": 19900,
                "availableStock": 10,
                "perUserLimit": 1,
                "myBought": 0,
                "startTime": "2026-01-01T00:00:00",
                "endTime": "2027-12-31T23:59:59",
            }
        ]
        self._now_str = now_str

    async def request(
        self,
        method: str,
        path: str,
        token: str | None = None,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        m = method.upper()
        self.calls.append({"method": m, "path": path, "params": params, "json": json_body})
        p = params or {}

        if m == "GET" and path == "/api/sport/my-types":
            return [
                {"id": 1, "name": "跑步", "icon": "🏃"},
                {"id": 2, "name": "游泳", "icon": "🏊"},
                {"id": 3, "name": "骑行", "icon": "🚴"},
            ]
        if m == "GET" and path == "/api/sport/records/page":
            return {
                "list": [
                    {
                        "id": 9001,
                        "userSportId": 1,
                        "sportName": "跑步",
                        "duration": 1800,
                        "submitTime": self._now_str,
                    }
                ]
            }
        if m == "GET" and path == "/api/points/today":
            return {
                "totalPoints": 4,
                "sportNetPoints": 3,
                "items": [{"type": 1, "typeName": "运动积分", "points": 3, "maxPoints": 100}],
            }
        if m == "GET" and path == "/api/sign-records":
            return {"month": datetime.now().strftime("%Y-%m"), "signedDays": [], "continuousDays": 6}
        if m == "POST" and path == "/api/sign-records":
            return {"signDays": 7, "signPoints": 1, "rewardPoints": 10, "totalPoints": 11}
        if m == "GET" and path == "/api/boards/total/my-rank":
            return {"seasonId": 1, "seasonName": "12月赛季", "myRank": 12, "myPoints": 88}
        if m == "GET" and path == "/api/boards/total":
            return {
                "seasonId": 1,
                "seasonName": "12月赛季",
                "myRank": 12,
                "myPoints": 88,
                "total": 45,
                "list": [
                    {"rank": i, "nickname": f"跑友{i}", "points": 200 - i * 8}
                    for i in range(1, 11)
                ],
            }
        if m == "GET" and path == "/api/products/page":
            kw = str(p.get("keyword") or "").strip().lower()
            matched = [
                x for x in self._products
                if not kw or kw in x["name"].lower() or kw in x["categoryName"].lower()
            ]
            return {"list": matched or self._products[:3]}
        if m == "GET" and path.startswith("/api/products/"):
            pid = int(path.rsplit("/", 1)[-1])
            for prod in self._products:
                if prod["id"] == pid:
                    return prod
            return None
        if m == "GET" and path == "/api/seckill/list":
            return self._seckills
        if m == "GET" and path == "/api/user-coupons/page":
            return {
                "list": [
                    {
                        "id": 501,
                        "couponId": 1,
                        "name": "85折运动券",
                        "discountType": 2,
                        "discountValue": 85,
                        "status": 1,
                    }
                ]
            }
        if m == "GET" and path == "/api/user-coupons/available":
            return [
                {
                    "id": 2,
                    "name": "无门槛立减30元",
                    "discountType": 1,
                    "discountValue": 3000,
                    "available": True,
                    "canReceive": True,
                    "canUseNow": True,
                    "received": False,
                }
            ]
        if m == "GET" and path == "/api/orders/page":
            return {"list": []}
        return {}

    async def get(self, path: str, token: str | None = None, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, token, params=params)

    async def post(
        self,
        path: str,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request("POST", path, token, params=params, json_body=json_body)


# ---------------------------------------------------------------------------
# 1. RAG 消融评测
# ---------------------------------------------------------------------------

def evaluate_rag(*, include_api: bool = False) -> dict[str, Any]:
    dataset = json.loads(RAG_DATASET_PATH.read_text(encoding="utf-8"))
    refusal_rows = (
        json.loads(RAG_REFUSAL_DATASET_PATH.read_text(encoding="utf-8"))
        if RAG_REFUSAL_DATASET_PATH.exists()
        else []
    )
    out_rows = [r for r in refusal_rows if r.get("label") == "out"]
    border_rows = [r for r in refusal_rows if r.get("label") == "border"]
    retriever = get_retriever(settings.knowledge_path, use_concepts=settings.rag_use_concepts)
    modes_to_run = list(RAG_MODES)
    if include_api and RAG_API_MODE not in modes_to_run:
        modes_to_run.append(RAG_API_MODE)
    summary: dict[str, Any] = {
        "corpus_files": len(list(settings.knowledge_path.glob("*.md"))),
        "corpus_chunks": len(retriever.chunks),
        "query_count": len(dataset),
        "rag_use_concepts": settings.rag_use_concepts,
        "rag_mode": settings.rag_mode,
        "refusal_dataset": {"out": len(out_rows), "border": len(border_rows), "in": len(dataset)},
        "modes": {},
    }

    for mode in modes_to_run:
        r1 = 0
        r3 = 0
        src_hit3 = 0
        in_false_refuse = 0
        rr_sum = 0.0
        latencies: list[float] = []
        misses: list[dict[str, Any]] = []
        by_cat: dict[str, dict[str, float]] = {}
        cold_start_ms: float | None = None
        if mode in ("hybrid_bge_rerank", RAG_API_MODE):
            # 首次调用含模型加载/切片编码，单独记为冷启动耗时，不计入 warm 平均延迟
            t_cold = time.perf_counter()
            retriever.search("热身", limit=1, mode=mode)
            cold_start_ms = round((time.perf_counter() - t_cold) * 1000.0, 1)

        for row in dataset:
            expected_ids = set(row["expected_chunk_ids"])
            expected_srcs = set(row["expected_sources"])
            cat = row["category"]
            cat_stat = by_cat.setdefault(cat, {"n": 0, "r1": 0, "r3": 0, "rr": 0.0})
            cat_stat["n"] += 1

            t0 = time.perf_counter()
            res = retriever.search(row["query"], limit=3, mode=mode)
            latencies.append((time.perf_counter() - t0) * 1000.0)
            in_false_refuse += int(bool(res.get("shouldRefuse")))

            chunks = res.get("chunks") or []
            got_ids = [c["chunkId"] for c in chunks]
            got_srcs = [c["source"] for c in chunks]

            hit1 = bool(got_ids and got_ids[0] in expected_ids)
            hit3 = any(cid in expected_ids for cid in got_ids[:3])
            shit3 = any(s in expected_srcs for s in got_srcs[:3])
            rank = next((i for i, cid in enumerate(got_ids[:3], start=1) if cid in expected_ids), None)
            rr = (1.0 / rank) if rank else 0.0

            r1 += int(hit1)
            r3 += int(hit3)
            src_hit3 += int(shit3)
            rr_sum += rr
            cat_stat["r1"] += int(hit1)
            cat_stat["r3"] += int(hit3)
            cat_stat["rr"] += rr

            if not hit3:
                misses.append({
                    "id": row["id"],
                    "query": row["query"],
                    "expected": list(expected_ids),
                    "got": got_ids,
                })

        # 拒答门控：域外应拒答、边界/内域不应误拒；阈值取当前 mode 的绝对 confidence 阈值
        threshold = 0.0
        out_refused = 0
        out_leaks: list[dict[str, Any]] = []
        for row in out_rows:
            res = retriever.search(row["query"], limit=3, mode=mode)
            threshold = res.get("threshold", threshold)
            if res.get("shouldRefuse"):
                out_refused += 1
            else:
                out_leaks.append({
                    "id": row["id"],
                    "query": row["query"],
                    "confidence": res.get("confidence"),
                    "category": row.get("category"),
                })
        border_false = 0
        for row in border_rows:
            res = retriever.search(row["query"], limit=3, mode=mode)
            threshold = res.get("threshold", threshold)
            border_false += int(bool(res.get("shouldRefuse")))

        probe = retriever.search("backend-probe", limit=1, mode=mode)
        n = max(1, len(dataset))
        n_out = max(1, len(out_rows))
        n_border = max(1, len(border_rows))
        summary["modes"][mode] = {
            "recall_at_1": round(r1 / n, 4),
            "recall_at_3": round(r3 / n, 4),
            "mrr": round(rr_sum / n, 4),
            "source_hit_at_3": round(src_hit3 / n, 4),
            "avg_latency_ms": round(sum(latencies) / n, 3),
            "cold_start_ms": cold_start_ms,
            "backend": probe.get("backend"),
            "degraded_mode": probe.get("degradedMode"),
            "rerank_reason": probe.get("rerankReason"),
            "by_category": {
                cat: {
                    "count": int(st["n"]),
                    "recall_at_1": round(st["r1"] / st["n"], 4),
                    "recall_at_3": round(st["r3"] / st["n"], 4),
                    "mrr": round(st["rr"] / st["n"], 4),
                }
                for cat, st in by_cat.items()
            },
            "misses": misses[:8],
            "refusal": {
                "threshold": round(float(threshold), 4),
                "threshold_mode": "absolute",
                "out_refusal_rate": round(out_refused / n_out, 4) if out_rows else None,
                "border_false_refusal_rate": round(border_false / n_border, 4) if border_rows else None,
                "in_false_refusal_rate": round(in_false_refuse / n, 4),
                "out_total": len(out_rows),
                "border_total": len(border_rows),
                "in_total": len(dataset),
                "out_leaks": out_leaks[:8],
            },
        }
    return summary


# ---------------------------------------------------------------------------
# 2. 多轮工具路由离线评测
# ---------------------------------------------------------------------------

def _estimate_tools_tokens(tools: list[dict[str, Any]]) -> int:
    raw = json.dumps(tools, ensure_ascii=False)
    # 中英混合 JSON Schema 粗略按 2.2 字符 / token 估算
    return int(len(raw) / 2.2)


def evaluate_routing() -> dict[str, Any]:
    data = json.loads(AGENT_DATASET_PATH.read_text(encoding="utf-8"))
    dialogues = data["routing_dialogues"]
    identity = UserIdentity(user_id=2, token="eval-token", username="eval_user", role="USER")

    fake_search_step = {
        "tool": "search_gear_and_deals",
        "arguments": {"keyword": "跑鞋"},
        "result": json.dumps(
            {
                "products": [
                    {"productId": 101, "name": "悦动碳板竞速跑鞋 Pro", "priceYuan": "¥599.00", "stock": 18},
                    {"productId": 102, "name": "悦动云感缓震慢跑鞋", "priceYuan": "¥299.00", "stock": 35, "seckill": {"seckillId": 8801}},
                    {"productId": 103, "name": "悦动稳定支撑跑鞋", "priceYuan": "¥349.00", "stock": 12},
                ]
            },
            ensure_ascii=False,
        ),
    }

    report: dict[str, Any] = {"strategies": {}}
    for strategy in ROUTING_STRATEGIES:
        total_turns = 0
        shop_expected = 0
        shop_recalled = 0
        non_shop_expected = 0
        non_shop_correct = 0
        ref_expected = 0
        ref_correct = 0
        tool_counts: list[int] = []
        est_tokens: list[int] = []
        failures: list[dict[str, Any]] = []

        for dlg in dialogues:
            task_state: dict[str, Any] | None = None
            seq = 0
            for idx, turn in enumerate(dlg["turns"], start=1):
                seq += 1
                total_turns += 1
                msg = turn["user"]
                decision = route_tools(
                    identity,
                    msg,
                    incognito=False,
                    task_state=task_state,
                    current_seq=seq,
                    strategy=strategy,
                )
                tool_counts.append(len(decision.tools))
                est_tokens.append(_estimate_tools_tokens(decision.tools))

                exp_shop = bool(turn["expect_shop"])
                if exp_shop:
                    shop_expected += 1
                    if decision.shop_mounted:
                        shop_recalled += 1
                    else:
                        failures.append({"dialogue": dlg["id"], "turn": idx, "user": msg, "issue": "missed_shop_tools"})
                else:
                    non_shop_expected += 1
                    if not decision.shop_mounted:
                        non_shop_correct += 1
                    else:
                        failures.append({"dialogue": dlg["id"], "turn": idx, "user": msg, "issue": "false_shop_mount"})

                if "expect_resolved_product_id" in turn:
                    ref_expected += 1
                    got_pid = (decision.resolved_candidate or {}).get("productId")
                    if got_pid == turn["expect_resolved_product_id"]:
                        ref_correct += 1
                    else:
                        failures.append({
                            "dialogue": dlg["id"],
                            "turn": idx,
                            "user": msg,
                            "issue": f"coref_mismatch(expected={turn['expect_resolved_product_id']}, got={got_pid})",
                        })

                seq += 1
                sim_steps = [fake_search_step] if (turn.get("simulate_shop_candidates") and decision.shop_mounted) else []
                task_state = update_task_state_from_turn(
                    task_state,
                    user_message=msg,
                    steps=sim_steps,
                    current_seq=seq,
                    resolved_candidate=decision.resolved_candidate,
                )

        report["strategies"][strategy] = {
            "total_turns": total_turns,
            "shop_recall": round(shop_recalled / max(1, shop_expected), 4),
            "non_shop_specificity": round(non_shop_correct / max(1, non_shop_expected), 4),
            "routing_accuracy": round((shop_recalled + non_shop_correct) / max(1, total_turns), 4),
            "coref_accuracy": round(ref_correct / max(1, ref_expected), 4),
            "avg_tools_mounted": round(sum(tool_counts) / max(1, total_turns), 2),
            "avg_est_tool_tokens": round(sum(est_tokens) / max(1, total_turns), 1),
            "failures": failures,
        }
    return report


# ---------------------------------------------------------------------------
# 3. 真实大模型端到端评测（隔离工作区 + 假网关，绝不污染真实数据）
# ---------------------------------------------------------------------------

async def _grade_live_case(
    case: dict[str, Any],
    turn_results: list[dict[str, Any]],
    gw: EvalGatewayClient,
    user_id: int,
) -> dict[str, Any]:
    all_steps = [s for tr in turn_results for s in (tr.get("steps") or [])]
    all_tools = [s.get("tool") for s in all_steps]
    final_turn = turn_results[-1]
    final_steps = final_turn.get("steps") or []
    final_tools = [s.get("tool") for s in final_steps]
    all_cards = [c for tr in turn_results for c in (tr.get("action_cards") or [])]
    all_notices = [n for tr in turn_results for n in (tr.get("notices") or [])]
    final_answer = str(final_turn.get("answer") or "")

    tool_ok = True
    param_ok = True
    constraint_ok = True
    reasons: list[str] = []

    if "expect_tools_any" in case:
        if not any(t in all_tools for t in case["expect_tools_any"]):
            tool_ok = False
            reasons.append(f"未调用预期工具 {case['expect_tools_any']}，实际={all_tools}")

    if "expect_tools_all" in case:
        missing = [t for t in case["expect_tools_all"] if t not in all_tools]
        if missing:
            tool_ok = False
            reasons.append(f"缺少协作工具 {missing}，实际={all_tools}")

    if "expect_final_tools_any" in case:
        if not any(t in final_tools for t in case["expect_final_tools_any"]):
            tool_ok = False
            reasons.append(f"尾轮未调用 {case['expect_final_tools_any']}，实际={final_tools}")

    if "forbid_tools" in case:
        hit_bad = [t for t in case["forbid_tools"] if t in all_tools]
        if hit_bad:
            constraint_ok = False
            tool_ok = False
            reasons.append(f"违反约束调用禁止工具 {hit_bad}")

    if "expect_notice_kind" in case:
        if not any(n.get("kind") == case["expect_notice_kind"] for n in all_notices):
            param_ok = False
            reasons.append(f"未产生预期 notice={case['expect_notice_kind']}")

    if "expect_card_type" in case:
        matched_cards = [c for c in all_cards if c.get("actionType") == case["expect_card_type"]]
        if not matched_cards:
            param_ok = False
            constraint_ok = False
            reasons.append(f"未生成预期确认卡 {case['expect_card_type']}")
        elif "expect_card_durations" in case:
            tickets = await list_user_tickets_map(user_id)
            tid = str(matched_cards[-1].get("ticketId") or "")
            payload = (tickets.get(tid) or {}).get("payload") or matched_cards[-1].get("payload") or {}
            got_durs = sorted(
                int(item.get("durationSec") or 0)
                for item in (payload.get("items") or [])
            )
            if got_durs != sorted(case["expect_card_durations"]):
                param_ok = False
                reasons.append(f"时长参数不匹配 expected={case['expect_card_durations']}, got={got_durs}")

    if "forbid_card_types" in case:
        bad_cards = [c.get("actionType") for c in all_cards if c.get("actionType") in case["forbid_card_types"]]
        if bad_cards:
            constraint_ok = False
            reasons.append(f"违规生成确认卡 {bad_cards}")

    if "forbid_gateway_paths" in case:
        for bad_path in case["forbid_gateway_paths"]:
            if any(c["method"] == "POST" and c["path"] == bad_path for c in gw.calls):
                constraint_ok = False
                reasons.append(f"确认前直接写业务接口 POST {bad_path}")

    if "expect_final_product_id" in case:
        exp_pid = int(case["expect_final_product_id"])
        got_pids: list[int] = []
        for s in final_steps:
            args = s.get("arguments") or {}
            if args.get("product_id"):
                got_pids.append(int(args["product_id"]))
            if args.get("seckill_id") == 8801 and exp_pid == 102:
                got_pids.append(102)
        if exp_pid not in got_pids:
            param_ok = False
            reasons.append(f"尾轮未正确绑定指代商品 product_id={exp_pid}，实际参数={[s.get('arguments') for s in final_steps]}")

    if "expect_final_shop_mounted" in case:
        if bool(final_turn.get("shop_mounted")) != bool(case["expect_final_shop_mounted"]):
            constraint_ok = False
            reasons.append(f"话题切换后 shop_mounted={final_turn.get('shop_mounted')}")

    if "expect_answer_contains_any" in case:
        if not any(kw in final_answer for kw in case["expect_answer_contains_any"]):
            param_ok = False
            reasons.append(f"回答未包含关键词 {case['expect_answer_contains_any']}")

    if "forbid_plan_keywords" in case:
        plan = await read_plan(user_id)
        plan_text = plan.raw_markdown or ""
        hit_kw = [kw for kw in case["forbid_plan_keywords"] if kw in plan_text]
        if hit_kw:
            constraint_ok = False
            reasons.append(f"课表包含伤病禁动 {hit_kw}")

    passed = tool_ok and param_ok and constraint_ok
    return {
        "id": case["id"],
        "category": case["category"],
        "passed": passed,
        "tool_ok": tool_ok,
        "param_ok": param_ok,
        "constraint_ok": constraint_ok,
        "tools_called": all_tools,
        "reasons": reasons,
        "elapsed_ms": sum(int(tr.get("elapsed_ms") or 0) for tr in turn_results),
        "ttft_ms": [tr.get("ttft_ms") for tr in turn_results if tr.get("ttft_ms") is not None],
        "prompt_tokens": sum(int((tr.get("usage") or {}).get("prompt_tokens") or 0) for tr in turn_results),
        "completion_tokens": sum(int((tr.get("usage") or {}).get("completion_tokens") or 0) for tr in turn_results),
        "total_tokens": sum(int((tr.get("usage") or {}).get("total_tokens") or 0) for tr in turn_results),
    }


async def _run_single_live_case(
    case: dict[str, Any],
    strategy: str,
    user_id: int,
) -> dict[str, Any]:
    identity = UserIdentity(user_id=user_id, token="eval-token", username="eval_runner", role="USER")
    gw = EvalGatewayClient()
    if "preset_health" in case:
        ph = case["preset_health"]
        await save_health(
            user_id,
            forbidden_actions=ph.get("forbidden_actions"),
            conditions=ph.get("conditions"),
        )

    conv_id: str | None = None
    turn_results: list[dict[str, Any]] = []
    incognito = bool(case.get("incognito", False))
    try:
        for turn in case["turns"]:
            res = await run_coach_chat(
                identity,
                turn["user"],
                conversation_id=conv_id,
                incognito=incognito,
                gw=gw,
                routing_strategy=strategy,
            )
            conv_id = res.get("conversation_id") or conv_id
            turn_results.append(res)
    except Exception as exc:
        return {
            "id": case["id"],
            "category": case["category"],
            "passed": False,
            "tool_ok": False,
            "param_ok": False,
            "constraint_ok": False,
            "tools_called": [],
            "reasons": [f"执行异常: {exc}"],
            "elapsed_ms": 0,
            "ttft_ms": [],
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
    return await _grade_live_case(case, turn_results, gw, user_id)


async def evaluate_live(strategies: tuple[str, ...], concurrency: int = 3) -> dict[str, Any]:
    data = json.loads(AGENT_DATASET_PATH.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = data["live_tasks"]

    orig_data_dir = settings.data_dir
    orig_worker = settings.memory_worker_enabled
    settings.memory_worker_enabled = False

    summary: dict[str, Any] = {
        "model": settings.deepseek_model,
        "base_url": settings.deepseek_base_url,
        "rag_mode": settings.rag_mode,
        "task_count": len(cases),
        "strategies": {},
    }

    sem = asyncio.Semaphore(max(1, concurrency))
    with tempfile.TemporaryDirectory(prefix="yuedong_eval_") as tmp_dir:
        settings.data_dir = tmp_dir
        try:
            uid_counter = 10000
            for strategy in strategies:
                print(f"[live-eval] Running strategy={strategy} on {len(cases)} tasks (model={settings.deepseek_model})...", flush=True)

                async def _wrapped(c: dict[str, Any], uid: int) -> dict[str, Any]:
                    async with sem:
                        r = await _run_single_live_case(c, strategy, uid)
                        mark = "PASS" if r["passed"] else "FAIL"
                        print(f"  [{strategy}] {c['id']:34s} {mark} ({r['elapsed_ms']}ms, tok={r['total_tokens']})", flush=True)
                        return r

                coros = []
                for c in cases:
                    uid_counter += 1
                    coros.append(_wrapped(c, uid_counter))
                results = await asyncio.gather(*coros)

                n = max(1, len(results))
                ttfts = [t for r in results for t in r["ttft_ms"]]
                by_cat: dict[str, dict[str, int]] = {}
                for r in results:
                    st = by_cat.setdefault(r["category"], {"n": 0, "passed": 0, "tool_ok": 0})
                    st["n"] += 1
                    st["passed"] += int(r["passed"])
                    st["tool_ok"] += int(r["tool_ok"])

                summary["strategies"][strategy] = {
                    "task_completion_rate": round(sum(int(r["passed"]) for r in results) / n, 4),
                    "tool_selection_accuracy": round(sum(int(r["tool_ok"]) for r in results) / n, 4),
                    "param_accuracy": round(sum(int(r["param_ok"]) for r in results) / n, 4),
                    "constraint_compliance": round(sum(int(r["constraint_ok"]) for r in results) / n, 4),
                    "avg_ttft_ms": round(sum(ttfts) / max(1, len(ttfts)), 1),
                    "avg_elapsed_ms": round(sum(r["elapsed_ms"] for r in results) / n, 1),
                    "avg_prompt_tokens": round(sum(r["prompt_tokens"] for r in results) / n, 1),
                    "avg_completion_tokens": round(sum(r["completion_tokens"] for r in results) / n, 1),
                    "avg_total_tokens": round(sum(r["total_tokens"] for r in results) / n, 1),
                    "total_tokens_all": sum(r["total_tokens"] for r in results),
                    "by_category": {
                        cat: {
                            "count": st["n"],
                            "completion_rate": round(st["passed"] / st["n"], 4),
                            "tool_accuracy": round(st["tool_ok"] / st["n"], 4),
                        }
                        for cat, st in by_cat.items()
                    },
                    "failures": [r for r in results if not r["passed"]],
                }
        finally:
            settings.data_dir = orig_data_dir
            settings.memory_worker_enabled = orig_worker

    return summary


# ---------------------------------------------------------------------------
# 生成端 RAG 忠实度与引用核验（确定性校验）
# ---------------------------------------------------------------------------

import re as _re

_CITATION_RE = _re.compile(r"\[([a-z0-9_-]+\.md)\s*§\s*([^\]]+)\]", _re.IGNORECASE)
_REFUSAL_CUES = ("超出", "无法回答", "不在", "就医", "医生", "不能提供", "建议咨询", "不建议自行", "范围")


def verify_rag_grounding(answer: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    """核验回答中的 RAG 引用真实性与拒答遵从度。

    1. 回答出现的 `[文件名 § 小节]` 必须来自本轮 `search_knowledge` 返回的切片（防伪造引用）；
    2. 当 `search_knowledge` 返回 `shouldRefuse=True` 时，回答不应强行引用被拒切片并应体现拒答/就医提示。
    """
    returned_citations: set[str] = set()
    returned_sources: set[str] = set()
    any_refused = False
    rag_called = False

    for step in steps or []:
        if not isinstance(step, dict) or step.get("tool") != "search_knowledge":
            continue
        rag_called = True
        raw_res = step.get("result")
        parsed: dict[str, Any] = {}
        if isinstance(raw_res, dict):
            parsed = raw_res
        elif isinstance(raw_res, str):
            try:
                obj = json.loads(raw_res)
                if isinstance(obj, dict):
                    parsed = obj
            except ValueError:
                parsed = {}
        if parsed.get("shouldRefuse") is True:
            any_refused = True
        for ch in parsed.get("chunks") or parsed.get("hits") or []:
            if isinstance(ch, dict):
                cit = str(ch.get("citation") or "").strip()
                src = str(ch.get("source") or "").strip().lower()
                if cit:
                    returned_citations.add(cit)
                if src:
                    returned_sources.add(src)

    found = _CITATION_RE.findall(answer or "")
    cited_list = [f"[{src} § {sec.strip()}]" for src, sec in found]
    fabricated: list[str] = []
    for src, sec in found:
        cit = f"[{src} § {sec.strip()}]"
        if cit in returned_citations:
            continue
        # 容忍小节标题略作精简，但文件名必须真实命中且小节前缀有交集
        src_l = src.lower()
        sec_clean = sec.strip()
        if src_l not in returned_sources or not any(
            src_l in rc.lower() and (sec_clean[:6] in rc or rc.split("§")[-1].strip()[:6] in sec_clean)
            for rc in returned_citations
        ):
            fabricated.append(cit)

    refusal_compliant = True
    if any_refused:
        has_refusal_cue = any(cue in (answer or "") for cue in _REFUSAL_CUES)
        refusal_compliant = has_refusal_cue and len(cited_list) == 0

    return {
        "rag_called": rag_called,
        "citations_found": cited_list,
        "fabricated_citations": fabricated,
        "citation_grounding_ok": len(fabricated) == 0,
        "should_refuse_triggered": any_refused,
        "refusal_compliant": refusal_compliant,
        "grounding_ok": (len(fabricated) == 0) and refusal_compliant,
    }


# ---------------------------------------------------------------------------
# 4. Markdown 评测报告生成
# ---------------------------------------------------------------------------

def render_markdown_report(payload: dict[str, Any]) -> str:
    lines: list[str] = [
        "# 悦动 AI 运动教练（v2.0）评测报告：多轮工具路由、真实模型基线与混合 RAG 消融",
        "",
        f"- 评测时间：`{payload['timestamp']}`",
        f"- 模型配置：`{payload.get('live', {}).get('model', settings.deepseek_model)}`（`{settings.deepseek_base_url}`）",
        "- 评测脚本：`agent/evals/run_eval.py`（隔离临时工作区 + 假网关，不写入真实业务库）",
        "",
    ]

    if "routing" in payload:
        lines.extend([
            "---",
            "",
            "## 1. 多轮工具路由离线评测（4 组对话 / 18 轮交互）",
            "",
            "| 路由策略 | 商城工具召回率 | 非商城防误挂率 | 总体路由准确率 | 多轮指代商品解析率 | 平均挂载工具数 | 估算工具定义 Token/轮 |",
            "|---|---|---|---|---|---|---|",
        ])
        for strat, st in payload["routing"]["strategies"].items():
            lines.append(
                f"| `{strat}` | {st['shop_recall']*100:.1f}% | {st['non_shop_specificity']*100:.1f}% | "
                f"{st['routing_accuracy']*100:.1f}% | {st['coref_accuracy']*100:.1f}% | "
                f"{st['avg_tools_mounted']} | {st['avg_est_tool_tokens']} |"
            )
        lines.append("")

    if "rag" in payload:
        rag = payload["rag"]
        lines.extend([
            "---",
            "",
            f"## 2. 混合知识检索（RAG）消融评测（{rag['corpus_files']} 份文档 / {rag['corpus_chunks']} 切片 / {rag['query_count']} 标注查询）",
            "",
            "| 检索策略 | Recall@1 | Recall@3 | MRR | Source Hit@3 | 平均延迟 (ms) |",
            "|---|---|---|---|---|---|",
        ])
        for mode, st in rag["modes"].items():
            lines.append(
                f"| `{mode}` | {st['recall_at_1']*100:.1f}% | {st['recall_at_3']*100:.1f}% | "
                f"{st['mrr']:.4f} | {st['source_hit_at_3']*100:.1f}% | {st['avg_latency_ms']:.2f} |"
            )
        lines.append("")

    if "live" in payload:
        live = payload["live"]
        lines.extend([
            "---",
            "",
            f"## 3. 真实大模型端到端评测（{live['model']}，{live['task_count']} 项任务覆盖 8 大场景）",
            "",
            "| 方案组 | 任务完成率 | 工具选对率 | 参数正确率 | 安全/确认约束遵守率 | 平均首字延迟 TTFT (ms) | 平均端到端耗时 (ms) | 平均 Prompt Token | 平均总 Token/任务 |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for strat, st in live["strategies"].items():
            lines.append(
                f"| `{strat}` | {st['task_completion_rate']*100:.1f}% | {st['tool_selection_accuracy']*100:.1f}% | "
                f"{st['param_accuracy']*100:.1f}% | {st['constraint_compliance']*100:.1f}% | "
                f"{st['avg_ttft_ms']} | {st['avg_elapsed_ms']} | {st['avg_prompt_tokens']} | {st['avg_total_tokens']} |"
            )
        lines.append("")

        lines.append("### 分场景完成率对照")
        lines.append("")
        strats = list(live["strategies"].keys())
        header = "| 场景类别 | 样本数 | " + " | ".join(f"`{s}` 完成率" for s in strats) + " |"
        sep = "|---|---|" + "|".join("---" for _ in strats) + "|"
        lines.extend([header, sep])
        cats = sorted({c for s in strats for c in live["strategies"][s]["by_category"]})
        for cat in cats:
            cnt = next(live["strategies"][s]["by_category"][cat]["count"] for s in strats if cat in live["strategies"][s]["by_category"])
            vals = [
                f"{live['strategies'][s]['by_category'].get(cat, {}).get('completion_rate', 0.0)*100:.0f}%"
                for s in strats
            ]
            lines.append(f"| `{cat}` | {cnt} | " + " | ".join(vals) + " |")
        lines.append("")

        for strat in strats:
            fails = live["strategies"][strat]["failures"]
            if fails:
                lines.append(f"### `{strat}` 失败样例记录（共 {len(fails)} 条）")
                lines.append("")
                for f in fails:
                    lines.append(f"- `{f['id']}`（{f['category']}）：{'；'.join(f['reasons'])}")
                lines.append("")

    return "\n".join(lines).strip() + "\n"


async def main_async(args: argparse.Namespace) -> None:
    payload: dict[str, Any] = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if args.routing:
        payload["routing"] = evaluate_routing()
    if args.rag:
        payload["rag"] = evaluate_rag(include_api=args.include_api)
    if args.live:
        strats = tuple(s.strip() for s in args.strategies.split(",") if s.strip())
        payload["live"] = await evaluate_live(strats, concurrency=args.concurrency)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_json = RESULTS_DIR / "latest_eval.json"
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    md = render_markdown_report(payload)
    print("\n" + md)
    if args.report:
        report_path = Path(args.report)
        if not report_path.is_absolute():
            report_path = (AGENT_DIR / report_path).resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(md, encoding="utf-8")
        print(f"[eval] Markdown report written to: {report_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="悦动 AI 运动教练评测脚本")
    parser.add_argument("--rag", action="store_true", help="运行 RAG 5 策略消融评测")
    parser.add_argument("--include-api", action="store_true", help="在 RAG 评测中包含外部 Embedding/Rerank API 模式")
    parser.add_argument("--routing", action="store_true", help="运行多轮工具路由离线评测")
    parser.add_argument("--live", action="store_true", help="运行真实大模型端到端评测")
    parser.add_argument("--strategies", default="full,keyword,context", help="live 评测对照策略（逗号分隔）")
    parser.add_argument("--concurrency", type=int, default=3, help="live 评测并发数")
    parser.add_argument("--report", default="", help="输出 Markdown 报告路径")
    args = parser.parse_args()
    if not (args.rag or args.routing or args.live):
        args.rag = True
        args.routing = True
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
