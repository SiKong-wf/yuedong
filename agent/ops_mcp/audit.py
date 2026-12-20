"""yuedong-ops-mcp 全量调用审计日志（append-only JSONL）。

位置：{DATA_DIR}/ops_audit/audit.jsonl
原则：每次工具调用均记录工具名、级别、脱敏后参数摘要、成功/错误码、耗时；写失败只记 warning。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings

from .masking import mask_data

logger = logging.getLogger(__name__)
_AUDIT_LOCK = threading.Lock()


def audit_log_path() -> Path:
    return settings.data_path / "ops_audit" / "audit.jsonl"


def write_audit(
    *,
    tool: str,
    level: str,
    args: dict[str, Any],
    ok: bool,
    error_code: str | None = None,
    elapsed_ms: int = 0,
    summary: str = "",
) -> Path | None:
    """追加一条脱敏后的工具调用审计记录。"""
    try:
        masked_args, masked_fields = mask_data(args, max_str_chars=160)
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "tool": tool,
            "level": level,
            "args": masked_args,
            "masked_arg_fields": masked_fields,
            "ok": bool(ok),
            "error_code": error_code,
            "elapsed_ms": int(elapsed_ms),
            "summary": summary[:200],
        }
        path = audit_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with _AUDIT_LOCK:
            with open(path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
        return path
    except Exception as exc:  # noqa: BLE001 - 审计落盘异常不影响工具返回
        logger.warning("ops_mcp 审计日志写入失败：%s", exc)
        return None


def audited_call(tool: str, level: str, args: dict[str, Any], fn) -> dict[str, Any]:
    """统一包装工具函数：计时并写入审计记录。"""
    started = time.perf_counter()
    res = fn()
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    is_ok = bool(isinstance(res, dict) and res.get("ok"))
    err_code = None if is_ok else (res.get("error_code") if isinstance(res, dict) else "UNKNOWN")
    summary = str(res.get("hint") or res.get("message") or "") if isinstance(res, dict) else ""
    write_audit(
        tool=tool,
        level=level,
        args=args,
        ok=is_ok,
        error_code=err_code,
        elapsed_ms=elapsed_ms,
        summary=summary,
    )
    return res


__all__ = ["audit_log_path", "write_audit", "audited_call"]
