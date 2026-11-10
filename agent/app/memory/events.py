"""事件体构造与 conversation.completed 处理。

在架构中的角色：publisher 与 consumer 共用的事件协议；consumer 在这里调用
extract_memories/summarize_conversation，并用 event_id 做消费幂等。
"""

import logging
from typing import Any

from ..db import SessionLocal
from .extractor import extract_memories
from .models import OutboxEvent
from .outbox_repository import ConsumerEventRepository
from .summarizer import summarize_conversation

logger = logging.getLogger(__name__)


def build_event_body(event: OutboxEvent) -> dict[str, Any]:
    """把 outbox 行转成 RabbitMQ 消息体。"""
    return {
        "eventId": str(event.id),
        "eventType": event.event_type,
        "aggregateId": event.aggregate_id,
        "payload": event.payload_json or {},
    }


async def is_consumed(event_id: str) -> bool:
    """消费幂等检查。"""
    async with SessionLocal() as session:
        return await ConsumerEventRepository.exists(session, event_id)


async def process_event(body: dict[str, Any]) -> None:
    """处理一条事件；未知类型也标记已消费，避免无限重试。"""
    event_id = str(body.get("eventId") or "")
    event_type = str(body.get("eventType") or "")
    payload = body.get("payload") or {}
    if not event_id or not event_type:
        raise ValueError("事件缺少 eventId/eventType")
    if await is_consumed(event_id):
        return

    async with SessionLocal() as session:
        if event_type == "conversation.completed":
            conversation_id = str(body.get("aggregateId") or "")
            user_id = int(payload.get("userId"))
            assistant_message_id = int(payload.get("assistantMessageId"))
            await extract_memories(session, conversation_id, user_id, assistant_message_id)
            if payload.get("shouldSummarize"):
                await summarize_conversation(session, conversation_id, user_id)
        await ConsumerEventRepository.mark(session, event_id, event_type)
        await session.commit()
    logger.info("event consumed id=%s type=%s", event_id, event_type)
