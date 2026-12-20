"""yuedong-ops-mcp 脱敏模块（按 docs/sql/yuedong-schema.sql 实际列与密钥口径）。

敏感列清单（基于 yd_user 实列，无臆造 phone/email/openid）：
- yd_user: username / nickname / avatar（password 禁止 SELECT，出现则整段替换为 ***）
- 交易明细字段: order_no / request_id（只出聚合，不漏明细标识）
- 凭据文本: DEEPSEEK_API_KEY / Bearer token / JWT / 手机号 / 邮箱 / 身份证号
"""

from __future__ import annotations

import os
import re
from typing import Any

# 按键名脱敏（大小写不敏感、兼容 camelCase 与 snake_case）
_SENSITIVE_KEYS = frozenset({
    "username",
    "nickname",
    "avatar",
    "password",
    "order_no",
    "orderno",
    "request_id",
    "requestid",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "deepseek_api_key",
    "yuedong_ro_password",
})

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("bearer_token", re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), "Bearer ***"),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_\-]{10,}(?:\.[A-Za-z0-9_\-]+)*"), "***"),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), "sk-***"),
    ("phone", re.compile(r"\b1[3-9]\d{9}\b"), "1**********"),
    ("id_card", re.compile(r"\b\d{17}[\dXx]\b"), "******************"),
    ("email", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "***@***"),
)


def _runtime_secrets() -> list[str]:
    secrets_list: list[str] = []
    for env_name in ("DEEPSEEK_API_KEY", "YUEDONG_RO_PASSWORD", "GATEWAY_TOKEN"):
        val = (os.environ.get(env_name) or "").strip()
        if len(val) >= 6:
            secrets_list.append(val)
    return secrets_list


def mask_str(text: Any, *, max_chars: int | None = None, masked_out: set[str] | None = None) -> str:
    """对字符串做密钥/凭据脱敏与可选截断。"""
    clean = "" if text is None else str(text)
    for sec in _runtime_secrets():
        if sec in clean:
            clean = clean.replace(sec, "***")
            if masked_out is not None:
                masked_out.add("env_secret")
    for label, pattern, repl in _SECRET_PATTERNS:
        replaced, count = pattern.subn(repl, clean)
        if count > 0:
            clean = replaced
            if masked_out is not None:
                masked_out.add(label)
    if max_chars is not None and len(clean) > max_chars:
        clean = clean[:max_chars] + "…"
    return clean


def mask_data(value: Any, *, max_str_chars: int | None = None) -> tuple[Any, list[str]]:
    """递归脱敏字典/列表/字符串，返回 `(脱敏后数据, 被脱敏字段列表)`。"""
    masked_fields: set[str] = set()

    def _walk(node: Any, depth: int) -> Any:
        if depth > 12:
            return "[truncated]"
        if isinstance(node, str):
            return mask_str(node, max_chars=max_str_chars, masked_out=masked_fields)
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for k, v in node.items():
                key_str = str(k)
                norm = key_str.lower()
                if norm in _SENSITIVE_KEYS:
                    masked_fields.add(key_str)
                    out[key_str] = "***"
                else:
                    out[key_str] = _walk(v, depth + 1)
            return out
        if isinstance(node, (list, tuple)):
            return [_walk(item, depth + 1) for item in node]
        return node

    sanitized = _walk(value, 0)
    return sanitized, sorted(masked_fields)


__all__ = ["mask_str", "mask_data"]
