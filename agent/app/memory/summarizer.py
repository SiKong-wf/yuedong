"""会话摘要：把早期对话压成结构化 JSON，减少后续上下文占用。

在架构中的角色：上下文压缩器。只处理 covered_until_seq 之后的新消息，并把“已有摘要”
一起给模型做增量合并，因此摘要始终是完整版本而不是补丁。

被谁调用：memory/jobs.py 的 summary 任务（每 N 条助手消息触发）。
依赖：memory.llm.chat_json、models.Conversation / ConversationSummary / Message。
"""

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

# 摘要结构固定为五个列表字段，缺失或类型错误一律置空，保证下游渲染稳定
SUMMARY_KEYS = ("facts", "constraints", "preferences", "decisions", "open_questions")


async def summarize_conversation(
        session: AsyncSession,
        conversation_id: str,
        user_id: int,
) -> bool:
    """为会话生成新版本摘要。

    返回是否写入了新摘要：会话不存在/已删除、新增消息不足 2 条时返回 False（避免用
    半轮对话生成摘要）。异常：LLM 调用失败时由 chat_json 抛出。
    """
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
    # 覆盖范围起点：没有历史摘要就从第 0 条开始
    covered = latest.covered_until_seq if latest else 0

    # 只摘要已完成的消息，续写/中断的半截回答不进入摘要；单次最多 60 条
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

    # 每条消息截断到 1200 字，控制提示词体积；带 seq 便于模型理解时间顺序
    transcript = "\n".join(
        f"[{message.seq}][{message.role}] {message.content[:1200]}"
        for message in messages
    )
    previous = json.dumps(latest.summary_json, ensure_ascii=False) if latest else "{}"
    prompt = f"已有摘要：\n{previous}\n\n新增对话：\n{transcript}"
    data = await chat_json(SUMMARY_SYSTEM, prompt, max_tokens=1200)
    # 五个字段全空说明模型偷懒或对话确实无信息，追加一次强约束提示后重试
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
    # 覆盖范围推进到最后一条被摘要的消息，version 单调递增供“取最新”查询使用
    summary["covered_until_seq"] = messages[-1].seq
    summary["version"] = (latest.version + 1) if latest else 1

    # 摘要生成期间用户可能删除了会话；丢弃结果，避免清理完成后又写回摘要
    still_active = await session.scalar(
        select(Conversation.id).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            Conversation.deleted_at.is_(None),
        )
    )
    if still_active is None:
        await session.rollback()
        logger.info("会话已删除，丢弃本次摘要 conversation=%s", conversation_id)
        return False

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
