# Phase 3：Outbox、RabbitMQ 与可观测性实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 Memory 的完成后处理从进程内 `agent_job` 轮询升级为事务性 outbox + RabbitMQ 消费，并补齐请求 ID、指标、健康/就绪检查与 DLQ，使异步事件不丢、可重试、可观测。

**Architecture:** Memory Service 在保存助手消息的同一事务写入 `agent_outbox`；独立 publisher 把 pending 事件发布到 RabbitMQ fanout exchange，consumer 幂等消费并执行记忆抽取/摘要；失败按次数退避，超过上限进入 DLQ。Coordinator/专家/服务间调用统一透传 `X-Request-Id`，各服务暴露 `/health`、`/ready`、`/internal/metrics` 与 `/internal/outbox/stats`。

**Tech Stack:** Python 3.11、FastAPI、aio-pika、RabbitMQ 3、SQLAlchemy async、PostgreSQL、pytest/pytest-asyncio。

---

## 文件结构与职责

| 文件 | 职责 |
|---|---|
| `agent/app/memory/models.py` | 新增 `OutboxEvent`、`ConsumedEvent` |
| `agent/migrations/versions/<rev>_outbox.py` | `agent_outbox` + `agent_event_consumed` 迁移 |
| `agent/app/memory/outbox_repository.py` | outbox 入队、取 pending、标记 published/failed、统计 |
| `agent/app/memory/event_broker.py` | RabbitMQ fanout exchange、主队列、DLQ、发布 |
| `agent/app/memory/outbox_publisher.py` | pending outbox 轮询发布与退避重试 |
| `agent/app/memory/event_consumer.py` | RabbitMQ 消费、3 次重试、DLQ、消费幂等 |
| `agent/app/memory/events.py` | `conversation.completed` 事件处理（抽取/摘要） |
| `agent/app/memory/event_runtime.py` | publisher/consumer 生命周期，供 Memory lifespan 启停 |
| `agent/services/memory/api_chat.py` | `complete` 按开关写 outbox 或 legacy agent_job |
| `agent/services/common/request_context.py` | `X-Request-Id` ContextVar 与中间件 |
| `agent/services/common/metrics.py` | 进程内计数器 |
| `agent/services/common/observability.py` | `/health`、`/ready`、`/internal/metrics` 与中间件安装 |
| 各服务 `main.py` | 安装可观测性；Memory/Coordinator 自定义 ready 检查 |
| 启动脚本、`.env.example`、`README.md`、`scripts/phase3_smoke.py` | RabbitMQ 启动与验证 |

## 关键契约

- Outbox 事件类型：`conversation.completed`。
- 事件体：`{"eventId": "<outbox id>", "eventType": "conversation.completed", "aggregateId": "<conversation id>", "payload": {"userId": 7, "assistantMessageId": 123, "shouldSummarize": true}}`。
- `rabbitmq_enabled=false` 时保持 Phase 2 的 `agent_job` 行为，便于测试/降级；启用时写 outbox。
- Exchange：`agent.events`（fanout，durable）；主队列：`agent.events.memory`；死信队列：`agent.events.dlq`。
- 发布失败：outbox attempts +1，30/60/90 秒退避，3 次后 `failed`。
- 消费失败：进程内重试 3 次（1/2/3 秒），仍失败发布到 DLQ 并 ack。
- 消费幂等：`agent_event_consumed.event_id` 唯一；重复事件直接跳过。
- 请求 ID：入站 `X-Request-Id` 优先，缺失生成 32 位 hex；ServiceClient 自动沿用当前上下文。
- `/health` 进程存活；`/ready` 依赖检查；`/internal/metrics` 返回计数器；`/internal/outbox/stats` 返回各状态数量。

---

### Task 0: 建立 Phase 3 分支并确认基线

- [ ] **Step 1: 建分支**

```bash
cd C:/Users/86189/Desktop/yuedong/agent
git checkout master
git pull --ff-only
git checkout -b feature/multi-agent-phase3
```

- [ ] **Step 2: 基线测试**

```bash
.venv/Scripts/python.exe -m pytest -q
```

Expected: `150 passed`。

---

### Task 1: Outbox 模型、迁移与仓储

