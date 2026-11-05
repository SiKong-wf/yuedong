import logging
from datetime import timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..archive_store import get_archive_store
from ..config import settings
from .job_repository import JobRepository
from .models import AgentArchive, AgentJob, Conversation, Memory, MemoryHistory, utcnow

logger = logging.getLogger(__name__)


async def expire_memories(session: AsyncSession) -> int:
    now = utcnow()
    result = await session.execute(
        update(Memory)
        .where(
            Memory.status == "active",
            Memory.expires_at.is_not(None),
            Memory.expires_at <= now,
        )
        .values(status="expired", updated_at=now)
    )
    await session.commit()
    return result.rowcount or 0


async def decay_memories(session: AsyncSession) -> int:
    now = utcnow()
    decay_before = now - timedelta(days=settings.memory_decay_after_days)
    update_before = now - timedelta(days=settings.memory_decay_interval_days)
    stmt = select(Memory).where(
        Memory.status == "active",
        Memory.updated_at < update_before,
        or_(
            and_(Memory.last_accessed_at.is_(None), Memory.created_at < decay_before),
            Memory.last_accessed_at < decay_before,
        ),
    )
    memories = list(await session.scalars(stmt))
    changed = 0
    for memory in memories:
        old_confidence = float(memory.confidence)
        new_confidence = max(
            settings.memory_min_confidence_floor,
            round(old_confidence * 0.9, 2),
        )
        if new_confidence >= old_confidence:
            continue
        session.add(MemoryHistory(
            memory_id=memory.id,
            user_id=memory.user_id,
            version=memory.version,
            value=memory.value,
            confidence=memory.confidence,
            source_conversation_id=memory.source_conversation_id,
            source_message_id=memory.source_message_id,
            created_at=now,
        ))
        memory.version += 1
        memory.confidence = new_confidence
        memory.updated_at = now
        changed += 1
    if changed:
        await session.commit()
    return changed


async def archive_expired(session: AsyncSession) -> int:
    now = utcnow()
    rows = list(await session.scalars(
        select(AgentArchive).where(
            AgentArchive.status == "ready",
            AgentArchive.expires_at.is_not(None),
            AgentArchive.expires_at <= now,
        )
    ))
    store = get_archive_store()
    cleaned = 0
    for row in rows:
        try:
            store.delete(row.object_key)
            if row.manifest_key:
                store.delete(row.manifest_key)
            row.status = "deleted"
            cleaned += 1
        except Exception:
            logger.exception("归档过期清理失败 archive=%s", row.id)
    if cleaned:
        await session.commit()
    return cleaned


async def archive_idle_conversations(session: AsyncSession) -> int:
    now = utcnow()
    idle_before = now - timedelta(days=settings.archive_idle_days)
    conversations = list(await session.scalars(
        select(Conversation).where(
            Conversation.deleted_at.is_(None),
            Conversation.status == "idle",
            Conversation.last_message_at.is_not(None),
            Conversation.last_message_at < idle_before,
        ).limit(50)
    ))
    queued = 0
    for conversation in conversations:
        archived = await session.scalar(
            select(AgentArchive).where(
                AgentArchive.conversation_id == conversation.id,
                AgentArchive.status == "ready",
            ).limit(1)
        )
        if archived is not None:
            continue
        pending = await session.scalar(
            select(AgentJob).where(
                AgentJob.type == "archive_conversation",
                AgentJob.conversation_id == conversation.id,
                AgentJob.status.in_(("pending", "running")),
            ).limit(1)
        )
        if pending is not None:
            continue
        await JobRepository.enqueue(
            session,
            "archive_conversation",
            conversation.user_id,
            conversation.id,
            {},
        )
        queued += 1
    if queued:
        await session.commit()
    return queued


async def run_maintenance(session: AsyncSession) -> dict[str, int]:
    expired = await expire_memories(session)
    decayed = await decay_memories(session)
    cleaned = await archive_expired(session)
    queued = await archive_idle_conversations(session)
    logger.info(
        "maintenance expired=%s decayed=%s archives_cleaned=%s archives_queued=%s",
        expired,
        decayed,
        cleaned,
        queued,
    )
    return {
        "expired": expired,
        "decayed": decayed,
        "archives_cleaned": cleaned,
        "archives_queued": queued,
    }
