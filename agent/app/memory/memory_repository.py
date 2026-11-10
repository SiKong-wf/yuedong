"""长期记忆仓储：向量召回 + 混合重排 + 版本历史 + 软删除。

在架构中的角色：L2 长期记忆的读写出口。写入由 extractor 驱动（同 key 覆盖并留旧版本），
读取由 context 在每轮对话前调用，召回时会顺带更新访问统计。

被谁调用：memory/context.py、memory/extractor.py、memory/consolidation.py、
memory/maintenance.py、services/memory/api_memory.py（列表与删除）。
依赖：models.Memory / MemoryHistory。
"""

from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Memory, MemoryHistory, utcnow


class MemoryRepository:
    """长期记忆读写。"""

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
            expires_at: datetime | None = None,
            canonical_key: str | None = None,
            canonical_source: str | None = None,
    ) -> Memory:
        """按 (user_id, canonical_key) 新增或更新记忆。

        canonical_key 为空时回退到旧的 memory_key 精确匹配，兼容脚本/旧调用。
        更新时先把旧值写入 agent_memory_history 再覆盖，version +1，状态重置为 active，
        这样“忘记后又重新提到”的记忆能复活。只 flush 不 commit，由调用方控制事务。
        """
        now = utcnow()
        memory = None
        if canonical_key:
            # 优先复用 active 行；没有则找最近一条历史行（deleted/superseded）复活
            memory = await session.scalar(
                select(Memory)
                .where(
                    Memory.user_id == user_id,
                    Memory.canonical_key == canonical_key,
                    Memory.status == "active",
                )
                .limit(1)
            )
            if memory is None:
                memory = await session.scalar(
                    select(Memory)
                    .where(
                        Memory.user_id == user_id,
                        Memory.canonical_key == canonical_key,
                    )
                    .order_by(Memory.updated_at.desc())
                    .limit(1)
                )
        else:
            memory = await session.scalar(
                select(Memory).where(
                    Memory.user_id == user_id,
                    Memory.memory_key == memory_key,
                )
            )

        if memory is None:
            memory = Memory(
                user_id=user_id,
                memory_key=memory_key,
                canonical_key=canonical_key,
                canonical_source=canonical_source,
                memory_type=memory_type,
                value=value,
                confidence=confidence,
                version=1,
                status="active",
                embedding=embedding,
                source_conversation_id=source_conversation_id,
                source_message_id=source_message_id,
                valid_from=valid_from or now,
                expires_at=expires_at,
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
        # memory_key 保留首次写入的原始命名；canonical_key 才是身份
        memory.canonical_key = canonical_key or memory.canonical_key
        memory.canonical_source = canonical_source or memory.canonical_source
        memory.value = value
        memory.confidence = confidence
        memory.version += 1
        memory.status = "active"
        memory.embedding = embedding
        memory.source_conversation_id = source_conversation_id
        memory.source_message_id = source_message_id
        memory.valid_from = valid_from or now
        memory.expires_at = expires_at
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
            track_access: bool = True,
    ) -> list[dict[str, Any]]:
        """HNSW 召回候选，再用新鲜度/访问频率/置信度重排。

        track_access=True 时更新访问统计（聊天注入上下文）；
        抽取/forget 的候选召回必须传 False，避免污染频率排序。
        返回按综合得分倒序的前 top_k 条（含 distance/score/valid_from 等字段），
        阈值过滤由调用方负责。
        """
        await session.execute(text(f"SET LOCAL hnsw.ef_search = {max(1, min(ef_search, 1000))}"))
        await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        # 让规划器优先按 HNSW 的距离顺序扫描，而不是 btree + Sort 做暴力排序
        await session.execute(text("SET LOCAL enable_sort = off"))

        distance = Memory.embedding.cosine_distance(query_embedding).label("distance")
        # 先多召回一些候选（4 倍，夹在 12~50），给重排留出空间
        candidate_k = max(12, min(top_k * 4, 50))
        stmt = (
            select(Memory, distance)
            .where(
                Memory.user_id == user_id,
                Memory.status == "active",
                Memory.embedding.is_not(None),
            )
            .order_by(distance)
            .limit(candidate_k)
        )
        rows = (await session.execute(stmt)).all()

        now = utcnow()
        ranked: list[tuple[float, float, Memory]] = []
        for memory, distance_value in rows:
            # 权重偏语义：用户说“膝盖疼”时要能召回“避免深蹲”这类不同措辞的记忆
            semantic = max(0.0, 1.0 - float(distance_value))
            last_used = memory.last_accessed_at or memory.valid_from or memory.created_at
            days = max(0.0, (now - last_used).total_seconds() / 86400)
            recency = 1.0 / (1.0 + days / 90.0)
            frequency = min(1.0, (memory.access_count or 0) / 10.0)
            confidence = float(memory.confidence)
            score = (
                0.65 * semantic
                + 0.20 * recency
                + 0.10 * confidence
                + 0.05 * frequency
            )
            ranked.append((score, float(distance_value), memory))

        ranked.sort(key=lambda item: item[0], reverse=True)
        selected = ranked[:max(1, min(top_k, 20))]
        # 只有真正注入聊天上下文的记忆才计入访问统计，避免候选集污染新鲜度
        if track_access:
            for _, _, memory in selected:
                memory.access_count = (memory.access_count or 0) + 1
                memory.last_accessed_at = now
            await session.flush()

        return [
            {
                "id": memory.id,
                "memory_key": memory.memory_key,
                "canonical_key": memory.canonical_key or memory.memory_key,
                "memory_type": memory.memory_type,
                "value": memory.value,
                "confidence": float(memory.confidence),
                "valid_from": memory.valid_from.isoformat(),
                "expires_at": memory.expires_at.isoformat() if memory.expires_at else None,
                "distance": distance_value,
                "score": score,
            }
            for score, distance_value, memory in selected
        ]

    @staticmethod
    async def list_active(
            session: AsyncSession,
            user_id: int,
            limit: int = 100,
    ) -> list[Memory]:
        """列出用户 active 状态的记忆，最近更新的在前。"""
        stmt = (
            select(Memory)
            .where(Memory.user_id == user_id, Memory.status == "active")
            .order_by(Memory.updated_at.desc())
            .limit(max(1, min(limit, 200)))
        )
        return list(await session.scalars(stmt))

    @staticmethod
    async def list_keys(
            session: AsyncSession,
            user_id: int,
            limit: int = 200,
    ) -> list[dict[str, Any]]:
        """返回紧凑的 active 记忆身份列表，供抽取提示词展示已有 key。"""
        stmt = (
            select(Memory.canonical_key, Memory.memory_key, Memory.memory_type)
            .where(Memory.user_id == user_id, Memory.status == "active")
            .order_by(Memory.updated_at.desc())
            .limit(max(1, min(limit, 500)))
        )
        rows = (await session.execute(stmt)).all()
        return [
            {
                "canonical_key": canonical_key or memory_key,
                "memory_key": memory_key,
                "memory_type": memory_type,
            }
            for canonical_key, memory_key, memory_type in rows
        ]

    @staticmethod
    async def delete_by_key(session: AsyncSession, user_id: int, memory_key: str) -> bool:
        """按原始 memory_key 软删除，保留给旧调用/精确 key 场景。"""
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
    async def delete_by_canonical(session: AsyncSession, user_id: int, canonical_key: str) -> bool:
        """按 canonical_key 软删除，返回是否命中。"""
        memory = await session.scalar(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.canonical_key == canonical_key,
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
        """按 id 软删除（用户在前端手动删除），返回是否命中。"""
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
