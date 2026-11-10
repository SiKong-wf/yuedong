"""L1 上下文构建：把长期记忆、会话摘要和最近消息拼成发给 LLM 的 history。

在架构中的角色：上下文预算的唯一出口。优先级为 长期记忆 > 会话摘要 > 最近消息，
最后按字符预算从最旧的消息开始裁剪，保证不超模型窗口。

被谁调用：services/memory/api_chat.py 的 prepare 步骤（每轮对话开始前由 Memory Service 构建）。
依赖：memory_repository（向量召回）、repository.MessageRepository、embeddings。
"""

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
        recent_limit: int | None = None,
) -> list[dict[str, Any]]:
    """拼装 L1 工作记忆：长期记忆 + 会话摘要 + 最近消息。

    有摘要时只取 covered_until_seq 之后的消息，避免重复喂入已被压缩的内容；
    没有摘要时退化为最近 N 条消息。recent_limit 可覆盖默认条数（内部裁剪到 1..50），
    不传时沿用摘要分支 20 条 / 无摘要分支 chat_recent_messages。最后按
    chat_max_context_chars 裁剪最旧消息。
    """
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
            limit=max(1, min(recent_limit or 20, 50)),
        )
    else:
        messages = await MessageRepository.recent(
            session,
            user_id,
            conversation_id,
            limit=max(1, min(recent_limit or settings.chat_recent_messages, 50)),
        )

    prefix: list[dict[str, Any]] = []
    # 记忆块放在最前面，模型更容易把它当作背景约束而不是对话内容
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

    # 只裁最近消息、不动记忆/摘要，且至少保留最后两条（一问一答）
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
    """按当前输入召回长期记忆并格式化为 system 文本，失败时静默降级。"""
    # 空输入没有召回语义，直接跳过 embedding 与 HNSW 检索，避免无谓的 CPU 与数据库开销
    if not current_message.strip():
        return None
    try:
        # 向量化是 CPU 密集的同步调用，放到线程池避免阻塞事件循环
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

    # 双阈值过滤：距离过远（语义不相关）或置信度过低（可能过时/抽取不可靠）都不注入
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
    # 记忆块本身也限长，避免挤占对话消息的预算
    return "\n".join(lines)[:2000]


def _summary_block(summary: ConversationSummary | None) -> str | None:
    """把摘要 JSON 渲染成 system 文本，并标注覆盖到的消息序号。"""
    if summary is None:
        return None
    text = json.dumps(summary.summary_json, ensure_ascii=False)
    if not text:
        return None
    return (
        f"以下是本会话较早内容的摘要（覆盖到第 {summary.covered_until_seq} 条消息）：\n"
        + text[:2500]
    )
