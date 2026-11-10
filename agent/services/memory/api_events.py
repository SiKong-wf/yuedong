"""Outbox 观测接口：/internal/outbox/stats。

在架构中的角色：供运维与 smoke 检查 outbox 各状态积压量，判断 publisher 是否正常推进。
只读接口，不做重试或清理，避免观测行为改变业务状态。

被谁调用：services.memory.main 注册；内部调用需 X-Internal-Token。
依赖：app.db.SessionLocal、app.memory.outbox_repository.OutboxRepository。
"""

from fastapi import APIRouter, Depends

from app.db import SessionLocal
from app.memory.outbox_repository import OutboxRepository
from services.common.auth import require_internal_token

router = APIRouter(prefix="/internal", tags=["events"])


@router.get("/outbox/stats")
async def outbox_stats(_: None = Depends(require_internal_token)) -> dict:
    """按状态返回 outbox 事件计数，如 {"pending": 3, "published": 10}。"""
    async with SessionLocal() as session:
        return {"counts": await OutboxRepository.stats(session)}
