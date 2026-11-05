from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AgentJob, utcnow


class JobRepository:
    @staticmethod
    async def enqueue(
            session: AsyncSession,
            job_type: str,
            user_id: int,
            conversation_id: str | None = None,
            payload: dict[str, Any] | None = None,
    ) -> AgentJob:
        now = utcnow()
        job = AgentJob(
            type=job_type,
            user_id=user_id,
            conversation_id=conversation_id,
            status="pending",
            attempts=0,
            next_retry_at=now,
            payload_json=payload,
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        await session.flush()
        return job

    @staticmethod
    async def ensure_periodic(
            session: AsyncSession,
            job_type: str,
            interval_seconds: int,
    ) -> AgentJob | None:
        active = await session.scalar(
            select(AgentJob).where(
                AgentJob.type == job_type,
                AgentJob.status.in_(("pending", "running")),
            ).limit(1)
        )
        if active is not None:
            return None
        latest = await session.scalar(
            select(AgentJob)
            .where(AgentJob.type == job_type)
            .order_by(AgentJob.created_at.desc())
            .limit(1)
        )
        if latest is not None and latest.created_at > utcnow() - timedelta(seconds=interval_seconds):
            return None
        return await JobRepository.enqueue(session, job_type, 0, None, {})

    @staticmethod
    async def claim(session: AsyncSession, limit: int = 5) -> list[AgentJob]:
        now = utcnow()
        stmt = (
            select(AgentJob)
            .where(
                AgentJob.status == "pending",
                AgentJob.next_retry_at <= now,
            )
            .order_by(AgentJob.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        jobs = list(await session.scalars(stmt))
        for job in jobs:
            job.status = "running"
            job.attempts += 1
            job.updated_at = now
        await session.commit()
        return jobs

    @staticmethod
    async def complete(session: AsyncSession, job_id: int) -> None:
        await session.execute(
            update(AgentJob)
            .where(AgentJob.id == job_id)
            .values(status="completed", updated_at=utcnow())
        )
        await session.commit()

    @staticmethod
    async def fail(session: AsyncSession, job_id: int, error: str, attempts: int) -> None:
        now = utcnow()
        if attempts >= 3:
            await session.execute(
                update(AgentJob)
                .where(AgentJob.id == job_id)
                .values(
                    status="failed",
                    last_error=error[:2000],
                    updated_at=now,
                )
            )
        else:
            await session.execute(
                update(AgentJob)
                .where(AgentJob.id == job_id)
                .values(
                    status="pending",
                    last_error=error[:2000],
                    next_retry_at=now + timedelta(seconds=min(300, 30 * attempts)),
                    updated_at=now,
                )
            )
        await session.commit()

    @staticmethod
    async def requeue_stale(session: AsyncSession, minutes: int = 5) -> None:
        await session.execute(
            update(AgentJob)
            .where(
                AgentJob.status == "running",
                AgentJob.updated_at < utcnow() - timedelta(minutes=minutes),
            )
            .values(status="pending", updated_at=utcnow())
        )
        await session.commit()
