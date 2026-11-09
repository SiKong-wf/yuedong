"""会话删除后的正文清理。

触发条件：只有 `DELETE /agent/conversations/{id}` 投递的归档任务会携带
`purge_after_archive=true`。空闲归档、手动归档不带这个标记，因此只归档、不清理。

清理范围：
- agent_memory_decision：这段会话的记忆抽取审计
- agent_conversation_summary：这段会话的摘要版本
- agent_message：这段会话的消息
- agent_job：这段会话的任务（包括当前归档任务，worker 后续标记完成会变成空更新）
- agent_conversation：会话主记录

明确保留：
- agent_archive：归档元数据，以及对象存储里的 messages.jsonl.gz / manifest.json
- agent_memory / agent_memory_history：用户级长期记忆，不随单段会话删除

清理必须在归档成功之后执行；调用方负责保证顺序，本模块只做数据库删除。
"""

import logging
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    AgentJob,
    Conversation,
    ConversationSummary,
    MemoryDecision,
    Message,
)

logger = logging.getLogger(__name__)

# 归档任务 payload 中的标记：true 表示归档成功后清理会话正文
PURGE_AFTER_ARCHIVE_KEY = "purge_after_archive"


async def purge_conversation_body(
        session: AsyncSession,
        user_id: int,
        conversation_id: str,
) -> dict[str, int]:
    """删除一段会话的正文数据，返回各表删除行数。

    所有删除在同一个事务里完成；任何一步失败都会回滚，任务重试时可以安全重跑。
    当前归档任务也会被删除，worker 随后标记完成时是空更新，不会报错。
    长期记忆不在这里删除。
    """
    counts: dict[str, int] = {}

    result = await session.execute(
        delete(MemoryDecision).where(
            MemoryDecision.conversation_id == conversation_id,
            MemoryDecision.user_id == user_id,
        )
    )
    counts["memory_decisions"] = result.rowcount or 0

    result = await session.execute(
        delete(ConversationSummary).where(
            ConversationSummary.conversation_id == conversation_id,
            ConversationSummary.user_id == user_id,
        )
    )
    counts["summaries"] = result.rowcount or 0

    result = await session.execute(
        delete(Message).where(
            Message.conversation_id == conversation_id,
            Message.user_id == user_id,
        )
    )
    counts["messages"] = result.rowcount or 0

    result = await session.execute(
        delete(AgentJob).where(
            AgentJob.conversation_id == conversation_id,
            AgentJob.user_id == user_id,
        )
    )
    counts["jobs"] = result.rowcount or 0

    result = await session.execute(
        delete(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    counts["conversation"] = result.rowcount or 0

    await session.commit()
    logger.info(
        "purged conversation=%s user=%s counts=%s",
        conversation_id,
        user_id,
        counts,
    )
    return counts


def is_purge_after_archive(payload: Any) -> bool:
    """判断归档任务是否由“删除会话”触发；只认明确的 true。"""
    return isinstance(payload, dict) and payload.get(PURGE_AFTER_ARCHIVE_KEY) is True