**Files:**
- Modify: `agent/app/memory/models.py`
- Create: `agent/migrations/versions/e3f4a5b6c7d8_outbox.py`
- Create: `agent/app/memory/outbox_repository.py`
- Test: `agent/tests/services/test_outbox_repository.py`
- Modify: `agent/tests/conftest.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_outbox_repository.py`:

```python
"""Outbox 仓储测试：入队、取 pending、发布/失败标记与统计。"""

import asyncio

from sqlalchemy import delete

from app.db import SessionLocal
from app.memory.models import ConsumerEvent, OutboxEvent
from app.memory.outbox_repository import OutboxRepository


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
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_outbox_repository.py -q
```

Expected: FAIL，`ImportError: cannot import name 'ConsumerEvent'`。

- [ ] **Step 3: 修改 `app/memory/models.py`**

在 `AgentJob` 后加入：

```python
class OutboxEvent(Base):
    """事务性 outbox：助手消息完成后待发布的事件。"""

    __tablename__ = "agent_outbox"
    __table_args__ = (
        Index("idx_outbox_poll", "status", "next_retry_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str | None] = mapped_column(String(64))
    payload_json: Mapped[Any] = mapped_column(JSONB, nullable=False)
    # pending / published / failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConsumerEvent(Base):
    """消费幂等表：同一 event_id 只处理一次。"""

    __tablename__ = "agent_event_consumed"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    consumed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
```

- [ ] **Step 4: 新建迁移 `agent/migrations/versions/e3f4a5b6c7d8_outbox.py`**

```python
"""agent_outbox 与 agent_event_consumed。"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, Sequence[str], None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_outbox",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("aggregate_id", sa.String(64)),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
    )
    op.create_index("idx_outbox_poll", "agent_outbox", ["status", "next_retry_at"])

    op.create_table(
        "agent_event_consumed",
        sa.Column("event_id", sa.String(64), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("agent_event_consumed")
    op.drop_index("idx_outbox_poll", table_name="agent_outbox")
    op.drop_table("agent_outbox")
```

- [ ] **Step 5: 新建 `app/memory/outbox_repository.py`**

```python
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
```

- [ ] **Step 6: 更新 `tests/conftest.py` 清理表**

导入 `ConsumerEvent, OutboxEvent`，在清理循环最前面加：

```python
        for model in (
                ConsumerEvent,
                OutboxEvent,
                AgentJob,
                ...
```

- [ ] **Step 7: 运行迁移与测试**

```bash
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m pytest tests/services/test_outbox_repository.py -q
```

Expected: 迁移成功；测试通过。

- [ ] **Step 8: 提交**

```bash
git add app/memory/models.py app/memory/outbox_repository.py migrations/versions/e3f4a5b6c7d8_outbox.py tests/services/test_outbox_repository.py tests/conftest.py
git commit -m "feat: 增加事务性 outbox 与消费幂等表"
```

---

### Task 2: RabbitMQ broker、publisher、consumer 与配置

**Files:**
- Modify: `agent/app/config.py`
- Modify: `agent/pyproject.toml`（已在准备阶段加入 aio-pika）
- Create: `agent/app/memory/event_broker.py`
- Create: `agent/app/memory/outbox_publisher.py`
- Create: `agent/app/memory/event_consumer.py`
- Create: `agent/app/memory/events.py`
- Create: `agent/app/memory/event_runtime.py`
- Test: `agent/tests/services/test_event_runtime.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_event_runtime.py`:

```python
"""事件运行时测试：发布事件体、消费幂等、DLQ 分支（不连真实 RabbitMQ）。"""

import httpx
import pytest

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
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_event_runtime.py -q
```

Expected: FAIL，模块不存在。

- [ ] **Step 3: 修改 `app/config.py`**

在 `memory_consolidate_interval_seconds` 后加入：

```python
    # RabbitMQ / outbox：本地开发可关闭，启用后 complete 写 outbox 而不是 agent_job
    rabbitmq_enabled: bool = False
    rabbitmq_url: str = "amqp://guest:guest@127.0.0.1:5672/"
    rabbitmq_exchange: str = "agent.events"
    rabbitmq_queue: str = "agent.events.memory"
    rabbitmq_dlq: str = "agent.events.dlq"
    outbox_poll_seconds: float = 2.0
    outbox_batch_size: int = 20
    outbox_max_attempts: int = 3
```

