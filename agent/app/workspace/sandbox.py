"""标识校验、分布式单会话生成锁（Redis NX EX 200 + Fail-Open）与 Markdown frontmatter 工具。"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator

import yaml

from ..db.redis_client import acquire_gen_lock, release_gen_lock

SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
CONV_ID_PATTERN = re.compile(r"^[a-f0-9]{12,36}$")

# 仅在 Redis 故障触发 Fail-Open 时作为进程内兜底防连点
_conv_busy_local: set[tuple[int, str]] = set()


class SandboxViolation(ValueError):
    """非法标识或越权访问。"""


class ConversationBusyError(RuntimeError):
    """同一会话已有进行中的流式生成。"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utcnow_iso() -> str:
    return utcnow().isoformat().replace("+00:00", "Z")


def validate_user_id(user_id: int) -> int:
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise SandboxViolation(f"非法的用户 ID：{user_id!r}")
    return user_id


def validate_slug(slug: str) -> str:
    cleaned = (slug or "").strip().lower()
    if not SLUG_PATTERN.match(cleaned):
        raise SandboxViolation(f"非法的笔记标识 slug：{slug!r}")
    return cleaned


def validate_conv_id(conv_id: str) -> str:
    cleaned = (conv_id or "").strip().lower()
    if not CONV_ID_PATTERN.match(cleaned):
        raise SandboxViolation(f"非法的会话 ID：{conv_id!r}")
    return cleaned


@asynccontextmanager
async def conversation_generation_guard(
    user_id: int,
    conv_id: str,
    ttl: int | None = None,
) -> AsyncIterator[None]:
    """跨实例单会话生成锁：Redis `gen:{uid}:{cid}` (NX EX 200 + Lua 验值删锁)。

    - 同会话防并发写乱，不同会话互不阻塞；
    - 默认 TTL 200s（对应单轮对话 180s 硬总超时 + 20s 善后缓冲）；
    - Redis 不可用时 Fail-Open（降级到本进程 `_conv_busy_local` 防连点，绝不阻断前台聊天）。
    """
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    acquired, token, redis_ok = await acquire_gen_lock(uid, cid, ttl=ttl)
    if redis_ok:
        if not acquired:
            raise ConversationBusyError(f"会话 {cid} 正在生成回复，请稍后再试")
        try:
            yield
        finally:
            await release_gen_lock(uid, cid, token)
        return

    # Redis Fail-Open：回退本进程防重入，不中断前台服务
    key = (uid, cid)
    if key in _conv_busy_local:
        raise ConversationBusyError(f"会话 {cid} 正在生成回复，请稍后再试")
    _conv_busy_local.add(key)
    try:
        yield
    finally:
        _conv_busy_local.discard(key)


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """解析 Markdown 顶部 YAML frontmatter，返回 (meta, body)。"""
    raw = (text or "").lstrip("\ufeff")
    if not raw.startswith("---"):
        return {}, raw.strip()
    lines = raw.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, raw.strip()
    yaml_text = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :]).strip()
    try:
        meta = yaml.safe_load(yaml_text)
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), body


def render_frontmatter(meta: dict[str, Any], body: str) -> str:
    """将元数据与正文拼成标准 Markdown + YAML frontmatter。"""
    dumped = yaml.safe_dump(
        meta,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    clean_body = (body or "").strip()
    if clean_body:
        return f"---\n{dumped}\n---\n\n{clean_body}\n"
    return f"---\n{dumped}\n---\n"
