"""RabbitMQ consumer：消费 conversation.completed，失败重试 3 次后进 DLQ。"""

import asyncio
import json
import logging
from typing import Any

import aio_pika

from ..config import settings
from .events import is_consumed, process_event
from services.common.metrics import metrics

logger = logging.getLogger(__name__)


class EventConsumer:
    """消费主队列事件；处理失败先原地重试，仍失败则投递 DLQ 而不是无限 requeue。"""

    def __init__(self, consumer_name: str = "memory") -> None:
        self.consumer_name = consumer_name
        self.connection = None
        self.channel = None

    async def run(self) -> None:
        """RabbitMQ 启动失败时按 5 秒退避重连，避免任务静默死亡。"""
        while True:
            try:
                await self.start()
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("event consumer 启动失败，5 秒后重试")
                await self.close()
                await asyncio.sleep(5)

    async def start(self) -> None:
        self.connection = await aio_pika.connect_robust(settings.rabbitmq_url)
        self.channel = await self.connection.channel()
        await self.channel.set_qos(prefetch_count=5)
        exchange = await self.channel.declare_exchange(
            settings.rabbitmq_exchange,
            aio_pika.ExchangeType.FANOUT,
            durable=True,
        )
        await self.channel.declare_queue(settings.rabbitmq_dlq, durable=True)
        queue = await self.channel.declare_queue(
            settings.rabbitmq_queue,
            durable=True,
            arguments={
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": settings.rabbitmq_dlq,
            },
        )
        await queue.bind(exchange)
        await queue.consume(self._on_message)
        logger.info("event consumer started queue=%s", settings.rabbitmq_queue)

    async def _on_message(self, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        async with message.process(requeue=False):
            try:
                body = json.loads(message.body)
            except json.JSONDecodeError as exc:
                logger.exception("事件体不是 JSON")
                await self._publish_dlq({
                    "eventId": "",
                    "eventType": "invalid",
                    "payload": {},
                    "raw": message.body.decode("utf-8", errors="replace")[:1000],
                }, str(exc))
                return
            await self.handle_body(body)

    async def handle_body(self, body: dict[str, Any], message=None) -> None:
        """幂等 + 有限重试：已消费直接返回，连续失败 3 次投递 DLQ。"""
        event_id = str(body.get("eventId") or "")
        if await is_consumed(event_id):
            return
        last_error = ""
        for attempt in range(3):
            try:
                await process_event(body)
                metrics.inc("events_consumed_total")
                return
            except Exception as exc:
                last_error = str(exc)
                metrics.inc("events_retry_total")
                logger.exception("事件消费失败 attempt=%s event=%s", attempt + 1, event_id)
                if attempt < 2:
                    await asyncio.sleep(attempt + 1)
        metrics.inc("events_dlq_total")
        await self._publish_dlq(body, last_error)

    async def _publish_dlq(self, body: dict[str, Any], error: str) -> None:
        if self.channel is None:
            await self.start()
        message = aio_pika.Message(
            body=json.dumps({**body, "error": error}, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        )
        await self.channel.default_exchange.publish(
            message, routing_key=settings.rabbitmq_dlq,
        )
        logger.error("事件进入 DLQ event=%s error=%s", body.get("eventId"), error)

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None
            self.channel = None
