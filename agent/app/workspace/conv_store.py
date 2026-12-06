"""会话级隔离存储：conversations/index.json + conversations/{conv_id}.jsonl。

特性：
- 第 2 层隔离：一会话一 JSONL 文件，跨会话聊天记录完全互不串台；
- 第 4 层隔离：每个会话自带 incognito（无痕开关），开启后不读不写个人档案；
- 删除会话只删该会话文件与索引，绝不影响 HEALTH.md / PLAN.md / notes/。
"""

import json
import uuid
from pathlib import Path
from typing import Any

from .sandbox import (
    atomic_write_json,
    read_json,
    safe_join,
    user_lock,
    utcnow_iso,
    validate_conv_id,
)


def _convs_dir(user_id: int) -> Path:
    path = safe_join(user_id, "conversations")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _index_path(user_id: int) -> Path:
    return _convs_dir(user_id) / "index.json"


def _jsonl_path(user_id: int, conv_id: str) -> Path:
    clean_id = validate_conv_id(conv_id)
    return safe_join(user_id, "conversations", f"{clean_id}.jsonl")


def _load_index(user_id: int) -> list[dict[str, Any]]:
    rows = read_json(_index_path(user_id), [])
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _save_index(user_id: int, rows: list[dict[str, Any]]) -> None:
    rows.sort(key=lambda r: str(r.get("lastMessageAt") or r.get("createdAt") or ""), reverse=True)
    atomic_write_json(_index_path(user_id), rows)


def list_conversations(user_id: int, limit: int = 50) -> list[dict[str, Any]]:
    rows = _load_index(user_id)
    rows.sort(key=lambda r: str(r.get("lastMessageAt") or r.get("createdAt") or ""), reverse=True)
    return rows[: max(1, min(limit, 100))]


def get_conversation(user_id: int, conv_id: str) -> dict[str, Any] | None:
    clean_id = validate_conv_id(conv_id)
    for row in _load_index(user_id):
        if row.get("id") == clean_id:
            return dict(row)
    return None


async def create_conversation(
    user_id: int,
    *,
    title: str = "新对话",
    incognito: bool = False,
) -> dict[str, Any]:
    now = utcnow_iso()
    conv = {
        "id": uuid.uuid4().hex,
        "title": (title or "新对话").strip()[:60] or "新对话",
        "incognito": bool(incognito),
        "messageCount": 0,
        "lastSeq": 0,
        "compactSummary": "",
        "compactUntilSeq": 0,
        "lastMessageAt": now,
        "createdAt": now,
    }
    async with user_lock(user_id):
        rows = _load_index(user_id)
        rows.insert(0, conv)
        _save_index(user_id, rows)
    return conv


async def rename_conversation(user_id: int, conv_id: str, title: str) -> dict[str, Any] | None:
    clean_id = validate_conv_id(conv_id)
    clean_title = (title or "").strip()[:60] or "新对话"
    async with user_lock(user_id):
        rows = _load_index(user_id)
        for row in rows:
            if row.get("id") == clean_id:
                row["title"] = clean_title
                _save_index(user_id, rows)
                return dict(row)
    return None


async def set_incognito(user_id: int, conv_id: str, incognito: bool) -> dict[str, Any] | None:
    clean_id = validate_conv_id(conv_id)
    async with user_lock(user_id):
        rows = _load_index(user_id)
        for row in rows:
            if row.get("id") == clean_id:
                row["incognito"] = bool(incognito)
                _save_index(user_id, rows)
                return dict(row)
    return None


async def delete_conversation(user_id: int, conv_id: str) -> bool:
    clean_id = validate_conv_id(conv_id)
    async with user_lock(user_id):
        rows = _load_index(user_id)
        new_rows = [r for r in rows if r.get("id") != clean_id]
        if len(new_rows) == len(rows):
            return False
        _save_index(user_id, new_rows)
        path = _jsonl_path(user_id, clean_id)
        if path.exists():
            path.unlink()
        feedback = _feedback_path(user_id, clean_id)
        if feedback.exists():
            feedback.unlink()
        stage1 = safe_join(user_id, "_stage1", f"{clean_id}.json")
        if stage1.exists():
            stage1.unlink()
        return True


