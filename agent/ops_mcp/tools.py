"""yuedong-ops-mcp 的前三个 MVP 只读工具（L0）：质量周报 / 轨迹检索 / 单条轨迹全量。

所有工具返回统一外壳 {ok, data, evidence, masked, truncated, hint}；
evidence.id 一律是可回查的真实标识（trace_id / chunkId / 指标名）。
"""

from __future__ import annotations

from typing import Any

from .audit import audited_call
from .store import (
    err,
    feedback_map,
    flag_set,
    live_tickets,
    load_traces,
    ok,
    percentile,
    summarize_trace,
)

_VALID_QUERY_TYPES = {
    "slow",
    "slow_ttft",
    "tool_error",
    "hook_block",
    "max_steps",
    "negative_feedback",
    "aborted",
    "ticket_failed",
    "refused",
    "rag_degraded",
}


def coach_quality_report(days: int = 7, *, include_seed: bool = True) -> dict[str, Any]:
    """按时间窗聚合教练质量指标（轮数、TTFT p50/p95、耗时 p95、Token、工具错误率、Hook 拦截、拒答率、负反馈率）。"""

    def _impl() -> dict[str, Any]:
        rows = load_traces(days=days, include_seed=include_seed)
        if not rows:
            return ok(
                {
                    "window_days": days,
                    "include_seed": include_seed,
                    "turns": 0,
                    "real_turns": 0,
                    "seed_turns": 0,
                    "note": "时间窗内没有 trace，可先跑 scripts/seed_traces.py 生成种子数据",
                },
                hint="调用 scripts/seed_traces.py 或在教练端产生真实对话后再查",
            )

        flags_list = [flag_set(r) for r in rows]
        ttfts = [float(r.get("ttft_ms")) for r in rows if isinstance(r.get("ttft_ms"), (int, float))]
        elapseds = [float(r.get("elapsed_ms")) for r in rows if isinstance(r.get("elapsed_ms"), (int, float))]
        total_tokens = 0
        total_tool_calls = 0
        tool_errors = 0
        for r in rows:
            ctx = r.get("context") or {}
            total_tokens += int(ctx.get("total_tokens") or 0)
            for s in r.get("steps") or []:
                tool = s.get("tool") if isinstance(s, dict) else None
                if isinstance(tool, dict):
                    total_tool_calls += 1
                    if tool.get("status") == "error":
                        tool_errors += 1

        turns = len(rows)
        seed_turns = sum(1 for r in rows if r.get("seed") is True)
        real_turns = turns - seed_turns
        refused = sum(1 for f in flags_list if "refused" in f)
        hook_blocked = sum(1 for f in flags_list if "hook_block" in f)
        neg = sum(1 for f in flags_list if "negative_feedback" in f)
        max_steps = sum(1 for f in flags_list if "max_steps" in f)
        tool_error_turns = sum(1 for f in flags_list if "tool_error" in f)
        neg_traces = [
            {"trace_id": r.get("trace_id"), "user_id": r.get("user_id"), "route_reason": (r.get("route") or {}).get("reason")}
            for r, f in zip(rows, flags_list)
            if "negative_feedback" in f
        ][:5]

        data = {
            "window_days": days,
            "include_seed": include_seed,
            "turns": turns,
            "real_turns": real_turns,
            "seed_turns": seed_turns,
            "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 1) if ttfts else None,
            "ttft_p50_ms": percentile(ttfts, 0.50),
            "ttft_p95_ms": percentile(ttfts, 0.95),
            "elapsed_p95_ms": percentile(elapseds, 0.95),
            "total_tokens": total_tokens,
            "avg_tokens_per_turn": round(total_tokens / turns, 1) if turns else None,
            "tool_calls": total_tool_calls,
            "tool_error_rate": round(tool_errors / total_tool_calls, 4) if total_tool_calls else 0.0,
            "tool_error_turns": tool_error_turns,
            "hook_blocks": hook_blocked,
            "max_steps_turns": max_steps,
            "refused_turns": refused,
            "refusal_rate": round(refused / turns, 4),
            "negative_feedback_turns": neg,
            "negative_feedback_rate": round(neg / turns, 4),
            "negative_feedback_traces": neg_traces,
        }
        evidence = [
            {"type": "metric", "id": "turns", "window": f"last_{days}d", "value": turns},
            {"type": "metric", "id": "ttft_p95_ms", "window": f"last_{days}d", "value": data["ttft_p95_ms"]},
            {"type": "metric", "id": "refusal_rate", "window": f"last_{days}d", "value": data["refusal_rate"]},
        ]
        for item in neg_traces:
            evidence.append({"type": "trace", "id": item["trace_id"]})
        return ok(data, evidence=evidence)

    return audited_call("coach_quality_report", "L0", {"days": days, "include_seed": include_seed}, _impl)


