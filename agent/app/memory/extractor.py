"""长期记忆抽取：从一轮问答里提炼可跨会话复用的稳定事实。

在架构中的角色：L2 写入端。LLM 只负责“提议”，落库前必须过白名单校验（动作、类型、
key 格式）、动态数据过滤和置信度门槛，每次提议无论成败都写一条 MemoryDecision 审计。

被谁调用：memory/jobs.py 的 memory_extract 任务（每条助手消息触发一次）。
依赖：memory.llm.chat_json、memory_repository、embeddings、config.settings。
"""

import asyncio
import json
import logging
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..embeddings import FastEmbedEmbeddingFunction
from .llm import chat_json
from .memory_repository import MemoryRepository
from .models import Conversation, MemoryDecision, Message, utcnow

logger = logging.getLogger(__name__)

EXTRACT_PROMPT_VERSION = "memory-v1"
EXTRACT_SYSTEM = """你是长期记忆抽取器。从最近一轮对话中抽取值得跨会话记住的稳定信息。
允许的类型：preference（偏好）、constraint（限制/伤病）、goal（目标）、profile（画像）。
禁止抽取：积分、排名、库存、余额、订单号、天气、一次性建议、工具原始 JSON、密码、token、身份证、银行卡。
如果用户明确说“别记这个/忘掉这个”，输出 action=forget 和对应的 key。
只输出 JSON：
{"memories":[{"action":"save|update|skip|forget","scope":"long_term","type":"preference|constraint|goal|profile","key":"小写蛇形命名","value":"不超过200字","confidence":0.0,"sensitivity":"normal|sensitive","ttl_days":0,"reason":"简短原因"}]}
ttl_days 只用于确实有有效期的信息，稳定偏好填 0。
没有可记内容时输出 {"memories":[]}。"""

# 模型输出不可信，下面三组常量是落库前的硬性白名单/过滤规则
ALLOWED_ACTIONS = {"save", "update", "skip", "forget"}
ALLOWED_TYPES = {"preference", "constraint", "goal", "profile"}
# key 必须是 2~64 位小写字母开头的蛇形命名，便于按 token 做合并/去重
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
# 会随时间变化的业务数据一律不入长期记忆，避免几轮对话后变成错误事实
DYNAMIC_PATTERN = re.compile(r"积分|排名|库存|余额|订单号|token|密码|身份证|银行卡", re.IGNORECASE)


async def extract_memories(
        session: AsyncSession,
        conversation_id: str,
        user_id: int,
        assistant_message_id: int,
) -> bool:
    """对指定助手消息所在的一轮对话做记忆抽取。

    返回是否真正执行了抽取（会话已删除、消息不存在或该消息已处理过都返回 False，
    保证任务重试时不会重复写入）。异常：LLM 不可用时由 chat_json 抛 MemoryLLMError。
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

    # 幂等：同一助手消息只抽取一次，任务重试时直接跳过
    exists = await session.scalar(
        select(MemoryDecision).where(
            MemoryDecision.message_id == assistant_message_id,
            MemoryDecision.user_id == user_id,
        ).limit(1)
    )
    if exists is not None:
        return False

    assistant = await session.scalar(
        select(Message).where(
            Message.id == assistant_message_id,
            Message.conversation_id == conversation_id,
            Message.user_id == user_id,
            Message.role == "assistant",
        )
    )
    if assistant is None:
        return False
    # 取该助手消息之前最近的一条用户消息，组成“用户 -> 助手”这一轮
    user_message = await session.scalar(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.user_id == user_id,
            Message.role == "user",
            Message.seq < assistant.seq,
        )
        .order_by(Message.seq.desc())
        .limit(1)
    )
    # 把已有记忆摘要一起给模型，便于判断该 save 还是 update
    existing = await MemoryRepository.list_active(session, user_id, limit=20)

    prompt = (
        "已有记忆：\n"
        + json.dumps(
            [{"key": item.memory_key, "value": item.value} for item in existing],
            ensure_ascii=False,
        )
        + "\n\n用户：\n"
        + (user_message.content[:2000] if user_message else "")
        + "\n\n助手：\n"
        + assistant.content[:3000]
    )
    data = await chat_json(EXTRACT_SYSTEM, prompt, max_tokens=900)
    items = data.get("memories")
    if not isinstance(items, list):
        items = []

    embedder = FastEmbedEmbeddingFunction()
    # 单轮最多处理 10 条提议，防止模型输出异常大时拖慢任务
    for item in items[:10]:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "skip").lower()
        scope = str(item.get("scope") or "long_term").lower()
        memory_type = str(item.get("type") or "").lower()
        memory_key = str(item.get("key") or "").strip()
        value = str(item.get("value") or "").strip()
        # 字段逐个做类型兜底，模型可能给出字符串/缺失值
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        sensitivity = str(item.get("sensitivity") or "normal").lower()
        if sensitivity not in {"normal", "sensitive"}:
            sensitivity = "normal"
        try:
            ttl_days = int(item.get("ttl_days") or 0)
        except (TypeError, ValueError):
            ttl_days = 0
        # 只接受 0~10 年，越界的 TTL 视为“长期有效”
        if ttl_days < 0 or ttl_days > 3650:
            ttl_days = 0
        expires_at = utcnow() + timedelta(days=ttl_days) if ttl_days else None

        # 先落决策记录（validation_result 待定），保证被拒绝的提议也能审计
        decision = MemoryDecision(
            conversation_id=conversation_id,
            message_id=assistant_message_id,
            user_id=user_id,
            model=settings.deepseek_model,
            prompt_version=EXTRACT_PROMPT_VERSION,
            raw_json=data,
            action=action,
            scope=scope,
            memory_type=memory_type or None,
            memory_key=memory_key or None,
            value=value or None,
            confidence=confidence,
            sensitivity=sensitivity,
            validation_result="pending",
        )
        session.add(decision)

        # 校验顺序即优先级：动作/范围/格式 -> 动态数据 -> forget 分支 -> 类型 -> 置信度
        validation = "applied"
        if action not in ALLOWED_ACTIONS:
            validation = "invalid_action"
        elif action == "skip":
            validation = "skipped"
        elif scope != "long_term":
            validation = "skipped_scope"
        elif not KEY_PATTERN.match(memory_key):
            validation = "invalid_key"
        elif not value or len(value) > 300:
            validation = "invalid_value"
        elif DYNAMIC_PATTERN.search(value) or DYNAMIC_PATTERN.search(memory_key):
            validation = "dynamic_data"
        elif action == "forget":
            deleted = await MemoryRepository.delete_by_key(session, user_id, memory_key)
            validation = "forgotten" if deleted else "forget_not_found"
        elif memory_type not in ALLOWED_TYPES:
            validation = "invalid_type"
        elif confidence < 0.6:
            validation = "low_confidence"

        if validation == "applied":
            vector = (await asyncio.to_thread(embedder, [value]))[0]
            memory = await MemoryRepository.upsert(
                session,
                user_id=user_id,
                memory_key=memory_key,
                memory_type=memory_type,
                value=value,
                embedding=vector,
                confidence=confidence,
                source_conversation_id=conversation_id,
                source_message_id=assistant_message_id,
                expires_at=expires_at,
            )
            decision.applied_memory_id = memory.id

        decision.validation_result = validation

    await session.commit()
    logger.info(
        "memory extraction conversation=%s message=%s items=%s",
        conversation_id,
        assistant_message_id,
        len(items),
    )
    return True
