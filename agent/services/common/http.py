"""服务间 HTTP 客户端：统一携带内部 token 与请求追踪 id。

在架构中的角色：Coordinator 与各专家服务互调时的薄封装，避免每个调用点重复拼接
`X-Internal-Token` / `X-Request-Id` 头，也便于后续集中做超时与重试。

被谁调用：Coordinator 及各服务的 route / worker。
依赖：config.settings.internal_token、httpx。
"""

import uuid
from typing import Any

import httpx

from app.config import settings

# 保留头：由本客户端独占写入，调用方同名的 headers（含大小写变体）一律丢弃，
# 防止外部参数伪造内部身份或改写追踪 id。
RESERVED_HEADERS = {"x-internal-token", "x-request-id"}


def request_id(value: str | None = None) -> str:
    """沿用上游传入的请求 id，缺失时生成新的 32 位十六进制 id。"""
    return value or uuid.uuid4().hex


class ServiceClient:
    """面向单个服务 base_url 的异步 HTTP 客户端（每次请求新建短连接）。"""

    def __init__(
            self,
            base_url: str,
            timeout: float | None = None,
            transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        # 显式传入 timeout 优先，否则用全局配置，避免各调用点各写一个魔法数字
        self.timeout = timeout if timeout is not None else settings.request_timeout
        # 便于测试注入 httpx.MockTransport，生产保持 None 走真实网络
        self.transport = transport

    def headers(self, request_id_value: str | None = None) -> dict[str, str]:
        """构造内部调用公共头；保留头只由此处写入，调用方无法覆盖。"""
        return {
            "X-Internal-Token": settings.internal_token,
            "X-Request-Id": request_id(request_id_value),
        }

    async def request(
            self,
            method: str,
            path: str,
            *,
            json: Any | None = None,
            params: dict[str, Any] | None = None,
            headers: dict[str, str] | None = None,
            request_id_value: str | None = None,
            timeout: float | None = None,
    ) -> httpx.Response:
        """发起一次内部调用，返回原始 Response 由调用方决定状态码处理。

        timeout 为单次请求的覆盖值：健康探测等短平快调用传入更小超时，避免被全局
        30 秒拖住；不传时沿用客户端创建时的超时，保持既有调用点行为不变。
        """
        # 先剔除调用方的保留头（含大小写变体），再写入权威内部头，保证内部头必胜
        merged = {
            key: value
            for key, value in (headers or {}).items()
            if key.lower() not in RESERVED_HEADERS
        }
        merged.update(self.headers(request_id_value))
        async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=timeout if timeout is not None else self.timeout,
                transport=self.transport,
        ) as client:
            return await client.request(method, path, json=json, params=params, headers=merged)
