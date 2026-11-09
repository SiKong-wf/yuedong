"""长期记忆的 canonical_key 解析。

模型只负责提出自由命名的 memory_key；系统通过别名表把它映射到统一身份：
- 命中别名：profile.name 这类 canonical_key
- 未命中：回退为 "<type>.<normalized_key>"，并标记 fallback

canonical_key 用于唯一约束、update 和 forget；memory_key 继续保留用于展示与审计。
"""

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import MemoryKeyAlias

# 别名允许中文：保留 Unicode 字母/数字/下划线
_ALIAS_SEP = re.compile(r"[^\w]+", re.UNICODE)
_ASCII_SEP = re.compile(r"[^a-z0-9_]+")
_UNDERSCORE = re.compile(r"_+")


def normalize_alias(raw: str) -> str:
    """别名查表用的归一化：小写、标点转下划线、保留中文。"""
    value = (raw or "").strip().lower()
    value = _ALIAS_SEP.sub("_", value)
    return _UNDERSCORE.sub("_", value).strip("_")


def normalize_key_ascii(raw: str) -> str:
    """canonical 回退用的 ASCII 归一化；非法字符全部转下划线。"""
    value = (raw or "").strip().lower()
    value = _ASCII_SEP.sub("_", value)
    value = _UNDERSCORE.sub("_", value).strip("_")
    if not value:
        value = "unknown"
    if value[0].isdigit():
        value = f"k_{value}"
    return value[:100]


def fallback_canonical_key(memory_type: str, raw_key: str) -> str:
    """没有别名时使用的回退身份，例如 goal.marathon_sub3。"""
    return f"{(memory_type or 'unknown').strip().lower()}.{normalize_key_ascii(raw_key)}"


async def find_alias_canonical(session: AsyncSession, raw_key: str) -> str | None:
    """按别名查 canonical_key；不存在返回 None。"""
    alias = normalize_alias(raw_key)
    if not alias:
        return None
    row = await session.scalar(
        select(MemoryKeyAlias).where(
            MemoryKeyAlias.alias == alias,
            MemoryKeyAlias.status == "active",
        )
    )
    return row.canonical_key if row is not None else None


async def resolve_canonical_key(
        session: AsyncSession,
        memory_type: str,
        raw_key: str,
) -> tuple[str, str]:
    """返回 (canonical_key, source)。

    source:
    - canonical：模型直接给了带类型前缀的 canonical_key
    - alias：命中别名表
    - fallback：没有别名，按 type + 归一化 key 生成
    """
    raw = (raw_key or "").strip()
    prefix = f"{(memory_type or '').strip().lower()}."
    if raw.lower().startswith(prefix):
        return raw.lower(), "canonical"

    canonical = await find_alias_canonical(session, raw)
    if canonical is not None:
        return canonical, "alias"
    return fallback_canonical_key(memory_type, raw), "fallback"
