"""任务仓储：入队、抢占、完成、失败退避和周期性任务去重。

在架构中的角色：agent_job 表的状态机实现，是整个后台处理链路的并发控制点。

被谁调用：services/memory/api_chat.py（对话后入队）、services/memory/api_memory.py
（手动归档与删除后归档）、memory/jobs.py（claim/complete/fail/requeue）。
依赖：models.AgentJob。
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AgentJob, utcnow


class JobRepository:
    """后台任务队列操作。"""

    @staticmethod
    async def enqueue(
            session: AsyncSession,
            job_type: str,
            user_id: int,
            conversation_id: str | None = None,
            payload: dict[str, Any] | None = None,
    ) -> AgentJob:
        """新任务入队（pending，立即可执行），只 flush 不 commit，由调用方决定提交时机。"""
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
        """保证周期任务不重复堆积：已有在途任务或距上次入队不足间隔时返回 None。"""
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
        """抢占一批到期待执行任务并置为 running。

        用 FOR UPDATE SKIP LOCKED 实现多 worker 并行消费：被其它事务锁住的行直接跳过，
        不会互相阻塞，也不会重复执行。attempts 在此处 +1，表示“已开始第几次尝试”。
        """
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
        """标记任务完成。"""
        await session.execute(
            update(AgentJob)
            .where(AgentJob.id == job_id)
            .values(status="completed", updated_at=utcnow())
        )
        await session.commit()

    @staticmethod
    async def fail(session: AsyncSession, job_id: int, error: str, attempts: int) -> None:
        """记录失败：3 次以内退避重排（30s/60s/90s，上限 300s），超过则置 failed。

        last_error 截断到 2000 字，避免异常堆栈把表撑大。
        """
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
        """回收卡在 running 超过 minutes 分钟的任务（进程崩溃遗留），重置为 pending。"""
        await session.execute(
            update(AgentJob)
            .where(
                AgentJob.status == "running",
                AgentJob.updated_at < utcnow() - timedelta(minutes=minutes),
            )
            .values(status="pending", updated_at=utcnow())
        )
        await session.commit()
