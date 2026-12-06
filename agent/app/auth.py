"""网关身份解析与权限上下文。

信任边界：网关 JwtAuthFilter 在验签前会剥离客户端伪造的 X-User-* 头，
验证通过后注入 X-User-Id / X-Username / X-User-Role，本服务只信任经网关转发的头。
"""

from dataclasses import dataclass

from fastapi import Header, HTTPException


@dataclass(frozen=True)
class UserIdentity:
    """一次请求的已认证用户身份（只存在于宿主内存，绝不注入提示词）。"""

    user_id: int
    token: str
    username: str = ""
    role: str = "USER"

    @property
    def is_admin(self) -> bool:
        return self.role.upper() == "ADMIN"


def require_identity(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    x_username: str | None = Header(default=None, alias="X-Username"),
    x_user_role: str | None = Header(default=None, alias="X-User-Role"),
) -> UserIdentity:
    """FastAPI 依赖：提取并校验网关透传的登录身份与 Bearer Token。"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少登录 token")
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="登录 token 为空")

    if not x_user_id:
        raise HTTPException(status_code=401, detail="缺少用户身份，请通过网关访问")
    try:
        user_id = int(x_user_id)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="用户身份无效") from exc
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="用户身份无效")

    role = (x_user_role or "USER").strip().upper() or "USER"
    return UserIdentity(
        user_id=user_id,
        token=token,
        username=(x_username or "").strip(),
        role=role,
    )
