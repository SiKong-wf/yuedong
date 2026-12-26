"""Trace v1：AI 教练每轮对话的结构化执行轨迹（append-only JSONL，按天分片）。

设计约束：
- 轨迹是元数据，不是第二份聊天记录：工具入参/结果只存摘要（默认 200 字）并脱敏；
- 不拖慢主链路：内存里收齐一轮后一次性追加；写失败只记 warning，绝不抛出；
- 无痕优先：incognito=true 时只落计时/用量/状态/数值，不落 query、工具入参出参、RAG 命中内容；
- 可关联：trace_id 写回 assistant 消息的 traceId，用户 seq / 助手 seq 都在 trace 里。
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import settings

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_WRITE_LOCK = threading.Lock()

# 敏感/凭据类文本脱敏（兼容中文无空格贴连的手机号与身份证号）
_SECRET_PATTERNS = [
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), "Bearer ***"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{10,}(?:\.[A-Za-z0-9_\-]+)*"), "***"),
    (re.compile(r"(?<!\d)\d{17}[\dXx](?![\dA-Za-z])"), "******************"),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "1**********"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***@***"),
]


def new_trace_id() -> str:
    """生成 tr_<yyyyMMddHHMMSS>_<4hex> 形式的 trace_id。"""
    return f"tr_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(2)}"


def mask_text(text: Any, max_chars: int | None = None) -> str:
    """截断 + 脱敏（换行压成空格，替换密钥/手机号/邮箱/身份证）。"""
    limit = max_chars if max_chars is not None else settings.trace_max_preview_chars
    raw = "" if text is None else str(text)
    clean = raw.replace("\r", " ").replace("\n", " ").strip()
    for pattern, repl in _SECRET_PATTERNS:
        clean = pattern.sub(repl, clean)
    if len(clean) > limit:
        clean = clean[:limit] + "…"
    return clean


def mask_payload(value: Any, max_chars: int | None = None) -> Any:
    """递归脱敏工具入参（保持结构，字符串截断）。"""
    if isinstance(value, str):
        return mask_text(value, max_chars)
    if isinstance(value, dict):
        return {str(k): mask_payload(v, max_chars) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_payload(v, max_chars) for v in value[:20]]
    return value


def _short_usage(usage: dict[str, Any] | None) -> dict[str, int]:
    usage = usage or {}
    return {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


class TraceCollector:
    """收集单轮对话的步骤、RAG、Hook 与票据元数据。"""

    def __init__(
        self,
        *,
        trace_id: str | None = None,
        user_id: int,
        conv_id: str,
        model: str,
        incognito: bool = False,
        user_seq: int | None = None,
    ) -> None:
        self.trace_id = trace_id or new_trace_id()
        self.created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self.user_id = int(user_id)
        self.conv_id = str(conv_id)
        self.model = model
        self.incognito = bool(incognito)
        self.user_seq = user_seq
        self.assistant_seq: int | None = None
        self.status = "completed"
        self.elapsed_ms = 0
        self.ttft_ms: int | None = None
        self.route: dict[str, Any] = {}
        self.context: dict[str, Any] = {}
        self.steps: list[dict[str, Any]] = []
        self.rag: list[dict[str, Any]] = []
        self.tickets: list[dict[str, Any]] = []
        self._started = time.perf_counter()

    # ---------- 采集 ----------
    def set_route(
        self,
        *,
        strategy: str,
        reason: str,
        tools: list[str] | None = None,
        shop_mounted: bool = False,
    ) -> None:
        tools = list(tools or [])
        self.route = {
            "strategy": strategy,
            "reason": reason,
            "tools_count": len(tools),
            "tools": tools,
            "shop_mounted": bool(shop_mounted),
        }

    def set_context(
        self,
        *,
        history_msgs: int | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
    ) -> None:
        self.context = {
            "history_msgs": history_msgs,
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
            "total_tokens": int(total_tokens or 0),
        }

    def record_rag(self, query: str, rag_result: dict[str, Any], *, latency_ms: float | None = None) -> None:
        """记录一次 search_knowledge 调用（无痕时去掉 query 与命中内容）。"""
        if not isinstance(rag_result, dict):
            return
        hits_src = rag_result.get("hits") or rag_result.get("chunks") or []
        hits = [
            {
                "rank": int(h.get("rank") or i),
                "ref": h.get("chunkId"),
                "score": h.get("score"),
                "vec_sim": h.get("vecSim"),
                "kw_score": h.get("kwScore"),
                "rerank_score": h.get("rerankScore"),
            }
            for i, h in enumerate(hits_src[:5], start=1)
            if isinstance(h, dict)
        ]
        max_score = hits[0].get("score") if hits else None
        entry: dict[str, Any] = {
            "query": None if self.incognito else mask_text(query, 120),
            "mode": rag_result.get("mode"),
            "backend": rag_result.get("backend"),
            "index_version": rag_result.get("indexVersion"),
            "degraded_mode": rag_result.get("degradedMode"),
            "latency_ms": round(float(latency_ms or 0.0), 2),
            "stage_ms": rag_result.get("stageMs") or rag_result.get("stage_ms"),
            "should_refuse": bool(rag_result.get("shouldRefuse")),
            "confidence": rag_result.get("confidence"),
            "confidence_basis": rag_result.get("confidenceBasis"),
            "threshold": rag_result.get("threshold"),
            "threshold_mode": rag_result.get("thresholdMode") or "absolute",
            "max_score": None if self.incognito else max_score,
            "refuse_reason": rag_result.get("refuseReason"),
            "rerank_reason": rag_result.get("rerankReason"),
            "hits": [] if self.incognito else hits,
        }
        self.rag.append(entry)

    def record_step(
        self,
        *,
        llm_ms: int,
        finish: str,
        usage: dict[str, Any] | None = None,
        tool: dict[str, Any] | None = None,
        hook: dict[str, Any] | None = None,
        step_ttft_ms: int | None = None,
    ) -> dict[str, Any]:
        step = {
            "idx": len(self.steps),
            "llm_ms": int(llm_ms),
            "ttft_ms": step_ttft_ms,
            "finish": finish,
            "usage": _short_usage(usage),
            "tool": tool,
            "hook": hook,
        }
        self.steps.append(step)
        return step

    def record_ticket(self, ticket_id: str, action: str | None = None) -> None:
        self.tickets.append(
            {
                "ticket_id": ticket_id,
                "action": action,
                "status_at_write": "pending",
            }
        )

    # ---------- 输出 ----------
    def to_dict(self) -> dict[str, Any]:
        self.set_context(
            history_msgs=self.context.get("history_msgs"),
            prompt_tokens=self.context.get("prompt_tokens", 0),
            completion_tokens=self.context.get("completion_tokens", 0),
            total_tokens=self.context.get("total_tokens", 0),
        )
        return {
            "schema_ver": SCHEMA_VERSION,
            "trace_id": self.trace_id,
            "created_at": self.created_at,
            "user_id": self.user_id,
            "conv_id": self.conv_id,
            "user_seq": self.user_seq,
            "assistant_seq": self.assistant_seq,
            "incognito": self.incognito,
            "model": self.model,
            "status": self.status,
            "elapsed_ms": int(self.elapsed_ms),
            "ttft_ms": self.ttft_ms,
            "route": self.route,
            "context": self.context,
            "steps": self.steps,
            "rag": self.rag,
            "tickets": self.tickets,
        }


def traces_dir() -> Path:
    return settings.trace_log_path


def _emit_trace_stdout(line: str) -> None:
    """将脱敏后的 Trace v1 单行 JSON 写至 stdout（供容器日志采集器收集，绝不写进核心 MySQL）。"""
    with _WRITE_LOCK:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def write_trace(payload: dict[str, Any]) -> Path | str | None:
    """按 TRACE_SINK（stdout | file | both）输出结构化 Trace JSON；任何失败只记 warning，不影响主链路。"""
    if not settings.trace_enabled:
        return None
    sink = (settings.trace_sink or "stdout").strip().lower()
    if sink not in ("stdout", "file", "both"):
        sink = "stdout"

    try:
        line = json.dumps(payload, ensure_ascii=False, default=str)
    except Exception as exc:  # noqa: BLE001
        logger.warning("trace 序列化失败（不影响主链路）：%s", exc)
        return None

    result: Path | str | None = None
    if sink in ("stdout", "both"):
        try:
            _emit_trace_stdout(line)
            result = "stdout"
        except Exception as exc:  # noqa: BLE001
            logger.warning("trace stdout 写入失败（不影响主链路）：%s", exc)

    if sink in ("file", "both"):
        try:
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            target_dir = traces_dir()
            target_dir.mkdir(parents=True, exist_ok=True)
            path = target_dir / f"{day}.jsonl"
            with _WRITE_LOCK:
                with open(path, "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(line + "\n")
            result = path
        except Exception as exc:  # noqa: BLE001 - 写入失败绝不影响对话
            logger.warning("trace 文件写入失败（不影响主链路）：%s", exc)

    return result


def export_trace(collector: TraceCollector) -> Path | str | None:
    return write_trace(collector.to_dict())
