"""Safety Expert 内部路由：POST /internal/review。"""

from fastapi import APIRouter, Depends, Header, HTTPException

from services.common.auth import require_internal_token

from .expert import review_safety
from .schemas import ReviewRequest

router = APIRouter(prefix="/internal", tags=["safety"])


def _user_id(value: str | None) -> int:
    """解析并校验 X-User-Id；缺失或非数字都按身份无效返回 401。"""
    if not value:
        raise HTTPException(status_code=401, detail="缺少用户身份")
    try:
        return int(value)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="用户身份无效") from exc


@router.post("/review")
async def review(
        body: ReviewRequest,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        _: None = Depends(require_internal_token),
) -> dict:
    """安全评估；不接收用户 JWT，只使用内部身份与用户 ID 读取记忆。"""
    return await review_safety(body.query, body.conversationBrief or "", _user_id(x_user_id))
