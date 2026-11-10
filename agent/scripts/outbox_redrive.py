"""把 failed 的 outbox 事件重置为 pending，便于 broker 恢复后重新发布。

用法：`uv run python scripts/outbox_redrive.py`。只改 outbox 状态，不调用 LLM，
也不直接操作 RabbitMQ；publisher 下一轮会自动拾取。
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import update

from app.db import SessionLocal
from app.memory.models import OutboxEvent, utcnow


async def main() -> None:
    async with SessionLocal() as session:
        result = await session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.status == "failed")
            .values(
                status="pending",
                attempts=0,
                next_retry_at=utcnow(),
                last_error=None,
            )
        )
        await session.commit()
        print(f"requeued={result.rowcount or 0}")


if __name__ == "__main__":
    asyncio.run(main())
