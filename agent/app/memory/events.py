"""事件体构造与 conversation.completed 处理。

在架构中的角色：publisher 与 consumer 共用的事件协议；consumer 在这里调用
extract_memories/summarize_conversation，并用 event_id 做消费幂等。
"""

import logging
from typing import Any

from sqlalchemy import text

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
    """处理一条事件；未知类型也标记已消费，避免无限重试。

    用 PostgreSQL 事务级 advisory lock 占住 event_id：多个 consumer 同时收到同一事件时，
    只有一个能进入处理，其余等锁释放后看到 consumed 行直接返回。锁事务不参与
    extract/summary 的提交，因此业务落库失败时锁随事务回滚，消息可以安全重投。
    """
    event_id = str(body.get("eventId") or "")
    event_type = str(body.get("eventType") or "")
    payload = body.get("payload") or {}
    if not event_id or not event_type:
        raise ValueError("事件缺少 eventId/eventType")

    async with SessionLocal() as lock_session:
        await lock_session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:event_id))"),
            {"event_id": event_id},
        )
        if await ConsumerEventRepository.exists(lock_session, event_id):
            return

        if event_type == "conversation.completed":
            conversation_id = str(body.get("aggregateId") or "")
            user_id = int(payload.get("userId"))
            assistant_message_id = int(payload.get("assistantMessageId"))
            # 处理使用独立 session：extract/summarize 内部会 commit，不能连带提前释放
            # lock_session 上的 advisory lock。
            async with SessionLocal() as work_session:
                await extract_memories(
                    work_session, conversation_id, user_id, assistant_message_id,
                )
                if payload.get("shouldSummarize"):
                    await summarize_conversation(work_session, conversation_id, user_id)

        await ConsumerEventRepository.mark(lock_session, event_id, event_type)
        await lock_session.commit()
    logger.info("event consumed id=%s type=%s", event_id, event_type)
