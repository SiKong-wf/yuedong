import asyncio
import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..embeddings import FastEmbedEmbeddingFunction
from .memory_repository import MemoryRepository
from .models import ConversationSummary
from .repository import MessageRepository

logger = logging.getLogger(__name__)

_embedder = FastEmbedEmbeddingFunction()


async def build_context(
        session: AsyncSession,
        user_id: int,
        conversation_id: str,
        current_message: str,
) -> list[dict[str, Any]]:
    """拼装 L1 工作记忆：长期记忆 + 会话摘要 + 最近消息。"""
    latest_summary = await session.scalar(
        select(ConversationSummary)
        .where(
            ConversationSummary.conversation_id == conversation_id,
            ConversationSummary.user_id == user_id,
        )
        .order_by(ConversationSummary.version.desc())
        .limit(1)
    )

    if latest_summary is not None:
        messages = await MessageRepository.after_seq(
            session,
            user_id,
            conversation_id,
            latest_summary.covered_until_seq,
            limit=20,
        )
    else:
        messages = await MessageRepository.recent(
            session,
            user_id,
            conversation_id,
            limit=settings.chat_recent_messages,
        )

    prefix: list[dict[str, Any]] = []
    memory_block = await _memory_block(session, user_id, current_message)
    if memory_block:
        prefix.append({"role": "system", "content": memory_block})
    summary_block = _summary_block(latest_summary)
    if summary_block:
        prefix.append({"role": "system", "content": summary_block})

    recent = [
        {"role": message.role, "content": message.content}
        for message in messages
        if message.content and message.role in ("user", "assistant")
    ]

    budget = settings.chat_max_context_chars
    total = sum(len(item["content"]) for item in prefix + recent)
    while total > budget and len(recent) > 2:
        dropped = recent.pop(0)
        total -= len(dropped["content"])

    return prefix + recent


async def _memory_block(
        session: AsyncSession,
        user_id: int,
        current_message: str,
) -> str | None:
    try:
        query_vector = (await asyncio.to_thread(_embedder.embed_query, [current_message]))[0]
        rows = await MemoryRepository.search(
            session,
            user_id,
            query_vector,
            top_k=settings.memory_top_k,
            ef_search=40,
        )
    except Exception as exc:
        logger.warning("长期记忆检索失败：%s", exc)
        return None

    items = [
        item for item in rows
        if item["distance"] <= settings.memory_max_distance
        and item["confidence"] >= settings.memory_min_confidence
    ]
    if not items:
        return None

    lines = ["以下是系统检索到的用户历史记忆（可能不完整或过期，以用户当前说法为准）："]
    for item in items:
        date = str(item.get("valid_from") or "")[:10]
        lines.append(f"- [{date}][{item['memory_type']}] {item['value']}")
    return "\n".join(lines)[:2000]


def _summary_block(summary: ConversationSummary | None) -> str | None:
    if summary is None:
        return None
    text = json.dumps(summary.summary_json, ensure_ascii=False)
    if not text:
        return None
    return (
        f"以下是本会话较早内容的摘要（覆盖到第 {summary.covered_until_seq} 条消息）：\n"
        + text[:2500]
    )
