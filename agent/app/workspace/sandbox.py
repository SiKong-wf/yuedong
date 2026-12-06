"""用户沙箱硬隔离、并发锁与原子文件读写。

四层隔离中的两层硬底座：
1. 用户沙箱硬隔离：所有路径限定在 data_path/users/{user_id}/ 之下，防路径穿越；
2. 并发与原子写隔离：
   - 生成锁按 (user_id, conv_id) 加：同用户多窗口并发聊天互不阻塞，仅同会话防连点；
   - 文件写锁按 user_id 加：写共享 Markdown/JSON 采用 .tmp -> os.replace 原子替换。
"""

import asyncio
import json
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

import yaml

from ..config import settings

SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
CONV_ID_PATTERN = re.compile(r"^[a-f0-9]{12,36}$")

_user_locks: dict[int, asyncio.Lock] = {}
_conv_busy: set[tuple[int, str]] = set()


class SandboxViolation(ValueError):
    """非法标识或越界路径访问。"""


class ConversationBusyError(RuntimeError):
    """同一会话已有进行中的流式生成。"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utcnow_iso() -> str:
    return utcnow().isoformat().replace("+00:00", "Z")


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


def user_root(user_id: int) -> Path:
    if not isinstance(user_id, int) or user_id <= 0:
        raise SandboxViolation(f"非法的用户 ID：{user_id!r}")
    root = (settings.data_path / "users" / str(user_id)).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_join(user_id: int, *parts: str) -> Path:
    """在用户沙箱内安全拼接路径，任何越界（如 ../）直接抛出 SandboxViolation。"""
    root = user_root(user_id)
    target = (root.joinpath(*parts)).resolve()
    if not target.is_relative_to(root):
        raise SandboxViolation(f"检测到越界路径访问：{parts}")
    return target


def user_lock(user_id: int) -> asyncio.Lock:
    lock = _user_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_locks[user_id] = lock
    return lock


@asynccontextmanager
async def conversation_generation_guard(user_id: int, conv_id: str) -> AsyncIterator[None]:
    """单会话生成锁：同一会话防并发写乱，不同会话互不阻塞。"""
    key = (user_id, conv_id)
    if key in _conv_busy:
        raise ConversationBusyError(f"会话 {conv_id} 正在生成回复，请稍后再试")
    _conv_busy.add(key)
    try:
        yield
    finally:
        _conv_busy.discard(key)


def atomic_write_text(path: Path, content: str) -> None:
    """写入临时文件并原子替换目标文件，防止并发或崩溃导致残文。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    atomic_write_text(path, text)


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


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
