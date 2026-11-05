import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .llm import chat_json
from .models import Conversation, ConversationSummary, Message

logger = logging.getLogger(__name__)

SUMMARY_PROMPT_VERSION = "summary-v1"
SUMMARY_SYSTEM = """你是会话摘要器。把对话压缩成结构化 JSON，只保留对未来对话有用的信息。
字段：
- facts：客观事实
- constraints：用户限制、伤病、禁忌
- preferences：用户偏好
- decisions：已经确定的方案
- open_questions：尚未解决的问题

规则：
1. 不要编造，不要保留寒暄和重复内容。
2. 不要保留工具返回的原始 JSON。
3. 不要保留助手关于自身能力、记忆限制的说明。
4. 必须合并“已有摘要”，输出完整摘要，而不是只输出增量。
5. 只输出 JSON 对象，不要 Markdown。"""

SUMMARY_KEYS = ("facts", "constraints", "preferences", "decisions", "open_questions")


async def summarize_conversation(
        session: AsyncSession,
        conversation_id: str,
        user_id: int,
) -> bool:
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            Conversation.deleted_at.is_(None),
        )
    )
    if conversation is None:
        return False

    latest = await session.scalar(
        select(ConversationSummary)
        .where(
            ConversationSummary.conversation_id == conversation_id,
            ConversationSummary.user_id == user_id,
        )
        .order_by(ConversationSummary.version.desc())
        .limit(1)
    )
    covered = latest.covered_until_seq if latest else 0

    stmt = (
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.user_id == user_id,
            Message.seq > covered,
            Message.role.in_(("user", "assistant")),
            Message.status == "completed",
        )
        .order_by(Message.seq)
        .limit(60)
    )
    messages = list(await session.scalars(stmt))
    if len(messages) < 2:
        return False

    transcript = "\n".join(
        f"[{message.seq}][{message.role}] {message.content[:1200]}"
        for message in messages
    )
    previous = json.dumps(latest.summary_json, ensure_ascii=False) if latest else "{}"
    prompt = f"已有摘要：\n{previous}\n\n新增对话：\n{transcript}"
    data = await chat_json(SUMMARY_SYSTEM, prompt, max_tokens=1200)
    if not any(isinstance(data.get(key), list) and data.get(key) for key in SUMMARY_KEYS):
        logger.warning("摘要结果为空，重试一次：%s", transcript[:300])
        data = await chat_json(
            SUMMARY_SYSTEM,
            prompt + "\n\n请务必从对话中提取至少一条事实、约束或偏好，不要返回空数组。",
            max_tokens=1200,
        )

    summary: dict[str, Any] = {
        key: data.get(key) if isinstance(data.get(key), list) else []
        for key in SUMMARY_KEYS
    }
    summary["covered_until_seq"] = messages[-1].seq
    summary["version"] = (latest.version + 1) if latest else 1

    session.add(ConversationSummary(
        conversation_id=conversation_id,
        user_id=user_id,
        version=summary["version"],
        covered_until_seq=messages[-1].seq,
        summary_json=summary,
        prompt_version=SUMMARY_PROMPT_VERSION,
    ))
    await session.commit()
    logger.info("conversation %s summarized at seq %s", conversation_id, messages[-1].seq)
    return True
