import logging
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from .memory_repository import MemoryRepository
from .models import Memory, MemoryHistory, utcnow

logger = logging.getLogger(__name__)


def _cosine(left: Iterable[float], right: Iterable[float]) -> float:
    a = list(left)
    b = list(right)
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


async def consolidate_user_memories(session: AsyncSession, user_id: int) -> int:
    memories = await MemoryRepository.list_active(session, user_id, limit=200)
    groups: dict[str, list[Memory]] = {}
    for memory in memories:
        if memory.embedding is not None:
            groups.setdefault(memory.memory_type, []).append(memory)

    merged = 0
    now = utcnow()
    for items in groups.values():
        handled: set[int] = set()
        for i in range(len(items)):
            if items[i].id in handled:
                continue
            for j in range(i + 1, len(items)):
                if items[j].id in handled:
                    continue
                left, right = items[i], items[j]
                left_tokens = set(left.memory_key.split("_"))
                right_tokens = set(right.memory_key.split("_"))
                if not left_tokens & right_tokens:
                    continue
                if _cosine(left.embedding, right.embedding) < settings.memory_consolidate_threshold:
                    continue

                winner, loser = _pick_winner(left, right)
                session.add(MemoryHistory(
                    memory_id=loser.id,
                    user_id=user_id,
                    version=loser.version,
                    value=loser.value,
                    confidence=loser.confidence,
                    source_conversation_id=loser.source_conversation_id,
                    source_message_id=loser.source_message_id,
                    created_at=now,
                ))
                loser.status = "superseded"
                loser.updated_at = now
                loser.version += 1

                session.add(MemoryHistory(
                    memory_id=winner.id,
                    user_id=user_id,
                    version=winner.version,
                    value=winner.value,
                    confidence=winner.confidence,
                    source_conversation_id=winner.source_conversation_id,
                    source_message_id=winner.source_message_id,
                    created_at=now,
                ))
                winner.confidence = max(winner.confidence, loser.confidence)
                winner.updated_at = now
                winner.version += 1
                handled.add(loser.id)
                merged += 1
                logger.info(
                    "merged memory user=%s key=%s -> %s",
                    user_id,
                    loser.memory_key,
                    winner.memory_key,
                )

    if merged:
        await session.commit()
    return merged


async def consolidate_all_users(session: AsyncSession) -> int:
    user_ids = list(await session.scalars(
        select(Memory.user_id).where(Memory.status == "active").distinct()
    ))
    total = 0
    for user_id in user_ids:
        total += await consolidate_user_memories(session, int(user_id))
    return total


def _pick_winner(left: Memory, right: Memory) -> tuple[Memory, Memory]:
    left_conf = float(left.confidence)
    right_conf = float(right.confidence)
    if left_conf != right_conf:
        return (left, right) if left_conf > right_conf else (right, left)
    return (left, right) if left.updated_at >= right.updated_at else (right, left)
