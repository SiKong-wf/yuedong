"""Data Expert 内部路由：POST /internal/query。"""

from fastapi import APIRouter, Depends, Header, HTTPException

from services.common.auth import require_internal_token

from .expert import query_data
from .schemas import QueryRequest

router = APIRouter(prefix="/internal", tags=["data"])


def _bearer(authorization: str | None) -> str:
    """取出用户 JWT；Data Expert 只把它转给 MCP，不写入 LLM 上下文。"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少用户登录 token")
    return authorization[7:].strip()


@router.post("/query")
async def query(
        body: QueryRequest,
        authorization: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        _: None = Depends(require_internal_token),
) -> dict:
    """校验内部身份与用户身份后执行只读数据查询。"""
    if not x_user_id:
        raise HTTPException(status_code=401, detail="缺少用户身份")
    return await query_data(body.query, body.conversationBrief or "", _bearer(authorization))
