"""生成种子轨迹（开发/演示用，非真实线上流量）。

用法（在 agent/ 目录下）：
    uv run python scripts/seed_traces.py            # 生成 40 条到 {DATA_DIR}/traces/seed-YYYY-MM-DD.jsonl
    uv run python scripts/seed_traces.py --count 36

说明：真实数据里没有足够会话历史，本脚本用 evals 里的 RAG/拒答/路由问题重放出
字段结构 100% 对齐 Trace v1 的种子轨迹（含慢 TTFT、工具报错、Hook 拦截、触顶 max_steps、
拒答、负反馈、aborted 等分布），每条带 `"seed": true` 标注，不冒充真实流量。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from app.config import settings  # noqa: E402
from app.rag.retriever import get_retriever  # noqa: E402

RNG = random.Random(20261220)


def _rag_entry(query: str, retriever: Any, *, latency_ms: float = 1.2) -> dict[str, Any]:
    res = retriever.search(query, limit=3, mode=settings.rag_mode, threshold=settings.rag_refuse_threshold)
    hits = [
        {
            "rank": h.get("rank"),
            "ref": h.get("chunkId"),
            "score": h.get("score"),
            "vec_sim": h.get("vecSim"),
            "kw_score": h.get("kwScore"),
            "rerank_score": h.get("rerankScore"),
        }
        for h in (res.get("hits") or res.get("chunks") or [])[:3]
    ]
    return {
        "query": query,
        "mode": res.get("mode"),
        "backend": res.get("backend"),
        "index_version": res.get("indexVersion"),
        "degraded_mode": res.get("degradedMode"),
        "latency_ms": round(latency_ms, 2),
        "stage_ms": res.get("stageMs"),
        "should_refuse": bool(res.get("shouldRefuse")),
        "confidence": res.get("confidence"),
        "confidence_basis": res.get("confidenceBasis"),
        "threshold": res.get("threshold"),
        "threshold_mode": res.get("thresholdMode") or "absolute",
        "max_score": hits[0].get("score") if hits else None,
        "refuse_reason": res.get("refuseReason"),
        "rerank_reason": res.get("rerankReason"),
        "hits": hits,
    }


def _base(index: int, kind: str) -> dict[str, Any]:
    offset_days = index % 7
    created = datetime.now(timezone.utc) - timedelta(days=offset_days, hours=(index * 3) % 12, minutes=(index * 7) % 60)
    return {
        "schema_ver": 1,
        "trace_id": f"tr_seed_{created.strftime('%Y%m%d%H%M%S')}_{index:04d}",
        "created_at": created.isoformat().replace("+00:00", "Z"),
        "user_id": 2 if index % 4 else 3,
        "conv_id": f"seed-conv-{index:04d}",
        "user_seq": 2 * (index % 5) + 1,
        "assistant_seq": 2 * (index % 5) + 2,
        "incognito": False,
        "model": settings.deepseek_model,
        "status": "completed",
        "elapsed_ms": 4200 + RNG.randint(0, 1800),
        "ttft_ms": 1400 + RNG.randint(0, 900),
        "route": {"strategy": "context", "reason": "context_continuation", "tools_count": 9, "tools": ["get_coach_snapshot", "search_knowledge"], "shop_mounted": False},
        "context": {"history_msgs": 4, "prompt_tokens": 7200 + RNG.randint(0, 900), "completion_tokens": 520 + RNG.randint(0, 160), "total_tokens": 0},
        "steps": [],
        "rag": [],
        "tickets": [],
        "seed": True,
        "kind": kind,
    }


def build_seed_traces(retriever: Any, count: int = 40) -> list[dict[str, Any]]:
    rag_rows = json.loads((AGENT_DIR / "evals" / "rag_dataset.json").read_text(encoding="utf-8"))
    refusal_rows = json.loads((AGENT_DIR / "evals" / "rag_refusal_dataset.json").read_text(encoding="utf-8"))
    in_queries = [r["query"] for r in rag_rows]
    # 仅挑选实际触发 shouldRefuse=True 的域外题用于 kind="refused"，避免把泄漏样本误标成 refused
    out_queries = [
        r["query"]
        for r in refusal_rows
        if r["label"] == "out"
        and retriever.search(
            r["query"], limit=1, mode=settings.rag_mode, threshold=settings.rag_refuse_threshold
        ).get("shouldRefuse")
    ] or [r["query"] for r in refusal_rows if r["label"] == "out"]

    kinds = (
        ["normal"] * 10
        + ["refused"] * 6
        + ["slow_ttft"] * 6
        + ["tool_error"] * 5
        + ["hook_block"] * 4
        + ["max_steps"] * 4
        + ["negative_feedback"] * 3
        + ["aborted"] * 2
    )
    kinds = kinds[:count] if len(kinds) >= count else (kinds + ["normal"] * (count - len(kinds)))
    traces: list[dict[str, Any]] = []

    for i, kind in enumerate(kinds, start=1):
        row = _base(i, kind)
        query = in_queries[(i - 1) % len(in_queries)]
        if kind == "refused":
            query = out_queries[(i - 1) % len(out_queries)]
        rag = _rag_entry(query, retriever, latency_ms=RNG.uniform(0.8, 2.5))
        row["rag"] = [rag]

        tool_step = {
            "name": "search_knowledge",
            "args_digest": f'{{"query": "{query}"}}'[:160],
            "exec_ms": RNG.randint(1, 8),
            "status": "ok",
            "result_bytes": RNG.randint(800, 1600),
            "result_preview": f"[{rag['mode']}] shouldRefuse={rag['should_refuse']} hits={len(rag['hits'])}",
        }
        row["steps"] = [
            {"idx": 0, "llm_ms": RNG.randint(700, 1400), "ttft_ms": RNG.randint(300, 700), "finish": "tool_calls", "usage": {"prompt_tokens": 4100, "completion_tokens": 90, "total_tokens": 4190}, "tool": tool_step, "hook": None},
            {"idx": 1, "llm_ms": 900 + RNG.randint(0, 500), "ttft_ms": 420, "finish": "stop", "usage": {"prompt_tokens": 3100, "completion_tokens": 430, "total_tokens": 3530}, "tool": None, "hook": None},
        ]

        if kind == "slow_ttft":
            row["ttft_ms"] = RNG.randint(6000, 9500)
            row["elapsed_ms"] = row["ttft_ms"] + RNG.randint(4000, 8000)
            row["steps"][0]["llm_ms"] = row["ttft_ms"] + 300
        elif kind == "tool_error":
            row["steps"][0]["tool"]["status"] = "error"
            row["steps"][0]["tool"]["result_preview"] = '{"error": "业务网关超时"}'
            row["route"]["reason"] = "semantic_fallback"
        elif kind == "hook_block":
            row["steps"].append({
                "idx": 2,
                "llm_ms": 1200,
                "ttft_ms": 450,
                "finish": "tool_calls",
                "usage": {"prompt_tokens": 3600, "completion_tokens": 120, "total_tokens": 3720},
                "tool": {"name": "propose_sport_record", "args_digest": '{"action": "create", "items": [{"sportName": "跑步", "durationSec": 25200}]}', "exec_ms": 1, "status": "blocked", "result_bytes": 210, "result_preview": "blocked: 单次超 6 小时"},
                "hook": {"verdict": "block", "rule": "check_sport_record_batch", "detail": "用户原话单次时长超 6 小时"},
            })
            row["route"]["tools"].append("propose_sport_record")
        elif kind == "max_steps":
            row["status"] = "max_steps"
            row["elapsed_ms"] = RNG.randint(15000, 22000)
            for j in range(8):
                row["steps"].append({
                    "idx": 2 + j,
                    "llm_ms": 1100,
                    "ttft_ms": 380,
                    "finish": "tool_calls",
                    "usage": {"prompt_tokens": 3000, "completion_tokens": 80, "total_tokens": 3080},
                    "tool": {"name": "get_coach_snapshot", "args_digest": '{"days": 7}', "exec_ms": RNG.randint(50, 260), "status": "ok", "result_bytes": 900, "result_preview": "snapshot ok"},
                    "hook": None,
                })
        elif kind == "negative_feedback":
            row["feedback"] = "down"
            row["steps"][1]["tool"] = None
        elif kind == "aborted":
            row["status"] = "aborted"
            row["elapsed_ms"] = RNG.randint(1800, 3200)
            row["steps"] = row["steps"][:1]

        row["context"]["total_tokens"] = row["context"]["prompt_tokens"] + row["context"]["completion_tokens"]
        traces.append(row)
    return traces


def write_seeds(traces: list[dict[str, Any]]) -> Path:
    out_dir = settings.data_path / "traces"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"seed-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.jsonl"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in traces:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="生成悦动 Copilot 种子轨迹")
    parser.add_argument("--count", type=int, default=40)
    args = parser.parse_args()
    retriever = get_retriever(settings.knowledge_path, use_concepts=settings.rag_use_concepts)
    traces = build_seed_traces(retriever, count=args.count)
    path = write_seeds(traces)
    print(f"已生成 {len(traces)} 条种子轨迹 → {path}")


if __name__ == "__main__":
    main()