- [ ] **Step 4: 新建 `app/memory/events.py`**

```python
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
```

- [ ] **Step 5: 新建 `app/memory/event_broker.py`**

```python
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
        await self.exchange.publish(message, routing_key="")

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None
            self.channel = None
            self.exchange = None
```

- [ ] **Step 6: 新建 `app/memory/outbox_publisher.py`**

```python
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
```

- [ ] **Step 7: 新建 `app/memory/event_consumer.py`**

```python
"""RabbitMQ consumer：消费 conversation.completed，失败重试 3 次后进 DLQ。"""

import asyncio
import json
import logging
from typing import Any

import aio_pika

from ..config import settings
from .events import is_consumed, process_event

logger = logging.getLogger(__name__)


class EventConsumer:
    def __init__(self, consumer_name: str = "memory") -> None:
        self.consumer_name = consumer_name
        self.connection = None
        self.channel = None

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
            except json.JSONDecodeError:
                logger.exception("事件体不是 JSON")
                return
            await self.handle_body(body)

    async def handle_body(self, body: dict[str, Any], message=None) -> None:
        event_id = str(body.get("eventId") or "")
        if await is_consumed(event_id):
            return
        last_error = ""
        for attempt in range(3):
            try:
                await process_event(body)
                return
            except Exception as exc:
                last_error = str(exc)
                logger.exception("事件消费失败 attempt=%s event=%s", attempt + 1, event_id)
                if attempt < 2:
                    await asyncio.sleep(attempt + 1)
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
```

- [ ] **Step 8: 新建 `app/memory/event_runtime.py`**

```python
"""事件运行时：按开关启动 publisher 与 consumer，供 Memory lifespan 管理。"""

import asyncio
import logging

from ..config import settings
from .event_broker import RabbitMQBroker
from .event_consumer import EventConsumer
from .outbox_publisher import OutboxPublisher

logger = logging.getLogger(__name__)


class EventRuntime:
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
```

- [ ] **Step 9: 运行测试**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_event_runtime.py -q
```

Expected: 通过（Fake broker 不连接真实 RabbitMQ）。

- [ ] **Step 10: 提交**

```bash
git add app/config.py app/memory/event_broker.py app/memory/outbox_publisher.py app/memory/event_consumer.py app/memory/events.py app/memory/event_runtime.py tests/services/test_event_runtime.py pyproject.toml uv.lock
git commit -m "feat: 增加 RabbitMQ outbox 发布与消费运行时"
```

---

### Task 3: complete 写 outbox、Memory lifespan 启动事件运行时

**Files:**
- Modify: `agent/services/memory/api_chat.py`
- Modify: `agent/services/memory/main.py`
- Test: `agent/tests/services/test_memory_chat.py`

- [ ] **Step 1: 写失败测试**

在 `agent/tests/services/test_memory_chat.py` 追加：

```python
def test_complete_writes_outbox_when_rabbit_enabled(memory_client, monkeypatch):
    """启用 RabbitMQ 时，complete 写 outbox，不再投递 memory_extract/summary job。"""
    from app.config import settings
    from app.memory.models import OutboxEvent
    from sqlalchemy import select

    monkeypatch.setattr(settings, "rabbitmq_enabled", True)
    conversation = memory_client.post(
        "/internal/conversations",
        json={"userId": 999999, "title": "outbox"},
    ).json()
    prepared = memory_client.post(
        "/internal/chat/prepare",
        json={"userId": 999999, "message": "你好", "conversationId": conversation["id"]},
    ).json()
    memory_client.post(
        "/internal/chat/complete",
        json={
            "userId": 999999,
            "conversationId": conversation["id"],
            "content": "你好",
            "status": "completed",
            "steps": [],
            "leaseToken": prepared["leaseToken"],
        },
    )

    async def _check():
        from app.db import SessionLocal
        async with SessionLocal() as session:
            rows = list(await session.scalars(
                select(OutboxEvent).where(OutboxEvent.aggregate_id == conversation["id"])
            ))
            return rows

    rows = memory_client.portal.call(_check)
    assert len(rows) == 1
    assert rows[0].event_type == "conversation.completed"
    assert rows[0].payload_json["userId"] == 999999
