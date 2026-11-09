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
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..embeddings import FastEmbedEmbeddingFunction
from .canonical import resolve_canonical_key
from .forget import resolve_forget_candidates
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


def _memory_payload(memory: Any, canonical_key: str | None = None) -> dict[str, Any]:
    """把 ORM 记忆压成提示词里的小对象，value 截断避免撑爆预算。"""
    return {
        "key": memory.memory_key,
        "canonical_key": canonical_key or memory.canonical_key or memory.memory_key,
        "type": memory.memory_type,
        "value": (memory.value or "")[:160],
    }


async def build_extraction_memory_context(
        session: AsyncSession,
        user_id: int,
        user_message: str,
        embedder: FastEmbedEmbeddingFunction,
) -> dict[str, str]:
    """构造抽取提示词的三段已有记忆：全量 key、相关 value、最近变更 value。

    相关召回只用于给抽取器参考，不更新 access_count；不相关的老记忆最多出现在
    key 列表里，不会把完整 value 塞进提示词。
    """
    keys = await MemoryRepository.list_keys(
        session, user_id, limit=settings.memory_extract_key_limit,
    )
    recent = await MemoryRepository.list_active(
        session, user_id, limit=settings.memory_extract_recent_k,
    )

    relevant_payload: list[dict[str, Any]] = []
    if user_message.strip():
        query_vector = (await asyncio.to_thread(
            embedder.embed_query, [user_message[:2000]],
        ))[0]
        rows = await MemoryRepository.search(
            session,
            user_id,
            query_vector,
            top_k=settings.memory_extract_relevant_k,
            track_access=False,
        )
        relevant_payload = [
            {
                "id": row["id"],
                "key": row["memory_key"],
                "canonical_key": row.get("canonical_key") or row["memory_key"],
                "type": row.get("memory_type"),
                "value": (row.get("value") or "")[:160],
            }
            for row in rows
            if row.get("distance", 1.0) <= settings.memory_extract_max_distance
        ]

    seen_ids = {item["id"] for item in relevant_payload}
    recent_payload = [
        _memory_payload(memory)
        for memory in recent
        if memory.id not in seen_ids
    ]

    key_labels = []
    for item in keys:
        canonical = item["canonical_key"]
        raw = item["memory_key"]
        key_labels.append(
            f"{canonical} ({raw})" if canonical != raw else canonical
        )
    keys_text = ", ".join(key_labels) if key_labels else "（无）"
    # key 列表也设上限，避免几百个 key 把提示词撑大
    key_budget = max(500, settings.memory_extract_context_max_chars // 5)
    if len(keys_text) > key_budget:
        keys_text = keys_text[:key_budget] + " ..."

    return {
        "keys": keys_text,
        "relevant": json.dumps(relevant_payload, ensure_ascii=False, default=str),
        "recent": json.dumps(recent_payload, ensure_ascii=False, default=str),
    }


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
    user_text = user_message.content if user_message else ""
    embedder = FastEmbedEmbeddingFunction()
    memory_context = await build_extraction_memory_context(
        session, user_id, user_text, embedder,
    )
    prompt = (
        "已有记忆键（用于 update/forget，raw key 在括号里）：\n"
        + memory_context["keys"]
        + "\n\n相关记忆（按当前问题召回，含 value）：\n"
        + memory_context["relevant"]
        + "\n\n最近变更（含 value）：\n"
        + memory_context["recent"]
        + "\n\n用户：\n"
        + user_text[:2000]
        + "\n\n助手：\n"
        + assistant.content[:3000]
    )
    data = await chat_json(EXTRACT_SYSTEM, prompt, max_tokens=900)
    items = data.get("memories")
    if not isinstance(items, list):
        items = []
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
        elif action == "forget":
            # forget 不要求模型给出精确 key/value：由确定性候选召回兜底
            resolution = await resolve_forget_candidates(
                session,
                user_id,
                user_text,
                model_key=memory_key or None,
                model_value=value or None,
            )
            if resolution.auto_delete_memory_id is not None:
                deleted = await MemoryRepository.delete(
                    session, user_id, resolution.auto_delete_memory_id,
                )
                validation = "forgotten" if deleted else "forget_not_found"
                decision.applied_memory_id = (
                    resolution.auto_delete_memory_id if deleted else None
                )
                decision.match_strategy = resolution.strategy
                decision.canonical_key = (
                    resolution.candidates[0].canonical_key if resolution.candidates else None
                )
            elif resolution.candidates:
                validation = "forget_ambiguous"
                decision.match_strategy = resolution.candidates[0].strategy
                decision.canonical_key = resolution.candidates[0].canonical_key
                decision.candidates_json = resolution.to_dict()
            else:
                validation = "forget_not_found"
        elif not KEY_PATTERN.match(memory_key):
            validation = "invalid_key"
        elif not value or len(value) > 300:
            validation = "invalid_value"
        elif DYNAMIC_PATTERN.search(value) or DYNAMIC_PATTERN.search(memory_key):
            validation = "dynamic_data"
        elif memory_type not in ALLOWED_TYPES:
            validation = "invalid_type"
        elif confidence < 0.6:
            validation = "low_confidence"

        if validation == "applied":
            canonical_key, canonical_source = await resolve_canonical_key(
                session, memory_type, memory_key,
            )
            decision.canonical_key = canonical_key
            decision.match_strategy = canonical_source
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
                canonical_key=canonical_key,
                canonical_source=canonical_source,
            )
            decision.applied_memory_id = memory.id

        decision.validation_result = validation

    # 抽取期间用户可能删除了会话；会话被软删除后丢弃本次结果，避免清理完又写回审计/记忆
    still_active = await session.scalar(
        select(Conversation.id).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            Conversation.deleted_at.is_(None),
        )
    )
    if still_active is None:
        await session.rollback()
        logger.info("会话已删除，丢弃本次记忆抽取 conversation=%s", conversation_id)
        return False

    await session.commit()
    logger.info(
        "memory extraction conversation=%s message=%s items=%s",
        conversation_id,
        assistant_message_id,
        len(items),
    )
    return True
