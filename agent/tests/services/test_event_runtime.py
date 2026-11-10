"""事件运行时测试：发布事件体、消费幂等、DLQ 分支（不连真实 RabbitMQ）。"""

from app.memory import event_consumer, outbox_publisher


class FakeBroker:
    def __init__(self) -> None:
        self.published: list[dict] = []
        self.error: Exception | None = None

    async def publish(self, event: dict) -> None:
        if self.error is not None:
            raise self.error
        self.published.append(event)


class FakeMessage:
    def __init__(self) -> None:
        self.acked = False

    async def ack(self) -> None:
        self.acked = True

    async def reject(self, requeue: bool = False) -> None:
        self.acked = True


def test_event_body_contains_id_type_and_payload():
    from app.memory.events import build_event_body
    from app.memory.models import OutboxEvent

    event = OutboxEvent(
        id=12,
        event_type="conversation.completed",
        aggregate_id="c1",
        payload_json={"userId": 7},
    )
    body = build_event_body(event)

    assert body == {
        "eventId": "12",
        "eventType": "conversation.completed",
        "aggregateId": "c1",
        "payload": {"userId": 7},
    }


async def test_consumer_retries_then_dlq(monkeypatch):
    """处理连续失败 3 次后发布 DLQ，并记录指标。"""
    calls: list[dict] = []
    dlq: list[dict] = []

    async def broken_process(body):
        calls.append(body)
        raise RuntimeError("boom")

    async def not_consumed(event_id: str) -> bool:
        return False

    async def fake_dlq(body, error):
        dlq.append({"body": body, "error": error})

    monkeypatch.setattr(event_consumer, "is_consumed", not_consumed)
    monkeypatch.setattr(event_consumer, "process_event", broken_process)
    consumer = event_consumer.EventConsumer(consumer_name="test")
    monkeypatch.setattr(consumer, "_publish_dlq", fake_dlq)

    await consumer.handle_body({"eventId": "1", "eventType": "conversation.completed"}, FakeMessage())

    assert len(calls) == 3
    assert len(dlq) == 1
    assert dlq[0]["error"] == "boom"


async def test_consumer_skips_duplicate(monkeypatch):
    calls = []

    async def fake_process(body):
        calls.append(body)

    async def duplicate(event_id: str) -> bool:
        return event_id == "dup"

    monkeypatch.setattr(event_consumer, "process_event", fake_process)
    monkeypatch.setattr(event_consumer, "is_consumed", duplicate)

    consumer = event_consumer.EventConsumer(consumer_name="test")
    await consumer.handle_body(
        {"eventId": "dup", "eventType": "conversation.completed"},
        FakeMessage(),
    )

    assert calls == []
