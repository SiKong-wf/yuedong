"""后台任务 worker：轮询 agent_job 表，执行记忆/摘要/维护/归档任务。

在架构中的角色：与 HTTP 链路解耦的异步执行器。对话结束只入队，worker 在后台慢慢处理，
因此 LLM 抽取变慢或失败不会影响用户等待回答。

被谁调用：services/memory/main.py 的 lifespan 以 asyncio 任务启动 worker_loop。
依赖：job_repository（claim/complete/fail）、extractor、summarizer、maintenance、
consolidation、archive_service。
"""

import asyncio
import logging
from typing import Any

from ..config import settings
from ..db import SessionLocal
from .archive_service import archive_conversation
from .cleanup import is_purge_after_archive, purge_conversation_body
from .consolidation import consolidate_all_users
from .extractor import extract_memories
from .job_repository import JobRepository
from .maintenance import run_maintenance
from .summarizer import summarize_conversation

logger = logging.getLogger(__name__)


async def process_job(job: Any) -> None:
    """按任务类型分发到对应处理器。

    抛出的异常由 worker_loop 捕获并交给 fail 做退避重试，因此这里不做 try/except。
    参数非法（缺 payload、未知类型）同样抛 ValueError，避免静默丢任务。
    """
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
            archive = await archive_conversation(session, job.conversation_id, job.user_id)
            # 只有“删除会话”触发的归档才清理正文；空闲归档/手动归档只生成快照。
            if is_purge_after_archive(payload):
                if archive is not None and archive.status != "ready":
                    raise RuntimeError("归档未就绪，暂停清理会话正文")
                counts = await purge_conversation_body(
                    session,
                    job.user_id,
                    job.conversation_id,
                )
                logger.info(
                    "archive purge conversation=%s user=%s counts=%s",
                    job.conversation_id,
                    job.user_id,
                    counts,
                )
        else:
            raise ValueError(f"未知任务类型：{job.type}")


async def worker_loop() -> None:
    """worker 主循环：启动回收陈旧任务，之后每 3 秒轮询一批任务。

    单个任务失败不影响同批其它任务；循环本身的异常只记录不退出，保证服务可用性。
    """
    logger.info("memory worker started")
    # 启动时把上次进程崩溃遗留的 running 任务放回 pending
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
            # 周期性维护任务用“时间间隔 + 无在途任务”去重，多 worker 也不会重复堆积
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
