"""Memory Service 入口：提供内部健康检查、生成租约、L1 上下文、聊天生命周期、
会话/记忆/知识库读写接口，并在进程内托管记忆任务 worker。

在架构中的角色：多 Agent 拆分后，yuedong_agent 数据库的唯一访问方；Coordinator 通过
内部 HTTP（X-Internal-Token 鉴权）调用，自身不再直连数据库。worker 与 HTTP 链路解耦，
对话完成只入队，记忆抽取/摘要/维护在后台慢慢处理。

被谁调用：Coordinator 的 app/memory_service_client.py。
依赖：app.db.SessionLocal、app.config.settings、app.memory.jobs.worker_loop、
app.memory.event_runtime.EventRuntime、app.rag.rag_service（知识库入库）、
services.common.auth、services.common.observability、api_lease、api_context、api_chat、
api_memory、api_knowledge、api_events。
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.memory.event_runtime import EventRuntime
from app.memory.jobs import worker_loop
from app.rag import rag_service
from services.common.auth import require_internal_token
from services.common.observability import install_observability

from .api_chat import router as chat_router
from .api_context import router as context_router
from .api_events import router as events_router
from .api_knowledge import router as knowledge_router
from .api_lease import router as lease_router
from .api_memory import router as memory_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 进程内唯一的记忆任务 worker 句柄，由 lifespan 创建与回收
_worker_task: asyncio.Task | None = None
# 知识库预热任务句柄：后台执行，不阻塞服务就绪
_ingest_task: asyncio.Task | None = None
# RabbitMQ outbox 发布 / 事件消费运行时；rabbitmq_enabled=False 时为 None
_event_runtime: EventRuntime | None = None


async def _warmup_knowledge() -> None:
    """后台预热知识库：入库失败只影响检索召回，不能拖垮 Memory Service。"""
    try:
        count = await rag_service.ingest()
        logger.info("Memory Service 知识库切块就绪：%s", count)
    except Exception:
        logger.exception("Memory Service 知识库初始化失败")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：按配置启停记忆任务 worker、事件运行时，并在后台预热知识库。

    测试或纯 API 部署把 memory_worker_enabled 置 False，避免后台任务真的调用 LLM；
    knowledge_ingest_on_startup=False 时跳过知识库预热（测试默认关闭）。
    关闭时先 cancel 再 await，保证协程正常退出、不遗留半完成的任务。

    rabbitmq_enabled=True 时才启动 EventRuntime（outbox publisher + 事件消费者）；
    测试默认关闭，既有的 agent_job 路径与用例行为不变，也不会连真实 RabbitMQ。

    知识库入库作为后台任务运行：向量化是慢操作，不能阻塞健康检查与内部接口就绪。
    """
    global _worker_task, _ingest_task, _event_runtime
    if settings.memory_worker_enabled:
        logger.info("Memory Service 启动记忆任务 worker")
        _worker_task = asyncio.create_task(worker_loop())
    else:
        logger.info("Memory Service 记忆任务 worker 已禁用")
    if settings.rabbitmq_enabled:
        _event_runtime = EventRuntime()
        await _event_runtime.start()
    else:
        logger.info("Memory Service RabbitMQ/outbox 运行时已禁用")
    if settings.knowledge_ingest_on_startup:
        _ingest_task = asyncio.create_task(_warmup_knowledge())
    else:
        logger.info("Memory Service 知识库启动预热已禁用")
    try:
        yield
    finally:
        if _event_runtime is not None:
            await _event_runtime.stop()
            _event_runtime = None
            logger.info("Memory Service RabbitMQ/outbox 运行时已停止")
        if _worker_task is not None:
            _worker_task.cancel()
            try:
                await _worker_task
            except asyncio.CancelledError:
                pass
            _worker_task = None
        logger.info("Memory Service 记忆任务 worker 已停止")
        if _ingest_task is not None:
            _ingest_task.cancel()
            try:
                await _ingest_task
            except asyncio.CancelledError:
                pass
            _ingest_task = None
            logger.info("Memory Service 知识库预热任务已停止")


app = FastAPI(title="yuedong-memory-service", version="0.3.0", lifespan=lifespan)


async def _db_ready() -> None:
    """就绪探针：执行 SELECT 1，数据库不可用时抛异常让 /ready 返回 5xx。"""
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))


# 统一挂载 /health、/ready、/internal/metrics 与请求上下文、请求计数中间件
install_observability(app, "memory", _db_ready)

# 路由自带 require_internal_token 依赖，保证所有内部接口口径一致
app.include_router(lease_router)
app.include_router(context_router)
app.include_router(chat_router)
app.include_router(memory_router)
app.include_router(knowledge_router)
# outbox 观测接口：/internal/outbox/stats
app.include_router(events_router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    """健康检查：token 通过后执行 SELECT 1，确认数据库可用才返回 UP。

    数据库不可用时抛 503 并带 JSON detail，与未配置 INTERNAL_TOKEN 的 500 部署错误区分。
    """
    try:
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.exception("Memory Service 健康检查数据库不可用")
        raise HTTPException(status_code=503, detail="数据库不可用") from exc
    return {"status": "UP", "service": "memory"}
