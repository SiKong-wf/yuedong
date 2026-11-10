"""General Expert 内部路由：POST /internal/answer。"""

from fastapi import APIRouter, Depends

from services.common.auth import require_internal_token

from .expert import answer_question
from .schemas import AnswerRequest

router = APIRouter(prefix="/internal", tags=["general"])


@router.post("/answer")
async def answer(
        body: AnswerRequest,
        _: None = Depends(require_internal_token),
) -> dict:
    """通用问答；不需要用户 JWT，避免身份凭证扩散到非数据专家。"""
    return await answer_question(
        body.query,
        body.conversationBrief or "",
        body.dataResult,
        body.safetyResult,
    )
