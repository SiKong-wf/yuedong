"""RabbitMQ fanout exchange 与主队列/DLQ 声明。

publisher 和 consumer 共用同一套拓扑：agent.events 为 fanout，主队列
agent.events.memory 绑定该 exchange，DLQ 为 agent.events.dlq。
"""

import json
import logging
from typing import Any

import aio_pika

from ..config import settings

logger = logging.getLogger(__name__)


class RabbitMQBroker:
    """进程内复用的 RabbitMQ 连接与 channel。"""

    def __init__(self) -> None:
        self.connection = None
        self.channel = None
        self.exchange = None

    async def connect(self) -> None:
        if self.connection is not None:
            return
        self.connection = await aio_pika.connect_robust(settings.rabbitmq_url)
        self.channel = await self.connection.channel()
        self.exchange = await self.channel.declare_exchange(
            settings.rabbitmq_exchange,
            aio_pika.ExchangeType.FANOUT,
            durable=True,
        )
        await self.channel.declare_queue(
            settings.rabbitmq_dlq,
            durable=True,
        )
        queue = await self.channel.declare_queue(
            settings.rabbitmq_queue,
            durable=True,
            arguments={
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": settings.rabbitmq_dlq,
            },
        )
        await queue.bind(self.exchange)
        logger.info("RabbitMQ connected: %s", settings.rabbitmq_url)

    async def publish(self, event: dict[str, Any]) -> None:
        await self.connect()
        message = aio_pika.Message(
            body=json.dumps(event, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
            message_id=str(event.get("eventId") or ""),
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        )
        try:
            await self.exchange.publish(message, routing_key="")
        except Exception:
            # 连接/通道可能已坏，下一次 publish 重新建连，避免 publisher 永久卡在死连接上
            await self.close()
            raise

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None
            self.channel = None
            self.exchange = None