```

> 该测试依赖 `memory_client` 的 TestClient portal；与现有测试风格一致。

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_memory_chat.py::test_complete_writes_outbox_when_rabbit_enabled -q
```

Expected: FAIL，`OutboxEvent` 行数为 0。

- [ ] **Step 3: 修改 `services/memory/api_chat.py` 的 `_enqueue_post_chat`**

导入：

```python
from app.config import settings
from app.memory.outbox_repository import OutboxRepository
```

把 `_enqueue_post_chat` 改为：

```python
async def _enqueue_post_chat(
        session: AsyncSession,
        conversation: Conversation,
        assistant: Message,
) -> None:
    """投递后置处理：启用 RabbitMQ 时写 outbox，否则保持 agent_job 兼容路径。"""
    every = max(2, settings.summary_every_messages)
    should_summarize = assistant.seq >= every and assistant.seq % every == 0

    if settings.rabbitmq_enabled:
        await OutboxRepository.enqueue(
            session,
            "conversation.completed",
            conversation.id,
            {
                "userId": conversation.user_id,
                "assistantMessageId": assistant.id,
                "shouldSummarize": should_summarize,
            },
        )
        return

    await JobRepository.enqueue(
        session,
        "memory_extract",
        conversation.user_id,
        conversation.id,
        {"assistant_message_id": assistant.id},
    )
    if should_summarize:
        await JobRepository.enqueue(
            session,
            "summary",
            conversation.user_id,
            conversation.id,
            {},
        )
```

- [ ] **Step 4: 修改 `services/memory/main.py` lifespan**

导入 `EventRuntime`，增加全局 `_event_runtime`；lifespan 中：

```python
from app.memory.event_runtime import EventRuntime

_event_runtime: EventRuntime | None = None
```

在 worker 启动后：

```python
    global _worker_task, _ingest_task, _event_runtime
    if settings.rabbitmq_enabled:
        _event_runtime = EventRuntime()
        await _event_runtime.start()
```

finally 中：

```python
        if _event_runtime is not None:
            await _event_runtime.stop()
            _event_runtime = None
```

- [ ] **Step 5: 运行目标测试与全量测试**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_memory_chat.py -q
.venv/Scripts/python.exe -m pytest -q
```

Expected: 全部通过（默认 rabbitmq_enabled=false，既有 job 测试不变）。

- [ ] **Step 6: 提交**

```bash
git add services/memory/api_chat.py services/memory/main.py tests/services/test_memory_chat.py
git commit -m "feat: complete 写入 outbox 并启动事件运行时"
```

---

### Task 4: 请求 ID、指标、健康/就绪与 outbox stats

**Files:**
- Create: `agent/services/common/request_context.py`
- Create: `agent/services/common/metrics.py`
- Create: `agent/services/common/observability.py`
- Modify: `agent/services/common/http.py`
- Create: `agent/services/memory/api_events.py`
- Modify: all service `main.py` and `app/main.py`
- Test: `agent/tests/services/test_observability.py`
- Test: `agent/tests/services/test_common_http.py`（补充请求 ID 断言）

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_observability.py`:

```python
"""可观测性测试：请求 ID 透传、metrics、health/ready、outbox stats。"""

import httpx

from app.config import settings
from services.common.request_context import current_request_id, set_request_id
from services.common.http import ServiceClient


def test_service_client_uses_context_request_id():
    token = set_request_id("req-123")
    try:
        client = ServiceClient("http://memory")
        assert client.headers()["X-Request-Id"] == "req-123"
        assert current_request_id() == "req-123"
    finally:
        from services.common.request_context import reset_request_id
        reset_request_id(token)


def test_metrics_snapshot():
    from services.common.metrics import metrics

    metrics.inc("unit_test_total", {"kind": "demo"})
    snapshot = metrics.snapshot()
    assert any(key.startswith("unit_test_total") for key in snapshot)
```

在 `agent/tests/services/test_memory_api.py` 或新增 `test_observability_routes.py` 中：

