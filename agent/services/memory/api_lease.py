"""会话生成租约接口：把“同一会话同时只允许一轮生成”的互斥语义暴露给 Coordinator。

在架构中的角色：多 Agent 拆分后数据库归 Memory Service 独占，Coordinator 不能再直接改
conversation 表，因此用 HTTP 租约接口代为执行抢占、心跳续租与释放。

被谁调用：Coordinator 的 app/memory_service_client.py（后续任务）。
依赖：app.db.SessionLocal、ConversationRepository 的 acquire/renew/release_generation。
"""

from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.config import settings
from app.db import SessionLocal
from app.memory.repository import ConversationRepository
from services.common.auth import require_internal_token

from .schemas import LeaseRenewRequest, LeaseRequest

router = APIRouter(prefix="/internal/lease", tags=["lease"])


@router.post("/acquire")
async def acquire(body: LeaseRequest, _: None = Depends(require_internal_token)) -> dict:
    """抢占会话生成租约。

    token 由服务端生成，调用方只能拿回显的 token 续租/释放。抢占失败时先做归属校验，
    与 prepare 口径一致：会话不存在/已软删除/不属于该用户返回 404，只有被他人持有
    未过期租约才返回 409。响应同时回显请求 TTL 与服务端实际生效的 TTL。
    """
    async with SessionLocal() as session:
        token = uuid4().hex
        ok = await ConversationRepository.acquire_generation(
            session, body.userId, body.conversationId, token,
        )
        if not ok:
            conversation = await ConversationRepository.get(
                session, body.userId, body.conversationId,
            )
            if conversation is None:
                raise HTTPException(status_code=404, detail="会话不存在")
            raise HTTPException(status_code=409, detail="该会话正在生成")
        return {
            "token": token,
            "ttlSeconds": settings.generation_lease_seconds,
            "requestedTtlSeconds": body.ttlSeconds,
        }


@router.post("/renew")
async def renew(body: LeaseRenewRequest, _: None = Depends(require_internal_token)) -> dict:
    """心跳续租：token 不匹配说明租约已被接管，返回 409 让调用方停止生成。"""
    async with SessionLocal() as session:
        ok = await ConversationRepository.renew_generation(
            session, body.userId, body.conversationId, body.token,
        )
        if not ok:
            raise HTTPException(status_code=409, detail="租约已失效")
        return {"ok": True}


@router.post("/release")
async def release(body: LeaseRenewRequest, _: None = Depends(require_internal_token)) -> dict:
    """释放租约；只清自己持有的锁，重复释放或租约已被接管时同样幂等返回 ok。"""
    async with SessionLocal() as session:
        await ConversationRepository.release_generation(
            session, body.userId, body.conversationId, body.token,
        )
        return {"ok": True}
