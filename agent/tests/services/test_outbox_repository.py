"""Outbox 仓储测试：入队、取 pending、发布/失败标记与统计。"""

import asyncio

import pytest
from sqlalchemy import delete

from app.db import SessionLocal, engine
from app.memory.models import ConsumerEvent, OutboxEvent
from app.memory.outbox_repository import OutboxRepository


@pytest.fixture(autouse=True)
async def _cleanup_and_dispose():
    """用例结束清掉 outbox 测试数据并释放连接池。

    这些用例不经过 memory_client 的哨兵用户清理；若留下 pending 事件，启用 RabbitMQ
    后会被 publisher 真实发布出去。
    """
    yield
    await _cleanup()
    await engine.dispose()


async def _cleanup() -> None:
    async with SessionLocal() as session:
        await session.execute(delete(ConsumerEvent))
        await session.execute(delete(OutboxEvent))
        await session.commit()


async def test_enqueue_and_pending():
    await _cleanup()
    async with SessionLocal() as session:
        event = await OutboxRepository.enqueue(
            session,
            "conversation.completed",
            "c1",
            {"userId": 7, "assistantMessageId": 1},
        )
        await session.commit()
        assert event.id is not None
        assert event.status == "pending"

    async with SessionLocal() as session:
        rows = await OutboxRepository.pending(session, limit=10)
        assert [row.id for row in rows] == [event.id]
        await session.rollback()


async def test_mark_published_and_failed_retry():
    await _cleanup()
    async with SessionLocal() as session:
        event = await OutboxRepository.enqueue(
            session, "conversation.completed", "c1", {"userId": 7},
        )
        await session.commit()

        await OutboxRepository.mark_published(session, event)
        await session.commit()
        assert event.status == "published"
        assert event.published_at is not None


async def test_failed_retries_until_max():
    await _cleanup()
    async with SessionLocal() as session:
        event = await OutboxRepository.enqueue(
            session, "conversation.completed", "c1", {"userId": 7},
        )
        await session.commit()
        for _ in range(2):
            await OutboxRepository.mark_failed(session, event, "broker down")
            assert event.status == "pending"
            assert event.attempts >= 1
        await OutboxRepository.mark_failed(session, event, "broker down")
        assert event.status == "failed"
        assert event.attempts == 3
        stats = await OutboxRepository.stats(session)
        assert stats.get("failed") == 1
        await session.rollback()