```python
def test_memory_health_ready_metrics(memory_client):
    assert memory_client.get("/health").status_code == 200
    ready = memory_client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "UP"
    metrics = memory_client.get("/internal/metrics")
    assert metrics.status_code == 200
    assert "http_requests_total" in metrics.json()["counters"]


def test_outbox_stats(memory_client):
    response = memory_client.get("/internal/outbox/stats")
    assert response.status_code == 200
    assert "counts" in response.json()
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_observability.py -q
```

Expected: 模块/路由不存在。

- [ ] **Step 3: 新建 `services/common/request_context.py`**

```python
"""请求 ID 上下文与 HTTP 中间件。"""

import uuid
from contextvars import ContextVar, Token

from fastapi import Request

_request_id: ContextVar[str] = ContextVar("request_id", default="")


def set_request_id(value: str) -> Token:
    return _request_id.set(value)


def reset_request_id(token: Token) -> None:
    _request_id.reset(token)


def current_request_id() -> str:
    return _request_id.get() or ""


def request_id(value: str | None = None) -> str:
    return value or current_request_id() or uuid.uuid4().hex


async def request_context_middleware(request: Request, call_next):
    rid = request_id(request.headers.get("X-Request-Id"))
    token = set_request_id(rid)
    try:
        response = await call_next(request)
    finally:
        reset_request_id(token)
    response.headers["X-Request-Id"] = rid
    return response
```

- [ ] **Step 4: 修改 `services/common/http.py`**

```python
from .request_context import request_id
```

删除本地 `request_id` 函数，`headers` 中继续调用导入的 `request_id`。

- [ ] **Step 5: 新建 `services/common/metrics.py`**

```python
"""进程内计数器：给 /internal/metrics 与日志提供轻量指标。"""

import json
from collections import Counter
from typing import Any


class Metrics:
    def __init__(self) -> None:
        self._counters: Counter[str] = Counter()

    def inc(self, name: str, labels: dict[str, Any] | None = None, value: int = 1) -> None:
        suffix = f"|{json.dumps(labels, sort_keys=True, ensure_ascii=False)}" if labels else ""
        self._counters[name + suffix] += value

    def snapshot(self) -> dict[str, int]:
        return dict(sorted(self._counters.items()))


metrics = Metrics()
```

- [ ] **Step 6: 新建 `services/common/observability.py`**

```python
"""各服务共用的 health/ready/metrics 与请求上下文中间件。"""

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, FastAPI, Request

from services.common.auth import require_internal_token
from services.common.metrics import metrics
from services.common.request_context import request_context_middleware

ReadyCheck = Callable[[], Awaitable[None]]


def observability_router(service: str, ready_check: ReadyCheck | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    async def health() -> dict:
        return {"status": "UP", "service": service}

    @router.get("/ready")
    async def ready() -> dict:
        if ready_check is not None:
            await ready_check()
        return {"status": "UP", "service": service}

    @router.get("/internal/metrics")
    async def metrics_endpoint(_: None = Depends(require_internal_token)) -> dict:
        return {"service": service, "counters": metrics.snapshot()}

    return router


async def _metrics_middleware(request: Request, call_next):
    response = await call_next(request)
    metrics.inc("http_requests_total", {
        "service": request.app.title,
        "method": request.method,
        "status": response.status_code,
    })
    return response


def install_observability(
        app: FastAPI,
        service: str,
        ready_check: ReadyCheck | None = None,
) -> None:
    app.middleware("http")(request_context_middleware)
    app.middleware("http")(_metrics_middleware)
    app.include_router(observability_router(service, ready_check))
```

> FastAPI/Starlette 中间件注册顺序是后注册先执行；这里先 request context 再 metrics，实际 metrics 外层，方便统计全部请求。

- [ ] **Step 7: 新建 `services/memory/api_events.py`**

```python
"""Outbox 观测接口：/internal/outbox/stats。"""

from fastapi import APIRouter, Depends

from app.db import SessionLocal
from app.memory.outbox_repository import OutboxRepository
from services.common.auth import require_internal_token

router = APIRouter(prefix="/internal", tags=["events"])


@router.get("/outbox/stats")
async def outbox_stats(_: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        return {"counts": await OutboxRepository.stats(session)}
```

- [ ] **Step 8: 各服务安装可观测性**

- `services/memory/main.py`：导入 `install_observability`、`Outbox` stats router；在 app 创建后调用：

