"""L1 上下文接口：按 user_id + conversation_id 返回拼装好的 history 供 Coordinator 喂给模型。

在架构中的角色：上下文预算逻辑（长期记忆 + 摘要 + 最近消息）留在 Memory Service，Coordinator
只拿到最终 messages 列表，避免两边各写一套裁剪规则导致口径漂移。

被谁调用：Coordinator 的 app/memory_service_client.py（后续任务）。
依赖：app.db.SessionLocal、ConversationRepository.get（归属校验）、app.memory.context.build_context。
"""

from fastapi import APIRouter, Depends, HTTPException

from app.db import SessionLocal
from app.memory.context import build_context
from app.memory.repository import ConversationRepository
from services.common.auth import require_internal_token

from .schemas import ContextRequest

router = APIRouter(prefix="/internal/context", tags=["context"])


@router.post("")
async def context(body: ContextRequest, _: None = Depends(require_internal_token)) -> dict:
    """返回会话上下文 history。

    先按 user_id 做归属校验：会话不存在、已软删除或不属于该用户统一 404，
    再交给 build_context 拼装（召回失败会在内部降级，不影响接口成功）。
    """
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(
            session, body.userId, body.conversationId,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        history = await build_context(
            session,
            body.userId,
            body.conversationId,
            body.query,
            recent_limit=body.recentLimit,
        )
        return {"history": history}