def list_messages(
    user_id: int,
    conv_id: str,
    *,
    after_seq: int = 0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """按 seq 升序读取单会话消息。"""
    path = _jsonl_path(user_id, conv_id)
    if not path.exists():
        return []
    items: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if int(obj.get("seq") or 0) > after_seq:
                items.append(obj)
    return items[-max(1, min(limit, 500)) :]


async def append_message(
    user_id: int,
    conv_id: str,
    *,
    role: str,
    content: str,
    status: str = "completed",
    steps: list[dict[str, Any]] | None = None,
    notices: list[dict[str, Any]] | None = None,
    action_cards: list[dict[str, Any]] | None = None,
    client_message_id: str | None = None,
    elapsed_ms: int | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """向单会话 JSONL 追加消息，并更新 index.json 计数与活跃时间。

    elapsed_ms：仅 assistant 消息使用，记录本轮从用户提问到回答落盘的端到端耗时，
    供前端展示「已完成 5m47s」这类状态行。
    usage：仅 assistant 消息使用，记录本轮 token 消耗。
    """
    clean_id = validate_conv_id(conv_id)
    now = utcnow_iso()
    async with user_lock(user_id):
        rows = _load_index(user_id)
        target: dict[str, Any] | None = None
        for row in rows:
            if row.get("id") == clean_id:
                target = row
                break
        if target is None:
            raise KeyError(f"会话不存在：{clean_id}")

        next_seq = int(target.get("lastSeq") or 0) + 1
        msg = {
            "id": next_seq,
            "seq": next_seq,
            "role": role,
            "content": content,
            "status": status,
            "steps": steps or [],
            "notices": notices or [],
            "actionCards": action_cards or [],
            "clientMessageId": client_message_id,
            "elapsedMs": int(elapsed_ms) if elapsed_ms is not None else None,
            "usage": usage or None,
            "createdAt": now,
        }

        path = _jsonl_path(user_id, clean_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(msg, ensure_ascii=False) + "\n")

        target["lastSeq"] = next_seq
        target["messageCount"] = int(target.get("messageCount") or 0) + 1
        target["lastMessageAt"] = now
        if role == "user" and target.get("title") in ("新对话", "") and content.strip():
            target["title"] = " ".join(content.strip().split())[:28]
        _save_index(user_id, rows)
        return msg


async def update_compaction(user_id: int, conv_id: str, summary: str, until_seq: int) -> None:
    """保存会话内 /compact 滚动折叠摘要（仅在超上下文预算时触发，保护 Prefix Cache）。"""
    clean_id = validate_conv_id(conv_id)
    async with user_lock(user_id):
        rows = _load_index(user_id)
        for row in rows:
            if row.get("id") == clean_id:
                row["compactSummary"] = (summary or "").strip()[:2400]
                row["compactUntilSeq"] = int(until_seq)
                _save_index(user_id, rows)
                return


# ---------------------------------------------------------------------------
# 消息反馈（点赞 / 踩）
# ---------------------------------------------------------------------------
# 反馈单独存一份 {conv_id}.feedback.json：{seq: "up" | "down"}。
# 不回写 JSONL 主文件，避免为了改一个标记而重写整段会话历史。

FEEDBACK_VALUES = ("up", "down")


def _feedback_path(user_id: int, conv_id: str) -> Path:
    clean_id = validate_conv_id(conv_id)
    return safe_join(user_id, "conversations", f"{clean_id}.feedback.json")


def get_feedback_map(user_id: int, conv_id: str) -> dict[str, str]:
    """读取整段会话的反馈映射 {seq(str): rating}。"""
    data = read_json(_feedback_path(user_id, conv_id), {})
    if not isinstance(data, dict):
        return {}
    return {
        str(key): str(value)
        for key, value in data.items()
        if str(value) in FEEDBACK_VALUES
    }


async def set_message_feedback(
    user_id: int,
    conv_id: str,
    seq: int,
    rating: str | None,
) -> dict[str, str]:
    """给某条 assistant 消息打赞或踩；rating 传 None 表示取消反馈。

    返回更新后的完整映射，便于前端直接对齐状态。
    """
    clean_id = validate_conv_id(conv_id)
    if rating is not None and rating not in FEEDBACK_VALUES:
        raise ValueError(f"非法的反馈类型：{rating!r}")

    async with user_lock(user_id):
        # 只允许对真实存在的 assistant 消息打反馈，防止写入脏数据
        exists = any(
            int(item.get("seq") or 0) == int(seq) and item.get("role") == "assistant"
            for item in list_messages(user_id, clean_id, limit=500)
        )
        if not exists:
            raise KeyError(f"消息不存在或不支持反馈：seq={seq}")

        current = get_feedback_map(user_id, clean_id)
        key = str(int(seq))
        if rating is None:
            current.pop(key, None)
        else:
            current[key] = rating
        atomic_write_json(_feedback_path(user_id, clean_id), current)
        return current
