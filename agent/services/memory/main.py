"""Memory Service 入口：Phase 0 只提供内部健康检查，后续承接会话/记忆/知识库读写。

在架构中的角色：多 Agent 拆分后，yuedong_agent 数据库的唯一访问方；Coordinator 通过
内部 HTTP（X-Internal-Token 鉴权）调用，自身不再直连数据库。本任务仅搭骨架，
租约、上下文、聊天 prepare/complete、记忆 CRUD 等接口在后续任务追加。

被谁调用：Coordinator 的 app/memory_service_client.py（后续任务）。
依赖：app.db.SessionLocal、services.common.auth。
"""

import logging

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text

from app.db import SessionLocal
from services.common.auth import require_internal_token

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="yuedong-memory-service", version="0.1.0")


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
