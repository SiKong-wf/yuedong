"""yuedong-ops-mcp 领域与治理工具（其余 11 个工具，补齐全部 14 工具清单）。

重要约束（与 DeepSeek Harness dsh-mcp-client 对齐）：
- 禁止 import app.main（不拉起 FastAPI 与后台 memory worker）；
- 顶层禁止 import jieba / fastembed / pymysql / openai / retriever，重依赖全部在函数内懒加载，
  确保 MCP stdio 探测进程毫秒级启动不超时；
- 所有工具统一走 audited_call + guard + masking，返回 {ok, data, evidence, masked, truncated, hint}。
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import BASE_DIR, settings

from . import guard as _guard
from .audit import audited_call
from .guard import (
    GuardViolation,
    clamp_rows,
    safe_ops_path,
    validate_ops_slug,
    validate_user_id,
)
from .masking import mask_data, mask_str
from .metrics import QueryExecutor, run_business_metric
from .store import err, live_tickets, load_traces, ok

# 常驻 MCP 进程里改写 settings.data_dir（shadow_replay / run_eval live）必须串行互斥
_REPLAY_LOCK = threading.Lock()

_VALID_RAG_MODES = (
    "legacy_bigram",
    "bm25",
    "vector",
    "hybrid_rrf",
    "hybrid_rerank",
    "hybrid_bge_rerank",
    "hybrid_api_rerank",
)


def _run_coro(coro: Any) -> Any:
    """兼容同步调用与已有运行事件循环（例如 pytest-asyncio 或 FastMCP 异步上下文）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result_box: dict[str, Any] = {}
    error_box: dict[str, BaseException] = {}

    def _runner() -> None:
        try:
            result_box["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001
            error_box["exc"] = exc

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join()
    if "exc" in error_box:
        raise error_box["exc"]
    return result_box.get("value")


# ---------------------------------------------------------------------------
# 4. rag_debug (L0)
# ---------------------------------------------------------------------------
def rag_debug(
    *,
    query: str | None = None,
    mode: str | None = None,
    limit: int = 3,
    compare_trace_id: str | None = None,
    use_concepts: bool | None = None,
) -> dict[str, Any]:
    """给定问题（或历史 trace_id）运行当前检索引擎 debug_search，返回各阶段分与前后对照。"""

    def _impl() -> dict[str, Any]:
        resolved_query = (query or "").strip()
        old_rag: dict[str, Any] | None = None
        evidence: list[dict[str, Any]] = []

        if compare_trace_id:
            rows = load_traces(trace_id=compare_trace_id)
            if not rows:
                return err("NOT_FOUND", f"未找到用于对比的 trace：{compare_trace_id}")
            trace_row = rows[-1]
            evidence.append({"type": "trace", "id": compare_trace_id})
            rag_list = trace_row.get("rag") or []
            if rag_list and isinstance(rag_list[0], dict):
                old_rag = rag_list[0]
                if not resolved_query:
                    resolved_query = str(old_rag.get("query") or "").strip()

        if not resolved_query:
            return err("INVALID_ARGUMENT", "query 与 compare_trace_id 至少需提供一个有效提问")

        target_mode = (mode or settings.rag_mode).strip()
        if target_mode not in _VALID_RAG_MODES:
            return err("INVALID_ARGUMENT", f"未知检索模式：{target_mode}，可选：{list(_VALID_RAG_MODES)}")

        concepts_flag = settings.rag_use_concepts if use_concepts is None else bool(use_concepts)
        top_k = max(1, min(int(limit or 3), 8))

        # 懒加载 retriever（避免 MCP 启动阶段加载 jieba/fastembed）
        from app.rag.retriever import get_retriever

        started = time.perf_counter()
        retriever = get_retriever(settings.knowledge_path, use_concepts=concepts_flag)
        debug_res = retriever.debug_search(
            resolved_query,
            mode=target_mode,
            limit=top_k,
            threshold=settings.rag_refuse_threshold,
        )
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        for hit in (debug_res.get("hits") or [])[:5]:
            if isinstance(hit, dict) and hit.get("chunkId"):
                evidence.append({"type": "rag_hit", "id": hit["chunkId"], "score": hit.get("score")})

        comparison: dict[str, Any] | None = None
        if old_rag is not None:
            old_refs = [h.get("ref") for h in (old_rag.get("hits") or []) if isinstance(h, dict) and h.get("ref")]
            new_refs = [h.get("chunkId") for h in (debug_res.get("hits") or []) if isinstance(h, dict) and h.get("chunkId")]
            comparison = {
                "compare_trace_id": compare_trace_id,
                "old_mode": old_rag.get("mode"),
                "new_mode": debug_res.get("mode"),
                "old_should_refuse": old_rag.get("should_refuse"),
                "new_should_refuse": debug_res.get("shouldRefuse"),
                "old_confidence": old_rag.get("confidence"),
                "new_confidence": debug_res.get("confidence"),
                "old_top_refs": old_refs,
                "new_top_refs": new_refs,
                "top1_changed": (old_refs[0] if old_refs else None) != (new_refs[0] if new_refs else None),
            }

        data = {
            "query": mask_str(resolved_query, max_chars=200),
            "mode": debug_res.get("mode"),
            "use_concepts": concepts_flag,
            "latency_ms": latency_ms,
            "backend": debug_res.get("backend"),
            "index_version": debug_res.get("indexVersion"),
            "degraded_mode": debug_res.get("degradedMode"),
            "rerank_reason": debug_res.get("rerankReason"),
            "stage_ms": debug_res.get("stageMs"),
            "cache_hit": debug_res.get("cacheHit"),
            "should_refuse": debug_res.get("shouldRefuse"),
            "refuse_reason": debug_res.get("refuseReason"),
            "confidence": debug_res.get("confidence"),
            "confidence_basis": debug_res.get("confidenceBasis"),
            "threshold": debug_res.get("threshold"),
            "threshold_mode": debug_res.get("thresholdMode"),
            "hits": [
                {
                    "rank": h.get("rank"),
                    "chunkId": h.get("chunkId"),
                    "score": h.get("score"),
                    "kwScore": h.get("kwScore"),
                    "vecSim": h.get("vecSim"),
                    "rerankScore": h.get("rerankScore"),
                    "citation": h.get("citation"),
                }
                for h in (debug_res.get("hits") or [])
            ],
            "stages": debug_res.get("stages") or {},
            "comparison": comparison,
        }
        return ok(
            data,
            evidence=evidence,
            hint="引用切片请使用 rag_hit:<chunkId>（与 retriever chunkId 一致）",
        )

    return audited_call(
        "rag_debug",
        "L0",
        {"query": query, "mode": mode, "limit": limit, "compare_trace_id": compare_trace_id, "use_concepts": use_concepts},
        _impl,
    )


# ---------------------------------------------------------------------------
# 5. workspace_inspect (L0)
# ---------------------------------------------------------------------------
def workspace_inspect(user_id: int) -> dict[str, Any]:
    """只读体检用户工作区（MySQL 8）：HEALTH 红线、PLAN 概览、MEMORY 行数、notes 引用计数、健康提案与未决票据（不返回会话全文）。"""

    def _impl() -> dict[str, Any]:
        try:
            uid = validate_user_id(user_id)
        except GuardViolation as exc:
            return err(exc.error_code, str(exc))

        from app.db.engine import close_db
        from app.workspace.health_store import list_proposals, read_health
        from app.workspace.memory_store import list_notes, read_index
        from app.workspace.plan_store import read_plan

        async def _load_all():
            try:
                h = await read_health(uid)
                p = await read_plan(uid)
                idx = await read_index(uid)
                ns = await list_notes(uid, include_retired=True)
                props = await list_proposals(uid, only_pending=True)
                return h, p, idx, ns, props
            finally:
                await close_db()

        health, plan, memory_index, notes, proposals = _run_coro(_load_all())
        tickets_raw = live_tickets(uid)
        has_any_data = bool(
            health.updated_at
            or plan.updated_at
            or notes
            or proposals
            or tickets_raw
        )
        if not has_any_data:
            return err("NOT_FOUND", f"用户工作区不存在：user_id={uid}")

        memory_lines = [ln for ln in memory_index.splitlines() if ln.strip()]
        pending_tickets = [
            {
                "ticket_id": tid,
                "action_type": t.get("actionType"),
                "status": t.get("status"),
                "created_at": t.get("createdAt"),
            }
            for tid, t in tickets_raw.items()
            if isinstance(t, dict) and t.get("status") in ("pending", "executing", "failed")
        ]

        active_notes = [n for n in notes if n.status == "active"]
        retired_notes = [n for n in notes if n.status == "retired"]

        payload = {
            "user_id": uid,
            "health": {
                "basic_info": health.basic_info,
                "equipment": health.equipment,
                "forbidden_actions": health.all_forbidden_actions(),
                "safe_alternatives": health.all_safe_alternatives(),
                "conditions": [
                    {
                        "part": c.part,
                        "description": c.description,
                        "forbidden_actions": c.forbidden_actions,
                        "safe_alternatives": c.safe_alternatives,
                        "confirmed_at": c.confirmed_at,
                    }
                    for c in health.conditions
                ],
                "updated_at": health.updated_at,
            },
            "plan": {
                "title": plan.title,
                "goal": plan.goal,
                "week_of": plan.week_of,
                "items_count": len(plan.items),
                "items": [
                    {"day": it.day, "sport": it.sport, "target_min": it.target_min, "note": it.note}
                    for it in plan.items[:14]
                ],
                "updated_at": plan.updated_at,
            },
            "memory": {
                "index_lines": len(memory_lines),
                "active_notes_count": len(active_notes),
                "retired_notes_count": len(retired_notes),
                "notes": [
                    {
                        "slug": n.slug,
                        "type": n.note_type,
                        "title": n.title,
                        "status": n.status,
                        "used_count": n.used_count,
                        "last_used_at": n.last_used_at,
                        "score": round(float(n.score), 3),
                        "pinned": n.pinned,
                    }
                    for n in notes[:50]
                ],
            },
            "pending_health_proposals": proposals[:20],
            "open_or_failed_tickets": pending_tickets[:20],
        }
        sanitized, masked = mask_data(payload)
        masked_all = sorted(set(masked) | {"username", "nickname"})
        evidence = [
            {"type": "workspace", "id": f"user:{uid}/HEALTH.md"},
            {"type": "workspace", "id": f"user:{uid}/PLAN.md"},
            {"type": "workspace", "id": f"user:{uid}/MEMORY.md"},
        ]
        return ok(
            sanitized,
            evidence=evidence,
            masked=masked_all,
            hint="只读沙箱摘要（不包含 conversations 全文与用户昵称/登录名）",
        )

    return audited_call("workspace_inspect", "L0", {"user_id": user_id}, _impl)


# ---------------------------------------------------------------------------
# 6. business_metric (L0)
# ---------------------------------------------------------------------------
def business_metric(
    metric: str,
    days: int = 7,
    *,
    executor: QueryExecutor | None = None,
) -> dict[str, Any]:
    """执行命名只读 MySQL 聚合指标模板（不接受任意 SQL）。"""
    return audited_call(
        "business_metric",
        "L0",
        {"metric": metric, "days": days},
        lambda: run_business_metric(metric, days=days, executor=executor),
    )


# ---------------------------------------------------------------------------
# 7. service_health (L0)
# ---------------------------------------------------------------------------
_DEFAULT_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("yuedong-coach", "http://127.0.0.1:8090/agent/health"),
    ("yuedong-gateway", "http://127.0.0.1:8080/actuator/health"),
    ("yuedong-user", "http://127.0.0.1:8081/actuator/health"),
    ("yuedong-sport", "http://127.0.0.1:8082/actuator/health"),
    ("yuedong-points", "http://127.0.0.1:8083/actuator/health"),
    ("yuedong-product", "http://127.0.0.1:8084/actuator/health"),
)