def trace_search(
    *,
    days: int | None = 7,
    user_id: int | None = None,
    conv_id: str | None = None,
    query_type: str | None = None,
    tool: str | None = None,
    limit: int = 50,
    include_seed: bool = True,
) -> dict[str, Any]:
    """按时间窗 / 用户 / 会话 / 症状类型过滤轨迹，返回轻量摘要列表。"""

    def _impl() -> dict[str, Any]:
        if query_type is not None and query_type not in _VALID_QUERY_TYPES:
            return err("INVALID_ARGUMENT", f"未知 query_type：{query_type}，可选：{sorted(_VALID_QUERY_TYPES)}")
        clamped_limit = max(1, min(int(limit or 50), 200))
        rows = load_traces(days=days, include_seed=include_seed)
        matched: list[dict[str, Any]] = []
        for row in rows:
            if user_id is not None and int(row.get("user_id") or 0) != int(user_id):
                continue
            if conv_id is not None and str(row.get("conv_id") or "") != str(conv_id):
                continue
            flags = flag_set(row)
            if query_type is not None and query_type not in flags:
                continue
            if tool is not None:
                tool_names = [
                    (s.get("tool") or {}).get("name")
                    for s in row.get("steps") or []
                    if isinstance(s, dict) and isinstance(s.get("tool"), dict)
                ]
                if tool not in tool_names:
                    continue
            matched.append(summarize_trace(row, flags))

        matched.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        truncated = len(matched) > clamped_limit
        page = matched[:clamped_limit]
        evidence = [{"type": "trace", "id": m["trace_id"]} for m in page[:20]]
        return ok(
            {
                "total": len(matched),
                "returned": len(page),
                "filters": {
                    "days": days,
                    "user_id": user_id,
                    "conv_id": conv_id,
                    "query_type": query_type,
                    "tool": tool,
                    "include_seed": include_seed,
                },
                "traces": page,
            },
            evidence=evidence,
            truncated=truncated,
            hint="拿 trace_id 调 trace_inspect 看逐步详情" if page else "没有匹配的 trace",
        )

    return audited_call(
        "trace_search",
        "L0",
        {"days": days, "user_id": user_id, "conv_id": conv_id, "query_type": query_type, "tool": tool, "limit": limit, "include_seed": include_seed},
        _impl,
    )


def trace_inspect(trace_id: str) -> dict[str, Any]:
    """单条 trace 全量：逐步耗时、工具状态、Hook 判定、RAG 分数、Token，以及实时反馈与票据状态。"""

    def _impl() -> dict[str, Any]:
        if not trace_id:
            return err("INVALID_ARGUMENT", "trace_id 不能为空")
        rows = load_traces(trace_id=trace_id)
        if not rows:
            return err("NOT_FOUND", f"未找到 trace：{trace_id}")
        row = rows[-1]
        flags = flag_set(row)
        user_id = int(row.get("user_id") or 0)
        conv_id = str(row.get("conv_id") or "")
        feedback = feedback_map(user_id, conv_id)
        tickets_live = live_tickets(user_id)

        tickets = []
        for t in row.get("tickets") or []:
            item = dict(t)
            live = tickets_live.get(str(item.get("ticket_id")))
            if isinstance(live, dict):
                item["live_status"] = live.get("status")
                item["live_result_error"] = (live.get("result") or {}).get("error") if isinstance(live.get("result"), dict) else None
            tickets.append(item)

        data = {
            "trace": row,
            "flags": sorted(flags),
            "feedback": {
                "assistant_seq": row.get("assistant_seq"),
                "verdict": feedback.get(str(row.get("assistant_seq"))) or row.get("feedback"),
            },
            "tickets": tickets,
            "rag_summary": [
                {
                    "mode": r.get("mode"),
                    "backend": r.get("backend"),
                    "degraded_mode": r.get("degraded_mode"),
                    "should_refuse": r.get("should_refuse"),
                    "confidence": r.get("confidence"),
                    "threshold": r.get("threshold"),
                    "refuse_reason": r.get("refuse_reason"),
                    "top_ref": (r.get("hits") or [{}])[0].get("ref") if r.get("hits") else None,
                }
                for r in row.get("rag") or []
                if isinstance(r, dict)
            ],
            "masked": ["username", "nickname"],
        }
        evidence: list[dict[str, Any]] = [{"type": "trace", "id": row.get("trace_id")}]
        for r in row.get("rag") or []:
            for h in (r.get("hits") or [])[:3]:
                if isinstance(h, dict) and h.get("ref"):
                    evidence.append({"type": "rag_hit", "id": h["ref"], "score": h.get("score")})
        return ok(data, evidence=evidence, masked=["username", "nickname"])

    return audited_call("trace_inspect", "L0", {"trace_id": trace_id}, _impl)
