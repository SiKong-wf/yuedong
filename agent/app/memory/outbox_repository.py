"""Outbox 仓储：与助手消息同事务入队，publisher 取 pending 并标记结果。

在架构中的角色：Memory Service 的可靠事件出口。publisher 按 id 顺序取 pending，
发布成功后标记 published；失败按 30/60/90 秒退避，3 次后 failed。
依赖：models.OutboxEvent、models.ConsumerEvent、config.settings、utcnow。
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from .models import ConsumerEvent, OutboxEvent, utcnow


class OutboxRepository:
    """事务性 outbox 读写。"""

    @staticmethod
    async def enqueue(
            session: AsyncSession,
            event_type: str,
            aggregate_id: str | None,
            payload: dict[str, Any],
    ) -> OutboxEvent:
        """新增一条 pending 事件；只 flush，由调用方与消息一起提交。"""
        event = OutboxEvent(
            event_type=event_type,
            aggregate_id=aggregate_id,
            payload_json=payload,
            status="pending",
            attempts=0,
            next_retry_at=utcnow(),
            created_at=utcnow(),
        )
        session.add(event)
        await session.flush()
        return event

    @staticmethod
    async def pending(session: AsyncSession, limit: int = 20) -> list[OutboxEvent]:
        """锁定并返回到期的 pending 事件，避免多 publisher 重复取同一批。"""
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.status == "pending",
                OutboxEvent.next_retry_at <= utcnow(),
            )
            .order_by(OutboxEvent.id)
            .limit(max(1, min(limit, 100)))
            .with_for_update(skip_locked=True)
        )
        return list(await session.scalars(stmt))

    @staticmethod
    async def mark_published(session: AsyncSession, event: OutboxEvent) -> None:
        event.status = "published"
        event.published_at = utcnow()
        event.last_error = None

    @staticmethod
    async def mark_failed(session: AsyncSession, event: OutboxEvent, error: str) -> None:
        """失败退避：30/60/90 秒，达到上限标记 failed。"""
        event.attempts += 1
        event.last_error = str(error)[:1000]
        if event.attempts >= max(1, settings.outbox_max_attempts):
            event.status = "failed"
            return
        delay = (30, 60, 90)[min(event.attempts - 1, 2)]
        event.status = "pending"
        event.next_retry_at = utcnow() + timedelta(seconds=delay)

    @staticmethod
    async def stats(session: AsyncSession) -> dict[str, int]:
        """按状态计数；先 flush 让本会话尚未提交的标记计入统计。"""
        await session.flush()
        rows = await session.execute(
            select(OutboxEvent.status, func.count()).group_by(OutboxEvent.status)
        )
        return {status: int(count) for status, count in rows.all()}


class ConsumerEventRepository:
    """消费幂等表读写。"""

    @staticmethod
    async def exists(session: AsyncSession, event_id: str) -> bool:
        return await session.scalar(
            select(ConsumerEvent.event_id).where(ConsumerEvent.event_id == event_id)
        ) is not None

    @staticmethod
    async def mark(session: AsyncSession, event_id: str, event_type: str) -> None:
        session.add(ConsumerEvent(
            event_id=event_id,
            event_type=event_type,
            consumed_at=utcnow(),
        ))
        await session.flush()