def service_health(
    *,
    timeout_sec: float = 2.0,
    endpoints: dict[str, str] | None = None,
) -> dict[str, Any]:
    """探测教练与各 Java 微服务本地健康检查接口（仅允许 127.0.0.1 / localhost）。"""

    def _impl() -> dict[str, Any]:
        targets = list(endpoints.items()) if endpoints else list(_DEFAULT_ENDPOINTS)
        timeout = max(0.3, min(float(timeout_sec or 2.0), 10.0))
        results: list[dict[str, Any]] = []
        up_count = 0

        for name, url in targets:
            if not (url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:")):
                results.append({"service": name, "url": url, "status": "forbidden", "error": "仅允许探测本机回环地址"})
                continue
            started = time.perf_counter()
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 已限定 localhost
                    code = int(resp.status)
                    body_preview = resp.read(256).decode("utf-8", errors="ignore")
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                healthy = 200 <= code < 300
                if healthy:
                    up_count += 1
                results.append({
                    "service": name,
                    "url": url,
                    "status": "up" if healthy else "degraded",
                    "http_status": code,
                    "latency_ms": elapsed_ms,
                    "preview": mask_str(body_preview, max_chars=120),
                })
            except Exception as exc:  # noqa: BLE001
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
                results.append({
                    "service": name,
                    "url": url,
                    "status": "down",
                    "latency_ms": elapsed_ms,
                    "error": mask_str(f"{type(exc).__name__}: {exc}", max_chars=120),
                })

        return ok(
            {
                "up_services": up_count,
                "total_services": len(results),
                "services": results,
            },
            evidence=[{"type": "metric", "id": "service_health_up", "window": "current", "value": f"{up_count}/{len(results)}"}],
            hint="本地未启动 Java 微服务时仅 yuedong-coach 为 up 属正常现象",
        )

    return audited_call("service_health", "L0", {"timeout_sec": timeout_sec}, _impl)


# ---------------------------------------------------------------------------
# 8. eval_compare (L0)
# ---------------------------------------------------------------------------
def _extract_rag_modes(doc: dict[str, Any]) -> dict[str, Any]:
    if isinstance(doc.get("modes"), dict):
        return doc["modes"]
    rag = doc.get("rag")
    if isinstance(rag, dict) and isinstance(rag.get("modes"), dict):
        return rag["modes"]
    return {}


def eval_compare(
    *,
    base_file: str | None = None,
    target_file: str | None = None,
) -> dict[str, Any]:
    """动态遍历 evals/results/*.json 的 modes 键，对比两次评测的召回、延迟与拒答指标并标出退化项。"""

    def _impl() -> dict[str, Any]:
        results_dir = _guard.allowed_roots()["eval_results"]
        if not results_dir.exists():
            return err("NOT_FOUND", "evals/results 目录不存在")

        try:
            if base_file and target_file:
                p_base = safe_ops_path("eval_results", base_file, must_exist=True)
                p_target = safe_ops_path("eval_results", target_file, must_exist=True)
            else:
                files = sorted(results_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
                if len(files) < 2:
                    return err("NOT_FOUND", f"evals/results 下不足 2 份评测结果（当前 {len(files)} 份）")
                p_base = safe_ops_path("eval_results", base_file, must_exist=True) if base_file else files[-2]
                p_target = safe_ops_path("eval_results", target_file, must_exist=True) if target_file else files[-1]
        except GuardViolation as exc:
            return err(exc.error_code, str(exc))

        try:
            base_doc = json.loads(p_base.read_text(encoding="utf-8"))
            target_doc = json.loads(p_target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return err("INVALID_FILE", f"读取评测 JSON 失败：{exc}")

        base_modes = _extract_rag_modes(base_doc)
        target_modes = _extract_rag_modes(target_doc)
        all_modes = sorted(set(base_modes) | set(target_modes))

        mode_diffs: dict[str, Any] = {}
        regressions: list[str] = []

        for m in all_modes:
            b = base_modes.get(m) if isinstance(base_modes.get(m), dict) else None
            t = target_modes.get(m) if isinstance(target_modes.get(m), dict) else None
            if b is None or t is None:
                mode_diffs[m] = {
                    "status": "added" if b is None else "removed",
                    "target_recall_at_1": t.get("recall_at_1") if t else None,
                    "target_mrr": t.get("mrr") if t else None,
                    "base_recall_at_1": b.get("recall_at_1") if b else None,
                }
                continue

            d_r1 = round(float(t.get("recall_at_1") or 0) - float(b.get("recall_at_1") or 0), 4)
            d_r3 = round(float(t.get("recall_at_3") or 0) - float(b.get("recall_at_3") or 0), 4)
            d_mrr = round(float(t.get("mrr") or 0) - float(b.get("mrr") or 0), 4)
            b_ref = b.get("refusal") if isinstance(b.get("refusal"), dict) else {}
            t_ref = t.get("refusal") if isinstance(t.get("refusal"), dict) else {}

            if d_r1 < -0.01 or d_mrr < -0.01:
                regressions.append(f"{m}: R@1 {d_r1:+.4f}, MRR {d_mrr:+.4f}")

            mode_diffs[m] = {
                "status": "compared",
                "base": {"recall_at_1": b.get("recall_at_1"), "recall_at_3": b.get("recall_at_3"), "mrr": b.get("mrr")},
                "target": {"recall_at_1": t.get("recall_at_1"), "recall_at_3": t.get("recall_at_3"), "mrr": t.get("mrr")},
                "delta": {"recall_at_1": d_r1, "recall_at_3": d_r3, "mrr": d_mrr},
                "refusal_target": {
                    "out_refusal_rate": t_ref.get("out_refusal_rate"),
                    "border_false_refusal_rate": t_ref.get("border_false_refusal_rate"),
                    "in_false_refusal_rate": t_ref.get("in_false_refusal_rate"),
                }
                if t_ref
                else None,
                "refusal_delta_out": (
                    round(float(t_ref["out_refusal_rate"]) - float(b_ref["out_refusal_rate"]), 4)
                    if "out_refusal_rate" in t_ref and "out_refusal_rate" in b_ref
                    else None
                ),
            }

        return ok(
            {
                "base_file": p_base.name,
                "target_file": p_target.name,
                "base_query_count": base_doc.get("query_count") or (base_doc.get("rag") or {}).get("query_count"),
                "target_query_count": target_doc.get("query_count") or (target_doc.get("rag") or {}).get("query_count"),
                "modes": mode_diffs,
                "regressions": regressions,
            },
            evidence=[
                {"type": "metric", "id": "eval_compare_modes", "window": f"{p_base.name}..{p_target.name}", "value": len(all_modes)},
                {"type": "metric", "id": "eval_regressions", "window": f"{p_base.name}..{p_target.name}", "value": len(regressions)},
            ],
            hint="注意若两次评测 query_count 不同（例如 36 题 vs 68 题），指标不可直接等口径相减",
        )

    return audited_call("eval_compare", "L0", {"base_file": base_file, "target_file": target_file}, _impl)


# ---------------------------------------------------------------------------
# 9. run_eval (L1 offline / L2 live)
# ---------------------------------------------------------------------------
def run_eval(
    *,
    rag: bool = True,
    routing: bool = True,
    live: bool = False,
    include_dense: bool = False,
    out_name: str | None = None,
) -> dict[str, Any]:
    """触发离线评测（RAG / 路由，L1 零成本）或 live 端到端评测（L2，由插件审批门禁把关）。"""
    level = "L2" if live else "L1"

    def _impl() -> dict[str, Any]:
        if not (rag or routing or live):
            return err("INVALID_ARGUMENT", "rag / routing / live 至少需开启一项")

        run_id = f"eval_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        filename = out_name.strip() if out_name else f"{run_id}.json"
        if not filename.endswith(".json"):
            filename += ".json"
        try:
            out_path = safe_ops_path("eval_results", filename)
        except GuardViolation as exc:
            return err(exc.error_code, str(exc))

        from evals.run_eval import RAG_MODES, evaluate_live, evaluate_rag, evaluate_routing

        result_payload: dict[str, Any] = {
            "run_id": run_id,
            "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "rag_mode": settings.rag_mode,
            "rag_use_concepts": settings.rag_use_concepts,
        }
        evidence: list[dict[str, Any]] = []

        if rag:
            modes = RAG_MODES if include_dense else tuple(m for m in RAG_MODES if m != "hybrid_bge_rerank")
            rag_res = evaluate_rag(modes=modes, use_concepts=settings.rag_use_concepts)
            result_payload["rag"] = rag_res
            result_payload["modes"] = rag_res.get("modes") or {}
            result_payload["query_count"] = rag_res.get("query_count")
            default_metrics = (rag_res.get("modes") or {}).get(settings.rag_mode) or {}
            evidence.append({
                "type": "metric",
                "id": f"rag_{settings.rag_mode}_r1",
                "window": run_id,
                "value": default_metrics.get("recall_at_1"),
            })

        if routing:
            routing_res = evaluate_routing()
            result_payload["routing"] = routing_res
            ctx_metrics = (routing_res.get("strategies") or {}).get("context") or {}
            evidence.append({
                "type": "metric",
                "id": "routing_context_accuracy",
                "window": run_id,
                "value": ctx_metrics.get("accuracy"),
            })

        if live:
            if not settings.deepseek_api_key:
                return err("CONFIG_MISSING", "未配置 DEEPSEEK_API_KEY，无法执行 live 端到端评测")
            with _REPLAY_LOCK:
                prev_data_dir = settings.data_dir
                with tempfile.TemporaryDirectory(prefix="yuedong_live_eval_") as tmp_dir:
                    settings.data_dir = tmp_dir
                    try:
                        live_res = _run_coro(evaluate_live(("context",), concurrency=2))
                    finally:
                        settings.data_dir = prev_data_dir
            result_payload["live"] = live_res
            evidence.append({"type": "metric", "id": "live_eval_run", "window": run_id, "value": "completed"})

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        return ok(
            {
                "run_id": run_id,
                "result_file": out_path.name,
                "rag_summary": {
                    k: {"recall_at_1": v.get("recall_at_1"), "recall_at_3": v.get("recall_at_3"), "mrr": v.get("mrr")}
                    for k, v in (result_payload.get("modes") or {}).items()
                    if isinstance(v, dict)
                }
                if rag
                else None,
                "routing_included": routing,
                "live_included": live,
            },
            evidence=evidence,
            hint=f"评测结果已写入 evals/results/{out_path.name}，可调 eval_compare 对比基线",
        )

    return audited_call(
        "run_eval",
        level,
        {"rag": rag, "routing": routing, "live": live, "include_dense": include_dense, "out_name": out_name},
        _impl,
    )


# ---------------------------------------------------------------------------
# 10. shadow_replay (L1)
# ---------------------------------------------------------------------------
def shadow_replay(
    *,
    trace_id: str | None = None,
    query: str | None = None,
    user_id: int = 2,
    routing_strategy: str = "deferred",
    incognito: bool = False,
    llm_client: Any | None = None,
) -> dict[str, Any]:
    """在临时 DATA_DIR + EvalGatewayClient 隔离环境中重跑一次历史提问，输出新旧 trace diff，零真实写入。"""

    def _impl() -> dict[str, Any]:
        old_trace: dict[str, Any] | None = None
        resolved_query = (query or "").strip()
        evidence: list[dict[str, Any]] = []

        if trace_id:
            rows = load_traces(trace_id=trace_id)
            if not rows:
                return err("NOT_FOUND", f"未找到 trace：{trace_id}")
            old_trace = rows[-1]
            evidence.append({"type": "trace", "id": trace_id})
            if not resolved_query:
                rag_list = old_trace.get("rag") or []
                if rag_list and isinstance(rag_list[0], dict):
                    resolved_query = str(rag_list[0].get("query") or "").strip()

        if not resolved_query:
            return err("INVALID_ARGUMENT", "请提供 query 或包含 rag.query 的 trace_id")

        if llm_client is None and not settings.deepseek_api_key:
            return err("CONFIG_MISSING", "未配置 DEEPSEEK_API_KEY，无法执行在线 shadow_replay")

        try:
            uid = validate_user_id(user_id)
        except GuardViolation as exc:
            return err(exc.error_code, str(exc))

        from app.auth import UserIdentity
        from app.db.engine import close_db
        from app.db.redis_client import close_redis
        from app.engine.orchestrator import run_coach_chat
        from app.workspace.conv_store import delete_conversation
        from evals.run_eval import EvalGatewayClient

        shadow_uid = 900_000_000 + (uid % 100_000)

        with _REPLAY_LOCK:
            prev_sink = settings.trace_sink
            prev_trace_dir = settings.trace_log_dir
            with tempfile.TemporaryDirectory(prefix="yuedong_shadow_") as tmp_dir:
                settings.trace_sink = "file"
                settings.trace_log_dir = tmp_dir
                try:
                    async def _run_shadow():
                        cid = None
                        try:
                            identity = UserIdentity(user_id=shadow_uid, token="shadow-token", username="shadow_replay", role="USER")
                            gw = EvalGatewayClient()
                            done = await run_coach_chat(
                                identity,
                                resolved_query,
                                incognito=incognito,
                                llm_client=llm_client,
                                gw=gw,
                                routing_strategy=routing_strategy,
                            )
                            cid = done.get("conversation_id")
                            return done
                        finally:
                            if cid:
                                try:
                                    await delete_conversation(shadow_uid, str(cid))
                                except Exception:  # noqa: BLE001
                                    pass
                            await close_redis()
                            await close_db()

                    done_data = _run_coro(_run_shadow())
                    new_trace_id = done_data.get("trace_id")
                    new_traces = load_traces(trace_id=new_trace_id) if new_trace_id else load_traces()
                    new_trace = new_traces[-1] if new_traces else None
                finally:
                    settings.trace_sink = prev_sink
                    settings.trace_log_dir = prev_trace_dir

        old_tools = [
            (s.get("tool") or {}).get("name")
            for s in ((old_trace or {}).get("steps") or [])
            if isinstance(s, dict) and isinstance(s.get("tool"), dict)
        ]
        new_tools = [
            (s.get("tool") or {}).get("name")
            for s in ((new_trace or {}).get("steps") or [])
            if isinstance(s, dict) and isinstance(s.get("tool"), dict)
        ]
        old_rag_refs = [
            h.get("ref")
            for r in ((old_trace or {}).get("rag") or [])
            if isinstance(r, dict)
            for h in (r.get("hits") or [])[:3]
            if isinstance(h, dict) and h.get("ref")
        ]
        new_rag_refs = [
            h.get("ref")
            for r in ((new_trace or {}).get("rag") or [])
            if isinstance(r, dict)
            for h in (r.get("hits") or [])[:3]
            if isinstance(h, dict) and h.get("ref")
        ]
        for ref in new_rag_refs[:3]:
            evidence.append({"type": "rag_hit", "id": ref})

        return ok(
            {
                "isolated": True,
                "query": mask_str(resolved_query, max_chars=200),
                "answer_preview": mask_str(done_data.get("answer") or "", max_chars=400),
                "diff": {
                    "old_trace_id": trace_id,
                    "new_trace_id": done_data.get("trace_id"),
                    "old_tools": old_tools,
                    "new_tools": new_tools,
                    "old_rag_refs": old_rag_refs,
                    "new_rag_refs": new_rag_refs,
                    "old_elapsed_ms": (old_trace or {}).get("elapsed_ms"),
                    "new_elapsed_ms": done_data.get("elapsed_ms"),
                    "old_tokens": ((old_trace or {}).get("context") or {}).get("total_tokens"),
                    "new_tokens": (done_data.get("usage") or {}).get("total_tokens"),
                },
            },
            evidence=evidence,
            hint="影子回放运行在临时沙箱 + EvalGatewayClient，已销毁临时目录且未触碰真实用户数据",
        )

    return audited_call(
        "shadow_replay",
        "L1",
        {"trace_id": trace_id, "query": query, "user_id": user_id, "routing_strategy": routing_strategy},
        _impl,
    )


# ---------------------------------------------------------------------------
# 11. knowledge_reload (L1)
# ---------------------------------------------------------------------------
def knowledge_reload(*, use_concepts: bool | None = None) -> dict[str, Any]:
    """清空 retriever._RETRIEVER_CACHE 并重建知识索引，返回前后切片数变化。"""

    def _impl() -> dict[str, Any]:
        from app.rag import retriever as retriever_mod

        concepts_flag = settings.rag_use_concepts if use_concepts is None else bool(use_concepts)
        prev_entries = len(retriever_mod._RETRIEVER_CACHE)
        prev_chunks = next((len(r.chunks) for r in retriever_mod._RETRIEVER_CACHE.values()), None)
        retriever_mod._RETRIEVER_CACHE.clear()

        started = time.perf_counter()
        rebuilt = retriever_mod.get_retriever(settings.knowledge_path, use_concepts=concepts_flag)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

        return ok(
            {
                "cleared_cache_entries": prev_entries,
                "previous_chunks": prev_chunks,
                "current_chunks": len(rebuilt.chunks),
                "index_version": retriever_mod.INDEX_VERSION,
                "use_concepts": concepts_flag,
                "rebuild_ms": elapsed_ms,
            },
            evidence=[{"type": "metric", "id": "knowledge_chunks", "window": "current", "value": len(rebuilt.chunks)}],
            hint="知识索引已强制重建",
        )

    return audited_call("knowledge_reload", "L1", {"use_concepts": use_concepts}, _impl)


# ---------------------------------------------------------------------------
# 12. memory_retire_note (L2 写操作：dry_run 预览 + 写前备份)
# ---------------------------------------------------------------------------
def memory_retire_note(
    user_id: int,
    slug: str,
    *,
    dry_run: bool = True,
    reason: str = "",
) -> dict[str, Any]:
    """将用户某条活跃手记置为 retired（MySQL coach_note）；dry_run=True 只预览，dry_run=False 留存审计快照并执行淡出。"""
    level = "L0" if dry_run else "L2"

    def _impl() -> dict[str, Any]:
        try:
            uid = validate_user_id(user_id)
            clean_slug = validate_ops_slug(slug)
        except GuardViolation as exc:
            return err(exc.error_code, str(exc))

        from app.db.engine import close_db
        from app.workspace.memory_store import read_note, retire_note

        async def _load():
            try:
                return await read_note(uid, clean_slug, track_usage=False)
            finally:
                await close_db()

        entry = _run_coro(_load())
        if entry is None or entry.status != "active":
            return err("NOT_FOUND", f"活跃手记不存在：user_id={uid}, slug={clean_slug}")

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        preview = {
            "dry_run": bool(dry_run),
            "user_id": uid,
            "slug": clean_slug,
            "title": entry.title,
            "note_type": entry.note_type,
            "used_count": entry.used_count,
            "reason": mask_str(reason, max_chars=200),
            "source_path": f"users/{uid}/notes/{clean_slug}.md",
            "target_path": f"users/{uid}/retired/{clean_slug}.md",
            "backup_snapshot_id": f"{clean_slug}.{stamp}",
            "restore_hint": f"如需恢复，调用 PATCH /agent/workspace/notes/{clean_slug} (action=restore) 即可从 retired 捞回",
        }
        if dry_run:
            return ok(
                preview,
                evidence=[{"type": "workspace", "id": f"user:{uid}/notes/{clean_slug}.md"}],
                hint="当前为 dry_run 预览，未修改任何数据；确认后传 dry_run=false 并通过 Harness 审批弹窗执行",
            )

        async def _do_retire():
            try:
                ok_ret = await retire_note(uid, clean_slug)
                after = await read_note(uid, clean_slug, track_usage=False)
                return ok_ret, after
            finally:
                await close_db()

        retired, after_entry = _run_coro(_do_retire())
        if not retired:
            return err("EXECUTION_FAILED", f"淡出手记失败：slug={clean_slug}")

        return ok(
            {
                **preview,
                "executed": True,
                "retired_exists": bool(after_entry and after_entry.status == "retired"),
                "backup_snapshot": entry.to_dict(),
            },
            evidence=[{"type": "workspace", "id": f"user:{uid}/retired/{clean_slug}.md"}],
            hint="已记录写前快照并将手记置为 retired，目录视图已同步更新",
        )

    return audited_call(
        "memory_retire_note",
        level,
        {"user_id": user_id, "slug": slug, "dry_run": dry_run, "reason": reason},
        _impl,
    )


# ---------------------------------------------------------------------------
# 13. case_search (L0) & 14. case_save (L1)
# ---------------------------------------------------------------------------
def _case_score(query: str, text: str) -> float:
    q = (query or "").strip().lower()
    t = (text or "").strip().lower()
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    tokens = {tok for tok in re.split(r"[\s,，。、；;?!？！]+", q) if len(tok) >= 2}
    bigrams = {q[i : i + 2] for i in range(max(0, len(q) - 1)) if not q[i : i + 2].isspace()}
    terms = tokens | bigrams
    if not terms:
        return 0.0
    return sum(1 for term in terms if term in t) / len(terms)


def case_search(query: str, limit: int = 10) -> dict[str, Any]:
    """按症状关键词检索 agent/ops_cases/*.md 已沉淀历史病例。"""

    def _impl() -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return err("INVALID_ARGUMENT", "query 不能为空")
        cases_dir = _guard.allowed_roots()["ops_cases"]
        if not cases_dir.exists():
            return ok({"query": q, "total": 0, "cases": []}, hint="ops_cases 目录尚无沉淀病例")

        scored: list[tuple[float, dict[str, Any]]] = []
        for path in sorted(cases_dir.glob("*.md")):
            try:
                content = path.read_text(encoding="utf-8")
            except OSError:
                continue
            score = _case_score(q, f"{path.stem}\n{content}")
            if score >= 0.15:
                first_line = next((ln.lstrip("# ").strip() for ln in content.splitlines() if ln.strip()), path.stem)
                scored.append((
                    score,
                    {
                        "case_id": path.stem,
                        "file": path.name,
                        "title": first_line,
                        "score": round(score, 3),
                        "preview": mask_str(content, max_chars=240),
                    },
                ))
        scored.sort(key=lambda item: item[0], reverse=True)
        top_n = clamp_rows(limit, default=10)
        items = [item for _, item in scored[:top_n]]
        evidence = [{"type": "case", "id": it["case_id"]} for it in items]
        return ok(
            {"query": q, "total": len(scored), "returned": len(items), "cases": items},
            evidence=evidence,
            truncated=len(scored) > top_n,
        )

    return audited_call("case_search", "L0", {"query": query, "limit": limit}, _impl)


def case_save(
    *,
    title: str,
    symptom: str,
    root_cause: str,
    evidence_ids: list[str],
    fix: str,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """将已核验的诊断沉淀为 Markdown 病例（写入 agent/ops_cases/，同名自增编号不覆盖）。"""

    def _impl() -> dict[str, Any]:
        clean_title = (title or "").strip()
        clean_symptom = (symptom or "").strip()
        clean_root = (root_cause or "").strip()
        clean_fix = (fix or "").strip()
        clean_ev = [str(e).strip() for e in (evidence_ids or []) if str(e).strip()]
        if not (clean_title and clean_symptom and clean_root and clean_ev):
            return err("INVALID_ARGUMENT", "title / symptom / root_cause / evidence_ids 均不能为空")

        cases_dir = _guard.allowed_roots()["ops_cases"]
        cases_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        slug_raw = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "-", clean_title).strip("-")[:32] or "case"
        candidate_name = f"case-{day}-{slug_raw}.md"
        idx = 2
        while (cases_dir / candidate_name).exists():
            candidate_name = f"case-{day}-{slug_raw}-{idx}.md"
            idx += 1

        try:
            target = safe_ops_path("ops_cases", candidate_name)
        except GuardViolation as exc:
            return err(exc.error_code, str(exc))

        tag_line = ", ".join(str(t).strip() for t in (tags or []) if str(t).strip()) or "triage"
        md_lines = [
            f"# {mask_str(clean_title, max_chars=100)}",
            "",
            f"- 沉淀时间：{datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')}",
            f"- 标签：{mask_str(tag_line, max_chars=120)}",
            "",
            "## 症状",
            mask_str(clean_symptom, max_chars=800),
            "",
            "## 根因",
            mask_str(clean_root, max_chars=800),
            "",
            "## 证据",
            *[f"- `{mask_str(ev, max_chars=160)}`" for ev in clean_ev[:20]],
            "",
            "## 修复与预防",
            mask_str(clean_fix or "见根因说明", max_chars=800),
            "",
        ]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(md_lines), encoding="utf-8")
        return ok(
            {"case_id": target.stem, "file": target.name, "path": f"ops_cases/{target.name}"},
            evidence=[{"type": "case", "id": target.stem}],
            hint="病例已沉淀（不会覆盖同名旧病例）",
        )

    return audited_call(
        "case_save",
        "L1",
        {"title": title, "evidence_count": len(evidence_ids or []), "tags": tags},
        _impl,
    )


__all__ = [
    "rag_debug",
    "workspace_inspect",
    "business_metric",
    "service_health",
    "eval_compare",
    "run_eval",
    "shadow_replay",
    "knowledge_reload",
    "memory_retire_note",
    "case_search",
    "case_save",
]
