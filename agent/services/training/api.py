"""Training Expert 内部路由：POST /internal/plan。"""

from fastapi import APIRouter, Depends, Header, HTTPException

from services.common.auth import require_internal_token

from .expert import create_plan
from .schemas import PlanRequest

router = APIRouter(prefix="/internal", tags=["training"])


def _user_id(value: str | None) -> int:
    """解析并校验 X-User-Id；缺失或非数字都按身份无效返回 401。"""
    if not value:
        raise HTTPException(status_code=401, detail="缺少用户身份")
    try:
        return int(value)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="用户身份无效") from exc


@router.post("/plan")
async def plan(
        body: PlanRequest,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        _: None = Depends(require_internal_token),
) -> dict:
    """生成结构化训练计划；不接收用户 JWT。"""
    return await create_plan(
        body.query,
        body.conversationBrief or "",
        _user_id(x_user_id),
        body.dataResult,
        body.safetyResult,
    )
