"""ops_mcp 只读数据访问层：加载 Trace v1（独立日志目录）、反馈映射与票据状态（MySQL 8）及统一返回外壳。

约束：不 import app.main（避免拉起 FastAPI 与后台 memory worker）。
"""

from __future__ import annotations

import asyncio
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import settings


def traces_dir() -> Path:
    return settings.trace_log_path


def _run_async(coro: Any) -> Any:
    """在同步 MCP 工具内安全执行异步持久层调用（兼容已有运行中事件循环）。"""
    async def _wrapped():
        from app.db.engine import close_db

        try:
            return await coro
        finally:
            await close_db()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_wrapped())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, _wrapped()).result()


def ok(
    data: Any,
    *,
    evidence: list[dict[str, Any]] | None = None,
    masked: list[str] | None = None,
    truncated: bool = False,
    hint: str = "",
) -> dict[str, Any]:
    return {
        "ok": True,
        "data": data,
        "evidence": evidence or [],
        "masked": masked or [],
        "truncated": truncated,
        "hint": hint,
    }


def err(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error_code": code, "message": message}


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def load_traces(
    *,
    days: int | None = None,
    trace_id: str | None = None,
    include_seed: bool = True,
) -> list[dict[str, Any]]:
    """扫描 traces/*.jsonl，按 created_at 过滤时间窗（days）、trace_id 与是否包含种子轨迹。"""
    tdir = traces_dir()
    if not tdir.exists():
        return []
    cutoff = None
    if days is not None and days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rows: list[dict[str, Any]] = []
    for path in sorted(tdir.glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            if not include_seed and row.get("seed") is True:
                continue
            if trace_id is not None and row.get("trace_id") != trace_id:
                continue
            if cutoff is not None:
                created = _parse_iso(row.get("created_at"))
                if created is not None and created < cutoff:
                    continue
            rows.append(row)
    rows.sort(key=lambda r: str(r.get("created_at") or ""))
    return rows


def feedback_map(user_id: int, conv_id: str) -> dict[str, str]:
    """从 MySQL coach_message.feedback 读取整段会话反馈映射；非法 ID 或库不可达安全降级为空字典。"""
    if not user_id or not conv_id:
        return {}
    try:
        from app.workspace.conv_store import get_feedback_map

        data = _run_async(get_feedback_map(int(user_id), str(conv_id)))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def live_tickets(user_id: int) -> dict[str, dict[str, Any]]:
    """从 MySQL coach_action_ticket 读取用户近期票据实时状态；异常安全降级为空字典。"""
    if not user_id:
        return {}
    try:
        from app.actions.ticket_store import list_user_tickets_map

        data = _run_async(list_user_tickets_map(int(user_id)))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def flag_set(row: dict[str, Any], *, slow_elapsed_ms: int = 8000, slow_ttft_ms: int = 3000) -> set[str]:
    """派生一条 trace 的标记集合（供搜索过滤与报告统计复用）。"""
    flags: set[str] = set()
    if int(row.get("elapsed_ms") or 0) >= slow_elapsed_ms:
        flags.add("slow")
    if int(row.get("ttft_ms") or 0) >= slow_ttft_ms:
        flags.add("slow_ttft")
    if row.get("status") == "max_steps":
        flags.add("max_steps")
    if row.get("status") == "aborted":
        flags.add("aborted")
    steps = row.get("steps") or []
    if any(isinstance(s, dict) and isinstance(s.get("tool"), dict) and s["tool"].get("status") == "error" for s in steps):
        flags.add("tool_error")
    if any(isinstance(s, dict) and isinstance(s.get("hook"), dict) and s["hook"].get("verdict") == "block" for s in steps):
        flags.add("hook_block")
    rag = row.get("rag") or []
    if any(isinstance(r, dict) and r.get("should_refuse") for r in rag):
        flags.add("refused")
    if any(isinstance(r, dict) and (r.get("degraded_mode") or r.get("backend") == "unavailable") for r in rag):
        flags.add("rag_degraded")
    # 负反馈：优先读真实 feedback 文件；种子 trace 用 payload.feedback 标注
    fb = feedback_map(int(row.get("user_id") or 0), str(row.get("conv_id") or ""))
    if fb.get(str(row.get("assistant_seq"))) == "down" or row.get("feedback") == "down":
        flags.add("negative_feedback")
    # 票据失败：按 tickets 里的 id 读实时 _tickets.json
    tickets = live_tickets(int(row.get("user_id") or 0))
    for t in row.get("tickets") or []:
        if not isinstance(t, dict):
            continue
        tid = t.get("ticket_id")
        live = tickets.get(str(tid)) if tid else None
        if isinstance(live, dict) and live.get("status") == "failed":
            flags.add("ticket_failed")
    return flags


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), 1)
    k = (len(ordered) - 1) * pct
    lo = math.floor(k)
    hi = math.ceil(k)
    val = ordered[lo] if lo == hi else ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)
    return round(float(val), 1)


def summarize_trace(row: dict[str, Any], flags: set[str] | None = None) -> dict[str, Any]:
    flags = flags if flags is not None else flag_set(row)
    steps = row.get("steps") or []
    rag = row.get("rag") or []
    return {
        "trace_id": row.get("trace_id"),
        "created_at": row.get("created_at"),
        "user_id": row.get("user_id"),
        "conv_id": row.get("conv_id"),
        "status": row.get("status"),
        "incognito": bool(row.get("incognito")),
        "elapsed_ms": row.get("elapsed_ms"),
        "ttft_ms": row.get("ttft_ms"),
        "route_reason": (row.get("route") or {}).get("reason"),
        "tools": [s["tool"].get("name") for s in steps if isinstance(s.get("tool"), dict)],
        "rag_count": len(rag),
        "rag_refused": "refused" in flags,
        "flags": sorted(flags),
        "seed": bool(row.get("seed")),
    }


__all__ = [
    "ok",
    "err",
    "load_traces",
    "feedback_map",
    "live_tickets",
    "flag_set",
    "percentile",
    "summarize_trace",
    "traces_dir",
]
