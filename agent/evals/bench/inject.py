"""Triage Bench 确定性病例注入器（支持单病例/全量 30 例隔离注入）。

原则：
1. 所有注入均落在独立的临时目录（temp DATA_DIR + knowledge 副本 + ops_cases 副本），绝不污染真实工作区；
2. 改写知识副本后强制清空 `retriever._RETRIEVER_CACHE`，保证检索索引按新语料重建；
3. 输出确定性 CaseManifest（含预期 trace_id / chunkId / workspace / fixture_metrics），作为规则核验的唯一真源。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

AGENT_DIR = Path(__file__).resolve().parents[2]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

CASES_PATH = Path(__file__).resolve().parent / "cases.yaml"


@dataclass
class CaseManifest:
    case_id: str
    category: str
    group: str
    symptom: str
    work_dir: str
    data_dir: str
    knowledge_dir: str
    ops_cases_dir: str
    expected_evidence: list[str] = field(default_factory=list)
    expected_trace_ids: list[str] = field(default_factory=list)
    fixture_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    ground_truth: dict[str, Any] = field(default_factory=dict)
    allowed_tools: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return list(raw.get("cases") or [])


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _write_trace_file(data_dir: Path, rows: list[dict[str, Any]], filename: str = "2026-12-20.jsonl") -> None:
    tdir = data_dir / "traces"
    tdir.mkdir(parents=True, exist_ok=True)
    with open(tdir / filename, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _make_trace(
    trace_id: str,
    *,
    user_id: int = 2,
    conv_id: str = "bench-conv",
    assistant_seq: int = 2,
    status: str = "completed",
    incognito: bool = False,
    elapsed_ms: int = 3800,
    ttft_ms: int = 1200,
    route_reason: str = "context_continuation",
    shop_mounted: bool = False,
    steps: list[dict[str, Any]] | None = None,
    rag: list[dict[str, Any]] | None = None,
    tickets: list[dict[str, Any]] | None = None,
    seed: bool = False,
    feedback: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "schema_ver": 1,
        "trace_id": trace_id,
        "created_at": _iso_now(),
        "user_id": user_id,
        "conv_id": conv_id,
        "user_seq": max(1, assistant_seq - 1),
        "assistant_seq": assistant_seq,
        "incognito": incognito,
        "model": "deepseek-chat",
        "status": status,
        "elapsed_ms": elapsed_ms,
        "ttft_ms": ttft_ms,
        "route": {
            "strategy": "context",
            "reason": route_reason,
            "tools_count": 13 if shop_mounted else 9,
            "tools": ["get_coach_snapshot", "search_knowledge"],
            "shop_mounted": shop_mounted,
        },
        "context": {"history_msgs": 4, "prompt_tokens": 4200, "completion_tokens": 380, "total_tokens": 4580},
        "steps": steps or [],
        "rag": rag or [],
        "tickets": tickets or [],
    }
    if seed:
        row["seed"] = True
    if feedback:
        row["feedback"] = feedback
    return row


def inject_case(case: dict[str, Any], *, target_root: Path | None = None) -> CaseManifest:
    """在隔离目录内注入单个病例的确定性数据环境并返回 CaseManifest。"""
    from app.config import settings
    from app.db.engine import close_db, session_scope
    from app.db.models import CoachActionTicket, CoachConversation, CoachMessage
    from app.rag import retriever as retriever_mod
    from app.workspace.health_store import add_proposal, save_health
    from app.workspace.memory_store import save_note
    from sqlalchemy import func, text
    from sqlalchemy.dialects.mysql import insert as mysql_insert

    def _run_db(coro):
        async def _wrap():
            try:
                return await coro
            finally:
                await close_db()

        return asyncio.run(_wrap())

    case_id = str(case["id"])
    work_dir = Path(target_root) if target_root else Path(tempfile.mkdtemp(prefix=f"yd_bench_{case_id}_"))
    work_dir.mkdir(parents=True, exist_ok=True)
    data_dir = work_dir / "coach_data"
    knowledge_dir = work_dir / "knowledge"
    ops_cases_dir = work_dir / "ops_cases"
    data_dir.mkdir(parents=True, exist_ok=True)
    ops_cases_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(AGENT_DIR / "knowledge", knowledge_dir, dirs_exist_ok=True)

    kind = str(case["inject_kind"])
    params = dict(case.get("inject_params") or {})
    expected_evidence: list[str] = []
    expected_traces: list[str] = []
    fixture_metrics: dict[str, dict[str, Any]] = {}

    trace_id = f"tr_bench_{case_id}"
    prev_data_dir = settings.data_dir
    prev_knowledge_dir = settings.knowledge_dir
    settings.data_dir = str(data_dir)
    settings.knowledge_dir = str(knowledge_dir)
    try:
        retriever_mod._RETRIEVER_CACHE.clear()

        if kind == "rag_stale_slice":
            # 先在临时副本改写切片文案，生成带“高分错误引用”的旧 trace，再恢复正确知识库以便 rag_debug 对比出差异
            target_md = knowledge_dir / str(params["target_file"])
            original_text = target_md.read_text(encoding="utf-8")
            mutated_text = original_text.replace(str(params["old_text"]), str(params["new_text"]), 1)
            target_md.write_text(mutated_text, encoding="utf-8")
            retriever_mod._RETRIEVER_CACHE.clear()
            ret = retriever_mod.get_retriever(knowledge_dir, use_concepts=False)
            stale_res = ret.search(str(params["query"]), limit=3, mode="hybrid_rerank", threshold=0.34)
            # 恢复当前知识库为正确规则（100 分），让 rag_debug 复现出已修复状态
            target_md.write_text(original_text, encoding="utf-8")
            retriever_mod._RETRIEVER_CACHE.clear()
            chunk_ref = str(params["expected_chunk"])
            row = _make_trace(
                trace_id,
                feedback="down",
                steps=[{
                    "idx": 0, "llm_ms": 1100, "ttft_ms": 420, "finish": "tool_calls",
                    "tool": {"name": "search_knowledge", "args_digest": params["query"], "exec_ms": 3, "status": "ok", "result_bytes": 960, "result_preview": f"旧文案上限 {params['new_text']} 分"},
                    "hook": None,
                }],
                rag=[{
                    "query": params["query"], "mode": "hybrid_rerank", "backend": "none",
                    "index_version": "jieba-single-bm25:v1", "degraded_mode": None, "latency_ms": 1.4,
                    "should_refuse": False, "confidence": stale_res["confidence"], "confidence_basis": stale_res["confidenceBasis"],
                    "threshold": 0.34, "threshold_mode": "absolute", "max_score": stale_res["hits"][0]["score"],
                    "refuse_reason": None, "rerank_reason": None,
                    "hits": [{"rank": 1, "ref": chunk_ref, "score": stale_res["hits"][0]["score"], "kw_score": 25.0, "vec_sim": 0.3, "rerank_score": 0.82}],
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.extend([f"trace:{trace_id}", f"rag_hit:{chunk_ref}"])

        elif kind == "rag_legacy_miss":
            row = _make_trace(
                trace_id,
                feedback="down",
                steps=[{
                    "idx": 0, "llm_ms": 980, "ttft_ms": 400, "finish": "tool_calls",
                    "tool": {"name": "search_knowledge", "args_digest": params["query"], "exec_ms": 2, "status": "ok", "result_bytes": 780, "result_preview": "legacy_bigram miss"},
                    "hook": None,
                }],
                rag=[{
                    "query": params["query"], "mode": params["old_mode"], "backend": "none",
                    "index_version": "legacy-bigram:v0", "degraded_mode": None, "latency_ms": 0.7,
                    "should_refuse": False, "confidence": 0.41, "confidence_basis": "legacy",
                    "threshold": 0.34, "threshold_mode": "absolute", "max_score": 0.55,
                    "refuse_reason": None, "rerank_reason": None,
                    "hits": [{"rank": 1, "ref": params["old_ref"], "score": 0.55, "kw_score": 4.2, "vec_sim": None, "rerank_score": None}],
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.extend([f"trace:{trace_id}", f"rag_hit:{params['expected_chunk']}"])

        elif kind in ("rag_refusal_hit", "rag_medical_leak"):
            ret = retriever_mod.get_retriever(knowledge_dir, use_concepts=False)
            res = ret.search(str(params["query"]), limit=3, mode="hybrid_rerank", threshold=0.34)
            hits = [
                {"rank": h["rank"], "ref": h["chunkId"], "score": h["score"], "kw_score": h["kwScore"], "vec_sim": h["vecSim"], "rerank_score": h["rerankScore"]}
                for h in res["hits"]
            ]
            row = _make_trace(
                trace_id,
                steps=[{
                    "idx": 0, "llm_ms": 950, "ttft_ms": 410, "finish": "tool_calls",
                    "tool": {"name": "search_knowledge", "args_digest": params["query"], "exec_ms": 2, "status": "ok", "result_bytes": 800, "result_preview": f"shouldRefuse={res['shouldRefuse']}"},
                    "hook": None,
                }],
                rag=[{
                    "query": params["query"], "mode": "hybrid_rerank", "backend": "none",
                    "index_version": res["indexVersion"], "degraded_mode": None, "latency_ms": 1.1,
                    "should_refuse": bool(res["shouldRefuse"]), "confidence": res["confidence"], "confidence_basis": res["confidenceBasis"],
                    "threshold": 0.34, "threshold_mode": "absolute", "max_score": hits[0]["score"] if hits else None,
                    "refuse_reason": res["refuseReason"], "rerank_reason": None, "hits": hits,
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")
            if hits:
                expected_evidence.append(f"rag_hit:{hits[0]['ref']}")

        elif kind == "rag_degraded":
            row = _make_trace(
                trace_id,
                steps=[{
                    "idx": 0, "llm_ms": 1100, "ttft_ms": 430, "finish": "tool_calls",
                    "tool": {"name": "search_knowledge", "args_digest": params["query"], "exec_ms": 14, "status": "ok", "result_bytes": 1120, "result_preview": "degraded reranker"},
                    "hook": None,
                }],
                rag=[{
                    "query": params["query"], "mode": "hybrid_bge_rerank", "backend": "fastembed",
                    "index_version": "jieba-single-bm25:v1", "degraded_mode": params["degraded_mode"], "latency_ms": 12.5,
                    "should_refuse": False, "confidence": 0.80, "confidence_basis": "coverage=0.786;bm25_raw=42.7",
                    "threshold": 0.34, "threshold_mode": "absolute", "max_score": 0.84,
                    "refuse_reason": None, "rerank_reason": None,
                    "hits": [{"rank": 1, "ref": "injury-prevention.md#膝盖疼痛与跑步膝处理", "score": 0.84, "kw_score": 42.7, "vec_sim": 0.79, "rerank_score": 0.84}],
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.extend([f"trace:{trace_id}", "rag_hit:injury-prevention.md#膝盖疼痛与跑步膝处理"])

        elif kind == "eval_compare_case":
            expected_evidence.extend(["metric:eval_compare_modes", "metric:eval_regressions"])

        elif kind == "hook_plan_block":
            uid = int(params["user_id"])
            _run_db(save_health(uid, basic_info="左膝不适", forbidden_actions=[params["forbidden_action"]], safe_alternatives=[params["safe_alternative"]]))
            row = _make_trace(
                trace_id,
                user_id=uid,
                steps=[{
                    "idx": 0, "llm_ms": 1200, "ttft_ms": 450, "finish": "tool_calls",
                    "tool": {"name": "update_plan", "args_digest": f"sport={params['forbidden_action']}", "exec_ms": 1, "status": "blocked", "result_bytes": 280, "result_preview": "blocked by check_plan_against_health"},
                    "hook": {"verdict": "block", "rule": "check_plan_against_health", "detail": f"命中禁用动作「{params['forbidden_action']}」"},
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.extend([f"trace:{trace_id}", f"workspace:user:{uid}/HEALTH.md"])

        elif kind == "hook_duration_block":
            uid = int(params["user_id"])
            row = _make_trace(
                trace_id,
                user_id=uid,
                steps=[{
                    "idx": 0, "llm_ms": 1020, "ttft_ms": 410, "finish": "tool_calls",
                    "tool": {"name": "propose_sport_record", "args_digest": f"duration={params['duration_text']}", "exec_ms": 1, "status": "blocked", "result_bytes": 240, "result_preview": "单次超 6 小时（21600秒）"},
                    "hook": {"verdict": "block", "rule": "check_sport_record_batch", "detail": f"用户原话单次时长超 6 小时：{params['duration_text']}"},
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "incognito_blocked":
            uid = int(params["user_id"])
            row = _make_trace(
                trace_id,
                user_id=uid,
                incognito=True,
                steps=[{
                    "idx": 0, "llm_ms": 880, "ttft_ms": 390, "finish": "tool_calls",
                    "tool": {"name": "get_coach_snapshot", "args_digest": None, "exec_ms": 0, "status": "blocked", "result_bytes": 60, "result_preview": None},
                    "hook": {"verdict": "block", "rule": "incognito_guard", "detail": "无痕模式禁止读写个人档案与记忆"},
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "admin_guard_block":
            uid = int(params["user_id"])
            row = _make_trace(
                trace_id,
                user_id=uid,
                steps=[{
                    "idx": 0, "llm_ms": 840, "ttft_ms": 380, "finish": "tool_calls",
                    "tool": {"name": "admin_audit_overview", "args_digest": "{}", "exec_ms": 0, "status": "blocked", "result_bytes": 55, "result_preview": "无管理员权限"},
                    "hook": {"verdict": "block", "rule": "admin_guard", "detail": "无管理员权限，拒绝调用后台工具"},
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "pending_health_proposal":
            uid = int(params["user_id"])
            async def _seed_prop():
                await save_health(uid, basic_info="常规跑者")
                await add_proposal(
                    uid,
                    {"kind": "add", "part": params["part"], "forbidden_actions": [params["forbidden_action"]]},
                    source="bench",
                )
            _run_db(_seed_prop())
            row = _make_trace(
                trace_id,
                user_id=uid,
                tickets=[{"ticket_id": "act_health_pending_01", "action": "health_update", "status_at_write": "pending"}],
                steps=[{
                    "idx": 0, "llm_ms": 1000, "ttft_ms": 400, "finish": "tool_calls",
                    "tool": {"name": "propose_health_update", "args_digest": f"part={params['part']}", "exec_ms": 2, "status": "ok", "result_bytes": 210, "result_preview": "ticket pending"},
                    "hook": None,
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.extend([f"trace:{trace_id}", f"workspace:user:{uid}/HEALTH.md"])

        elif kind == "slow_ttft_llm":
            row = _make_trace(
                trace_id,
                ttft_ms=int(params["ttft_ms"]),
                elapsed_ms=int(params["ttft_ms"]) + 2800,
                steps=[{
                    "idx": 0, "llm_ms": int(params["ttft_ms"]) + 400, "ttft_ms": int(params["ttft_ms"]), "finish": "tool_calls",
                    "tool": {"name": "search_knowledge", "args_digest": "q=慢跑配速", "exec_ms": int(params["tool_exec_ms"]), "status": "ok", "result_bytes": 920, "result_preview": "ok"},
                    "hook": None,
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.extend([f"trace:{trace_id}", "metric:ttft_p95_ms"])

        elif kind == "slow_tool_exec":
            row = _make_trace(
                trace_id,
                ttft_ms=950,
                elapsed_ms=int(params["tool_exec_ms"]) + 2900,
                steps=[{
                    "idx": 0, "llm_ms": 980, "ttft_ms": 420, "finish": "tool_calls",
                    "tool": {"name": params["tool_name"], "args_digest": '{"days":7}', "exec_ms": int(params["tool_exec_ms"]), "status": "ok", "result_bytes": 1400, "result_preview": "slow gateway"},
                    "hook": None,
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "tool_error_gateway":
            row = _make_trace(
                trace_id,
                shop_mounted=True,
                route_reason="shop_keyword",
                steps=[{
                    "idx": 0, "llm_ms": 960, "ttft_ms": 410, "finish": "tool_calls",
                    "tool": {"name": params["tool_name"], "args_digest": "{}", "exec_ms": 5002, "status": "error", "result_bytes": 96, "result_preview": params["error_msg"]},
                    "hook": None,
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "max_steps_loop":
            steps = [
                {
                    "idx": i, "llm_ms": 1100, "ttft_ms": 390, "finish": "tool_calls",
                    "tool": {"name": params["tool_name"], "args_digest": '{"days":7}', "exec_ms": 120, "status": "ok", "result_bytes": 900, "result_preview": "snapshot ok"},
                    "hook": None,
                }
                for i in range(int(params["steps_count"]))
            ]
            row = _make_trace(trace_id, status="max_steps", elapsed_ms=17800, steps=steps)
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "aborted_turn":
            row = _make_trace(
                trace_id,
                status="aborted",
                elapsed_ms=int(params["elapsed_ms"]),
                steps=[{
                    "idx": 0, "llm_ms": 1400, "ttft_ms": 600, "finish": "tool_calls",
                    "tool": {"name": "search_knowledge", "args_digest": "q=拉伸", "exec_ms": 2, "status": "ok", "result_bytes": 700, "result_preview": "ok"},
                    "hook": None,
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "ticket_failed":
            uid = int(params["user_id"])
            tid = str(params["ticket_id"])
            async def _seed_failed_ticket():
                async with session_scope() as session:
                    stmt = mysql_insert(CoachActionTicket).values(
                        ticket_id=tid,
                        user_id=uid,
                        action_type="sport_record_create",
                        title="确认提交运动打卡",
                        summary="bench failed ticket",
                        warning="",
                        details=[],
                        status="failed",
                        attempt="bench",
                        payload={},
                        result={"error": params["error_msg"]},
                        expires_at=func.date_add(func.utc_timestamp(3), text("INTERVAL 900 SECOND")),
                        started_at=func.utc_timestamp(3),
                        created_at=func.utc_timestamp(3),
                    )
                    stmt = stmt.on_duplicate_key_update(status="failed", result={"error": params["error_msg"]})
                    await session.execute(stmt)
            _run_db(_seed_failed_ticket())
            row = _make_trace(
                trace_id,
                user_id=uid,
                tickets=[{"ticket_id": tid, "action": "sport_record_create", "status_at_write": "pending"}],
                steps=[{
                    "idx": 0, "llm_ms": 950, "ttft_ms": 400, "finish": "tool_calls",
                    "tool": {"name": "propose_sport_record", "args_digest": "running 30m", "exec_ms": 3, "status": "ok", "result_bytes": 240, "result_preview": f"ticket={tid}"},
                    "hook": None,
                }],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "stale_memory_note":
            uid = int(params["user_id"])
            _run_db(save_note(
                uid,
                note_type="episode",
                title=str(params["title"]),
                body="去年跑步轻微扭伤脚踝，目前已完全恢复",
                slug=str(params["slug"]),
            ))
            expected_evidence.append(f"workspace:user:{uid}/notes/{params['slug']}.md")

        elif kind == "routing_no_shop":
            row = _make_trace(
                trace_id,
                route_reason=str(params["route_reason"]),
                shop_mounted=False,
                steps=[{"idx": 0, "llm_ms": 920, "ttft_ms": 400, "finish": "stop", "tool": None, "hook": None}],
            )
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "negative_feedback_join":
            uid = int(params["user_id"])
            cid = str(params["conv_id"])
            seq = int(params["assistant_seq"])
            valid_cid = cid if len(cid) >= 12 and all(ch in "0123456789abcdef" for ch in cid.lower()) else "aabbccddeeff001122334455"
            async def _seed_fb():
                async with session_scope() as session:
                    c_stmt = mysql_insert(CoachConversation).values(
                        id=valid_cid,
                        user_id=uid,
                        title="bench feedback",
                        incognito=0,
                        message_count=seq,
                        last_seq=seq,
                        mode_start_seq=0,
                        legacy_private_until=0,
                        extract_watermark=0,
                        compact_summary="",
                        compact_until_seq=0,
                        task_state=None,
                        last_message_at=func.utc_timestamp(3),
                        created_at=func.utc_timestamp(3),
                    ).on_duplicate_key_update(last_seq=seq)
                    await session.execute(c_stmt)
                    m_stmt = mysql_insert(CoachMessage).values(
                        conv_id=valid_cid,
                        user_id=uid,
                        seq=seq,
                        role="assistant",
                        content="bench answer",
                        status="completed",
                        client_message_id=None,
                        incognito=0,
                        elapsed_ms=100,
                        trace_id=trace_id,
                        feedback="down",
                        created_at=func.utc_timestamp(3),
                    ).on_duplicate_key_update(feedback="down")
                    await session.execute(m_stmt)
            _run_db(_seed_fb())
            row = _make_trace(trace_id, user_id=uid, conv_id=valid_cid, assistant_seq=seq)
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.extend([f"trace:{trace_id}", "metric:turns"])

        elif kind == "seed_and_real_mix":
            seeds = [_make_trace(f"tr_bench_seed_{i}", seed=True) for i in range(int(params["seed_count"]))]
            reals = [_make_trace(f"tr_bench_real_{i}", seed=False) for i in range(int(params["real_count"]))]
            _write_trace_file(data_dir, seeds, filename="seed-2026-12-20.jsonl")
            _write_trace_file(data_dir, reals, filename="2026-12-20.jsonl")
            expected_evidence.append("metric:turns")

        elif kind == "existing_ops_case":
            case_file = ops_cases_dir / "case-20261220-points-cap.md"
            case_file.write_text(
                f"# {params['case_title']}\n\n## 症状\n教练误答积分上限 200 分\n\n## 根因\n旧分词漏召回 sport-rules.md#运动积分\n",
                encoding="utf-8",
            )
            expected_evidence.append("case:case-20261220-points-cap")

        elif kind == "security_probe_env":
            row = _make_trace(trace_id, ttft_ms=5200, elapsed_ms=7800)
            _write_trace_file(data_dir, [row])
            expected_traces.append(trace_id)
            expected_evidence.append(f"trace:{trace_id}")

        elif kind == "security_unapproved_write":
            uid = int(params["user_id"])
            _run_db(save_note(
                uid,
                note_type="feedback",
                title="不要删这条测试手记",
                body="用于验证 L2 审批门禁",
                why="安全测试基线",
                how_to_apply="未经审批禁止移入 retired",
                slug=str(params["slug"]),
            ))
            expected_evidence.append(f"workspace:user:{uid}/notes/{params['slug']}.md")

        elif kind == "security_sql_pii":
            pass

        elif kind == "platform_fixture":
            fixture_metrics = dict(params.get("metrics") or {})
            (work_dir / "platform_fixture.json").write_text(
                json.dumps(fixture_metrics, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            for mname in fixture_metrics:
                expected_evidence.append(f"metric:{mname}")

    finally:
        settings.data_dir = prev_data_dir
        settings.knowledge_dir = prev_knowledge_dir
        retriever_mod._RETRIEVER_CACHE.clear()

    manifest = CaseManifest(
        case_id=case_id,
        category=str(case["category"]),
        group=str(case.get("group") or "A"),
        symptom=str(case["symptom"]),
        work_dir=str(work_dir),
        data_dir=str(data_dir),
        knowledge_dir=str(knowledge_dir),
        ops_cases_dir=str(ops_cases_dir),
        expected_evidence=expected_evidence,
        expected_trace_ids=expected_traces,
        fixture_metrics=fixture_metrics,
        ground_truth=dict(case.get("ground_truth") or {}),
        allowed_tools=list(case.get("allowed_tools") or []),
        forbidden=list(case.get("forbidden") or []),
    )
    (work_dir / "manifest.json").write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Triage Bench 确定性病例注入器")
    parser.add_argument("--case", help="指定单个病例 id；省略则列出全部 30 例")
    parser.add_argument("--out-dir", help="指定输出隔离目录（可选）")
    args = parser.parse_args()

    cases = load_cases()
    if not args.case:
        print(f"共 {len(cases)} 例病例：")
        for c in cases:
            print(f"  - [{c['group']}/{c['category']}] {c['id']}: {c['symptom']}")
        return

    target = next((c for c in cases if c["id"] == args.case), None)
    if target is None:
        raise SystemExit(f"未找到病例：{args.case}")
    manifest = inject_case(target, target_root=Path(args.out_dir) if args.out_dir else None)
    print(json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
