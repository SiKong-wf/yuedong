"""Memory Service 入口：提供内部健康检查、生成租约、L1 上下文、聊天生命周期、
会话/记忆/知识库读写接口，并在进程内托管记忆任务 worker。

在架构中的角色：多 Agent 拆分后，yuedong_agent 数据库的唯一访问方；Coordinator 通过
内部 HTTP（X-Internal-Token 鉴权）调用，自身不再直连数据库。worker 与 HTTP 链路解耦，
对话完成只入队，记忆抽取/摘要/维护在后台慢慢处理。

被谁调用：Coordinator 的 app/memory_service_client.py（后续任务）。
依赖：app.db.SessionLocal、app.config.settings、app.memory.jobs.worker_loop、
app.rag.rag_service（知识库入库）、services.common.auth、api_lease、api_context、
api_chat、api_memory、api_knowledge。
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.memory.jobs import worker_loop
from app.rag import rag_service
from services.common.auth import require_internal_token

from .api_chat import router as chat_router
from .api_context import router as context_router
from .api_knowledge import router as knowledge_router
from .api_lease import router as lease_router
from .api_memory import router as memory_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 进程内唯一的记忆任务 worker 句柄，由 lifespan 创建与回收
_worker_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：按配置启停记忆任务 worker，并完成知识库入库。

    测试或纯 API 部署把 memory_worker_enabled 置 False，避免后台任务真的调用 LLM；
    关闭时先 cancel 再 await，保证协程正常退出、不遗留半完成的任务。

    知识库入库放在 worker 启动之后并用 try/except 包住：RAG 失败只影响 search_knowledge
    的召回结果，不能阻塞 worker 与内部接口启动。
    """
    global _worker_task
    if settings.memory_worker_enabled:
        logger.info("Memory Service 启动记忆任务 worker")
        _worker_task = asyncio.create_task(worker_loop())
    else:
        logger.info("Memory Service 记忆任务 worker 已禁用")
    try:
        count = await rag_service.ingest()
        logger.info("Memory Service 知识库切块就绪：%s", count)
    except Exception:
        logger.exception("Memory Service 知识库初始化失败，检索将返回空结果")
    try:
        yield
    finally:
        if _worker_task is not None:
            _worker_task.cancel()
            try:
                await _worker_task
            except asyncio.CancelledError:
                pass
            _worker_task = None
        logger.info("Memory Service 记忆任务 worker 已停止")


app = FastAPI(title="yuedong-memory-service", version="0.3.0", lifespan=lifespan)

# 路由自带 require_internal_token 依赖，保证所有内部接口口径一致
app.include_router(lease_router)
app.include_router(context_router)
app.include_router(chat_router)
app.include_router(memory_router)
app.include_router(knowledge_router)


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
