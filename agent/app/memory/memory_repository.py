from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Memory, MemoryHistory, utcnow


class MemoryRepository:
    @staticmethod
    async def upsert(
            session: AsyncSession,
            user_id: int,
            memory_key: str,
            memory_type: str,
            value: str,
            embedding: list[float] | None = None,
            confidence: float = 0.80,
            source_conversation_id: str | None = None,
            source_message_id: int | None = None,
            valid_from: datetime | None = None,
    ) -> Memory:
        memory = await session.scalar(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.memory_key == memory_key,
            )
        )
        now = utcnow()
        if memory is None:
            memory = Memory(
                user_id=user_id,
                memory_key=memory_key,
                memory_type=memory_type,
                value=value,
                confidence=confidence,
                version=1,
                status="active",
                embedding=embedding,
                source_conversation_id=source_conversation_id,
                source_message_id=source_message_id,
                valid_from=valid_from or now,
                created_at=now,
                updated_at=now,
            )
            session.add(memory)
            await session.flush()
            return memory

        session.add(MemoryHistory(
            memory_id=memory.id,
            user_id=user_id,
            version=memory.version,
            value=memory.value,
            confidence=memory.confidence,
            source_conversation_id=memory.source_conversation_id,
            source_message_id=memory.source_message_id,
            created_at=now,
        ))
        memory.memory_type = memory_type
        memory.value = value
        memory.confidence = confidence
        memory.version += 1
        memory.status = "active"
        memory.embedding = embedding
        memory.source_conversation_id = source_conversation_id
        memory.source_message_id = source_message_id
        memory.valid_from = valid_from or now
        memory.updated_at = now
        await session.flush()
        return memory

    @staticmethod
    async def search(
            session: AsyncSession,
            user_id: int,
            query_embedding: list[float],
            top_k: int = 5,
            ef_search: int = 40,
    ) -> list[dict[str, Any]]:
        """使用 pgvector HNSW 索引做余弦近邻检索，不做全表暴力扫描。"""
        await session.execute(text(f"SET LOCAL hnsw.ef_search = {max(1, min(ef_search, 1000))}"))
        await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        # 让规划器优先按 HNSW 的距离顺序扫描，而不是 btree + Sort 做暴力排序
        await session.execute(text("SET LOCAL enable_sort = off"))

        distance = Memory.embedding.cosine_distance(query_embedding).label("distance")
        stmt = (
            select(Memory, distance)
            .where(
                Memory.user_id == user_id,
                Memory.status == "active",
                Memory.embedding.is_not(None),
            )
            .order_by(distance)
            .limit(max(1, min(top_k, 20)))
        )
        rows = (await session.execute(stmt)).all()
        return [
            {
                "id": memory.id,
                "memory_key": memory.memory_key,
                "memory_type": memory.memory_type,
                "value": memory.value,
                "confidence": float(memory.confidence),
                "valid_from": memory.valid_from.isoformat(),
                "distance": float(distance_value),
            }
            for memory, distance_value in rows
        ]

    @staticmethod
    async def list_active(
            session: AsyncSession,
            user_id: int,
            limit: int = 100,
    ) -> list[Memory]:
        stmt = (
            select(Memory)
            .where(Memory.user_id == user_id, Memory.status == "active")
            .order_by(Memory.updated_at.desc())
            .limit(max(1, min(limit, 200)))
        )
        return list(await session.scalars(stmt))

    @staticmethod
    async def delete_by_key(session: AsyncSession, user_id: int, memory_key: str) -> bool:
        memory = await session.scalar(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.memory_key == memory_key,
                Memory.status == "active",
            )
        )
        if memory is None:
            return False
        memory.status = "deleted"
        memory.updated_at = utcnow()
        await session.flush()
        return True

    @staticmethod
    async def delete(session: AsyncSession, user_id: int, memory_id: int) -> bool:
        memory = await session.scalar(
            select(Memory).where(
                Memory.id == memory_id,
                Memory.user_id == user_id,
                Memory.status != "deleted",
            )
        )
        if memory is None:
            return False
        memory.status = "deleted"
        memory.updated_at = utcnow()
        await session.flush()
        return True
