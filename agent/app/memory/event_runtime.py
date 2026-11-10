"""事件运行时：按开关启动 publisher 与 consumer，供 Memory lifespan 管理。"""

import asyncio
import logging

from ..config import settings
from .event_broker import RabbitMQBroker
from .event_consumer import EventConsumer
from .outbox_publisher import OutboxPublisher

logger = logging.getLogger(__name__)


class EventRuntime:
    """事件运行时；rabbitmq_enabled=False 时整体空转，沿用 agent_job 路径。"""

    def __init__(self) -> None:
        self.broker = RabbitMQBroker()
        self.publisher = OutboxPublisher(self.broker)
        self.consumer = EventConsumer()
        self.tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        if not settings.rabbitmq_enabled:
            logger.info("RabbitMQ/outbox 已禁用，继续使用 agent_job")
            return
        self.tasks = [
            asyncio.create_task(self.publisher.run()),
            asyncio.create_task(self.consumer.start()),
        ]
        logger.info("RabbitMQ/outbox runtime started")

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.tasks = []
        await self.broker.close()
        await self.consumer.close()
