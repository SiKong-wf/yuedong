import asyncio
import json
import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..embeddings import FastEmbedEmbeddingFunction
from .llm import chat_json
from .memory_repository import MemoryRepository
from .models import Conversation, MemoryDecision, Message

logger = logging.getLogger(__name__)

EXTRACT_PROMPT_VERSION = "memory-v1"
EXTRACT_SYSTEM = """你是长期记忆抽取器。从最近一轮对话中抽取值得跨会话记住的稳定信息。
允许的类型：preference（偏好）、constraint（限制/伤病）、goal（目标）、profile（画像）。
禁止抽取：积分、排名、库存、余额、订单号、天气、一次性建议、工具原始 JSON、密码、token、身份证、银行卡。
如果用户明确说“别记这个/忘掉这个”，输出 action=forget 和对应的 key。
只输出 JSON：
{"memories":[{"action":"save|update|skip|forget","scope":"long_term","type":"preference|constraint|goal|profile","key":"小写蛇形命名","value":"不超过200字","confidence":0.0,"sensitivity":"normal|sensitive","reason":"简短原因"}]}
没有可记内容时输出 {"memories":[]}。"""

ALLOWED_ACTIONS = {"save", "update", "skip", "forget"}
ALLOWED_TYPES = {"preference", "constraint", "goal", "profile"}
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
DYNAMIC_PATTERN = re.compile(r"积分|排名|库存|余额|订单号|token|密码|身份证|银行卡", re.IGNORECASE)


async def extract_memories(
        session: AsyncSession,
        conversation_id: str,
        user_id: int,
        assistant_message_id: int,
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
    for item in items[:10]:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "skip").lower()
        scope = str(item.get("scope") or "long_term").lower()
        memory_type = str(item.get("type") or "").lower()
        memory_key = str(item.get("key") or "").strip()
        value = str(item.get("value") or "").strip()
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        sensitivity = str(item.get("sensitivity") or "normal").lower()
        if sensitivity not in {"normal", "sensitive"}:
            sensitivity = "normal"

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
