import asyncio
import logging
from typing import Any

from ..config import settings
from ..db import SessionLocal
from .archive_service import archive_conversation
from .consolidation import consolidate_all_users
from .extractor import extract_memories
from .job_repository import JobRepository
from .maintenance import run_maintenance
from .summarizer import summarize_conversation

logger = logging.getLogger(__name__)


async def process_job(job: Any) -> None:
    payload = job.payload_json or {}
    async with SessionLocal() as session:
        if job.type == "summary":
            await summarize_conversation(session, job.conversation_id, job.user_id)
        elif job.type == "memory_extract":
            message_id = payload.get("assistant_message_id")
            if not message_id:
                raise ValueError("memory_extract 缺少 assistant_message_id")
            await extract_memories(
                session,
                job.conversation_id,
                job.user_id,
                int(message_id),
            )
        elif job.type == "memory_maintenance":
            await run_maintenance(session)
        elif job.type == "memory_consolidate":
            await consolidate_all_users(session)
        elif job.type == "archive_conversation":
            if not job.conversation_id:
                raise ValueError("archive_conversation 缺少 conversation_id")
            await archive_conversation(session, job.conversation_id, job.user_id)
        else:
            raise ValueError(f"未知任务类型：{job.type}")


async def worker_loop() -> None:
    logger.info("memory worker started")
    try:
        async with SessionLocal() as session:
            await JobRepository.requeue_stale(session)
    except Exception:
        logger.exception("memory worker 启动清理失败")

    while True:
        try:
            async with SessionLocal() as session:
                jobs = await JobRepository.claim(session, limit=5)
            for job in jobs:
                try:
                    await process_job(job)
                except Exception as exc:
                    logger.exception("记忆任务失败 job=%s type=%s", job.id, job.type)
                    async with SessionLocal() as session:
                        await JobRepository.fail(session, job.id, str(exc), job.attempts)
                else:
                    async with SessionLocal() as session:
                        await JobRepository.complete(session, job.id)
            async with SessionLocal() as session:
                await JobRepository.ensure_periodic(
                    session,
                    "memory_maintenance",
                    settings.memory_maintenance_interval_seconds,
                )
                await JobRepository.ensure_periodic(
                    session,
                    "memory_consolidate",
                    settings.memory_consolidate_interval_seconds,
                )
                await session.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("memory worker 轮询失败")
        await asyncio.sleep(3)
