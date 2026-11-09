"""记忆与归档的周期性维护：过期、衰减、归档清理、空闲会话归档。

在架构中的角色：L2 记忆的生命周期治理，避免记忆无限膨胀、避免过时事实长期高置信度，
并控制归档文件的保留与产出。

被谁调用：memory/jobs.py 的 memory_maintenance 任务（默认每小时）。
依赖：config.settings（衰减/保留参数）、archive_store、job_repository。
"""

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
    """把已过 expires_at 的 active 记忆置为 expired，返回处理条数。"""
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
    """对长期未访问的记忆按周期做置信度衰减（每次 ×0.9，不低于下限）。

    只处理“90 天未访问（或从未访问且创建超 90 天）”且“本周期内未更新”的记忆，
    防止同一记忆每轮维护都重复衰减；衰减前写入历史版本，version +1。
    返回实际衰减的条数。
    """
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
        # 已到下限（0.30）就不再写历史版本，避免无意义地刷 version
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
    """删除超过保留期的归档对象，并把记录标记为 deleted。

    单条删除失败只记日志不中断整批；对象不存在也视为成功（存档存储删除是幂等的）。
    返回成功清理的条数。
    """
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
            # 存储异常时不改状态，下一轮维护再重试
            logger.exception("归档过期清理失败 archive=%s", row.id)
    if cleaned:
        await session.commit()
    return cleaned


async def archive_idle_conversations(session: AsyncSession) -> int:
    """把空闲超过 archive_idle_days 的会话排入归档队列，返回新入队数量。

    三重去重：已有 ready 快照、已有在途归档任务、单轮最多处理 50 个会话，
    避免维护任务被历史数据拖垮或重复归档。
    """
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
    """依次执行四项维护，返回各项计数用于日志与排查。"""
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