```python
async def _db_ready() -> None:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))

install_observability(app, "memory", _db_ready)
app.include_router(events_router)
```

- `services/data/main.py`、`safety/main.py`、`training/main.py`、`general/main.py`：`install_observability(app, "data"/...)`。
- `app/main.py`（Coordinator）：新增 ready 检查：

```python
async def _deps_ready() -> None:
    await memory_client.get("/internal/health", timeout=2.0)

install_observability(app, "coordinator", _deps_ready)
```

- [ ] **Step 9: 运行测试**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_observability.py tests/services/test_common_http.py -q
.venv/Scripts/python.exe -m pytest -q
```

Expected: 全部通过。

- [ ] **Step 10: 提交**

```bash
git add services/common/request_context.py services/common/metrics.py services/common/observability.py services/common/http.py services/memory/api_events.py services/memory/main.py services/data/main.py services/safety/main.py services/training/main.py services/general/main.py app/main.py tests/services/test_observability.py tests/services/test_common_http.py
git commit -m "feat: 增加请求追踪、指标与健康就绪检查"
```

---

### Task 5: RabbitMQ 启动、环境变量、README 与 Phase 3 smoke

**Files:**
- Modify: `agent/.env.example`
- Modify: `agent/start-agent.bat`
- Modify: `start-services.bat`
- Modify: `README.md`
- Create: `agent/scripts/phase3_smoke.py`

- [ ] **Step 1: 写 smoke**

Create `agent/scripts/phase3_smoke.py`：

```python
"""Phase 3 冒烟：健康/就绪、请求 ID、metrics、outbox stats、RabbitMQ 可达性。

不调用 LLM，不创建真实消息，避免产生费用。
"""

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings

COORDINATOR = "http://127.0.0.1:8090"
INTERNAL_HEADERS = {"X-Internal-Token": settings.internal_token}
TIMEOUT = 10.0
failures: list[str] = []


def _check(name: str, response: httpx.Response) -> None:
    print(f"{name}: {response.status_code}")
    if response.status_code != 200:
        failures.append(f"{name} 期望 200，实际 {response.status_code}: {response.text}")


def main() -> int:
    try:
        for name, port in (("memory", 8092), ("data", 8093), ("safety", 8094),
                           ("training", 8095), ("general", 8096)):
            _check(f"{name} health", httpx.get(f"http://127.0.0.1:{port}/health", timeout=TIMEOUT))
            _check(f"{name} ready", httpx.get(f"http://127.0.0.1:{port}/ready", timeout=TIMEOUT))

        health = httpx.get(f"{COORDINATOR}/agent/health", timeout=TIMEOUT)
        _check("coordinator health", health)
        if health.status_code == 200 and health.json().get("memory") != "UP":
            failures.append(f"memory 非 UP：{health.text}")

        ready = httpx.get(f"{COORDINATOR}/ready", timeout=TIMEOUT)
        _check("coordinator ready", ready)

        traced = httpx.get(f"{COORDINATOR}/health", headers={"X-Request-Id": "smoke-req-1"}, timeout=TIMEOUT)
        _check("request id echo", traced)
        if traced.headers.get("X-Request-Id") != "smoke-req-1":
            failures.append("X-Request-Id 未回显")

        metrics = httpx.get("http://127.0.0.1:8092/internal/metrics", headers=INTERNAL_HEADERS, timeout=TIMEOUT)
        _check("metrics", metrics)
        if metrics.status_code == 200 and "http_requests_total" not in metrics.json()["counters"]:
            failures.append("metrics 缺少 http_requests_total")

        stats = httpx.get("http://127.0.0.1:8092/internal/outbox/stats", headers=INTERNAL_HEADERS, timeout=TIMEOUT)
        _check("outbox stats", stats)
        if stats.status_code == 200 and "counts" not in stats.json():
            failures.append("outbox stats 缺少 counts")

        rabbit = httpx.get("http://127.0.0.1:15672/api/overview", auth=("guest", "guest"), timeout=TIMEOUT)
        print("rabbitmq management:", rabbit.status_code)
        if rabbit.status_code != 200:
            failures.append(f"RabbitMQ management 不可用：{rabbit.status_code}")
    finally:
        pass

    if failures:
        print("FAIL")
        for item in failures:
            print("-", item)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: `.env.example`**

