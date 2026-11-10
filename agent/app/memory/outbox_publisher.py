"""Outbox publisher：轮询 pending 事件并发布到 RabbitMQ。

发布成功标记 published；失败按 outbox 仓储的 30/60/90 秒退避，超过上限 failed。
单个事件失败不影响同批其它事件。
"""

import asyncio
import logging

from ..config import settings
from ..db import SessionLocal
from .event_broker import RabbitMQBroker
from .events import build_event_body
from .outbox_repository import OutboxRepository

logger = logging.getLogger(__name__)


class OutboxPublisher:
    """常驻轮询协程；由 EventRuntime 在开关打开时创建。"""

    def __init__(self, broker: RabbitMQBroker | None = None) -> None:
        self.broker = broker or RabbitMQBroker()

    async def run(self) -> None:
        while True:
            try:
                async with SessionLocal() as session:
                    events = await OutboxRepository.pending(
                        session, limit=settings.outbox_batch_size,
                    )
                    for event in events:
                        try:
                            await self.broker.publish(build_event_body(event))
                            await OutboxRepository.mark_published(session, event)
                        except Exception as exc:
                            logger.exception("outbox 发布失败 event=%s", event.id)
                            await OutboxRepository.mark_failed(session, event, str(exc))
                    await session.commit()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("outbox publisher 轮询失败")
            await asyncio.sleep(max(0.5, settings.outbox_poll_seconds))
