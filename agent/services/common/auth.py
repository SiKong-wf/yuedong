"""内部服务鉴权：校验服务间调用头 X-Internal-Token，所有内部接口共用。

在架构中的角色：多 Agent 拆分后，Memory / Data / Safety / Training 服务与 Coordinator
之间的接口不对公网暴露，用同一枚内部 token 做最低成本的信任校验。

被谁调用：各服务 FastAPI 路由的 `dependencies=[Depends(require_internal_token)]`。
依赖：config.settings.internal_token。
"""

import secrets

from fastapi import Header, HTTPException

from app.config import settings


def require_internal_token(
        x_internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
) -> None:
    """校验内部调用 token；未配置 token 视为部署错误，直接 500。

    用 secrets.compare_digest 做定长比较，避免响应时间泄漏 token 前缀信息。
    """
    if not settings.internal_token:
        raise HTTPException(status_code=500, detail="INTERNAL_TOKEN 未配置")
    if not secrets.compare_digest(x_internal_token or "", settings.internal_token):
        raise HTTPException(status_code=401, detail="内部服务 token 无效")