在 RabbitMQ 段落加入：

```text
# RABBITMQ_ENABLED：启用后 complete 写 outbox，由 publisher/consumer 异步处理
RABBITMQ_ENABLED=true
RABBITMQ_URL=amqp://guest:guest@127.0.0.1:5672/
RABBITMQ_EXCHANGE=agent.events
RABBITMQ_QUEUE=agent.events.memory
RABBITMQ_DLQ=agent.events.dlq
OUTBOX_POLL_SECONDS=2
OUTBOX_BATCH_SIZE=20
OUTBOX_MAX_ATTEMPTS=3
```

- [ ] **Step 3: 启动脚本**

在 `agent/start-agent.bat` 的 Memory 启动前加入：

```bat
docker start yuedong-rabbitmq >nul 2>&1
timeout /t 4 /nobreak >nul
```

Memory 启动命令加 `set RABBITMQ_ENABLED=true&&`。

在根目录 `start-services.bat` 的 PG 启动后加入：

```bat
docker start yuedong-rabbitmq >nul 2>&1
timeout /t 4 /nobreak >nul
REM Memory 需要 outbox/RabbitMQ；start-services 启动 Memory 时设置 RABBITMQ_ENABLED=true
```

- [ ] **Step 4: README**

服务表/架构图加入 RabbitMQ；启动文档加入容器创建命令：

```bash
docker run -d --name yuedong-rabbitmq -p 5672:5672 -p 15672:15672 \
  rabbitmq:3-management
```

说明 Phase 3：
- complete 在 RabbitMQ 启用时写 `agent_outbox`，publisher/consumer 异步处理；
- 失败退避、3 次后 DLQ；
- `/health`、`/ready`、`/internal/metrics`、`/internal/outbox/stats`；
- 请求 ID 贯穿。

- [ ] **Step 5: 启动并验证**

```bash
docker start yuedong-rabbitmq
cd C:/Users/86189/Desktop/yuedong/agent
# 用 RABBITMQ_ENABLED=true 启动 Memory；其余服务按 Phase 2 启动
.venv/Scripts/python.exe scripts/phase3_smoke.py
```

Expected: health/ready/metrics/outbox stats 200，请求 ID 回显，RabbitMQ management 200，PASS。

- [ ] **Step 6: 全量测试与提交**

```bash
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m compileall -q app services scripts tests
git add .env.example start-agent.bat ../start-services.bat ../README.md scripts/phase3_smoke.py
git commit -m "docs: 完成 Phase 3 启动与端到端验证"
```

---

### Task 6: 最终评审、修复与合并

- [ ] **Step 1: 派最终评审**

重点：
- outbox 与助手消息同事务；RabbitMQ 禁用时兼容 agent_job；
- publisher 退避/DLQ/失败状态；consumer 幂等、重试与 DLQ；
- 请求 ID 是否贯穿 Coordinator→Expert→Memory；metrics/health/ready 是否可用；
- 是否有未提交文件；RabbitMQ 关闭时服务仍能启动。

- [ ] **Step 2: 修复并复跑**

```bash
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe scripts/phase3_smoke.py
```

- [ ] **Step 3: 合并**

```bash
cd C:/Users/86189/Desktop/yuedong
git checkout master
git merge --no-ff feature/multi-agent-phase3 -m "合并 Phase 3：Outbox 与可观测性"
.venv/Scripts/python.exe -m pytest -q
git branch -d feature/multi-agent-phase3
```

不自动推送，等用户确认。

---

## 自检

- **设计覆盖**：outbox（Task 1/3）、RabbitMQ publisher/consumer/DLQ（Task 2）、幂等（Task 1/2）、请求 ID（Task 4）、metrics/health/ready（Task 4）、spool/启动（Task 5）均有任务。
- **兼容**：默认 `rabbitmq_enabled=false`，旧 `agent_job` 流程和测试不变；启用后才走 outbox。
- **类型一致**：事件体 `eventId/eventType/aggregateId/payload` 在 publisher、consumer、测试中一致；Outbox 状态 `pending/published/failed` 一致。
- **无占位符**：每个任务给出文件、测试、命令和实现代码。
