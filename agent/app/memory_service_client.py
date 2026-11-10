"""Coordinator 访问 Memory Service 的 HTTP 客户端。

在架构中的角色：把聊天生命周期（prepare/complete/release）与租约续期封装成异步方法，
并提供按 HTTP 方法代理内部 REST 接口的通用方法（get/post/patch/delete），Coordinator
通过它间接读写会话与记忆，不再直连数据库；内部 token 与请求追踪 id 由 ServiceClient
统一注入。

被谁调用：app/chat_service.py、app/main.py（对外接口透明代理）。
依赖：config.settings.memory_service_url、services.common.http.ServiceClient、httpx。
"""

import httpx

from app.config import settings
from services.common.http import ServiceClient


class MemoryServiceClient(ServiceClient):
    """Memory Service 内部接口客户端，所有方法在非 2xx 时抛 HTTPStatusError。"""

    def __init__(self) -> None:
        super().__init__(settings.memory_service_url)

    async def prepare(self, **payload):
        """前置准备：找/建会话、幂等检查、抢租约、构建上下文并落库用户消息。"""
        response = await self.request("POST", "/internal/chat/prepare", json=payload)
        response.raise_for_status()
        return response.json()

    async def complete(self, **payload):
        """落库助手消息并投递记忆抽取/摘要任务，由 Memory Service 保证同事务。"""
        response = await self.request("POST", "/internal/chat/complete", json=payload)
        response.raise_for_status()
        return response.json()

    async def release(self, **payload):
        """释放生成租约；只清自己持有的 token，重复释放幂等。"""
        response = await self.request("POST", "/internal/chat/release", json=payload)
        response.raise_for_status()
        return response.json()

    async def renew(self, **payload):
        """心跳续租；token 不匹配时 Memory Service 返回 409。"""
        response = await self.request("POST", "/internal/lease/renew", json=payload)
        response.raise_for_status()
        return response.json()

    async def get(
            self,
            path: str,
            params: dict | None = None,
            timeout: float | None = None,
    ) -> dict:
        """代理 GET 内部接口，查询参数见 `_query` 的 None 过滤规则。

        timeout 透传给 ServiceClient：健康探测用 2 秒短超时，避免 Memory Service 卡住时
        健康检查被全局超时拖住；普通查询不传即沿用默认超时。
        """
        response = await self.request("GET", path, params=_query(params), timeout=timeout)
        response.raise_for_status()
        return response.json()

    async def post(
            self,
            path: str,
            payload: dict | None = None,
            params: dict | None = None,
            timeout: float | None = None,
    ) -> dict:
        """代理 POST 内部接口，body 缺省为空对象，避免上游把 null 当成非法请求体。"""
        response = await self.request(
            "POST", path, json=payload or {}, params=_query(params), timeout=timeout,
        )
        response.raise_for_status()
        return response.json()

    async def patch(
            self,
            path: str,
            payload: dict | None = None,
            params: dict | None = None,
            timeout: float | None = None,
    ) -> dict:
        """代理 PATCH 内部接口，语义同 post。"""
        response = await self.request(
            "PATCH", path, json=payload or {}, params=_query(params), timeout=timeout,
        )
        response.raise_for_status()
        return response.json()

    async def delete(
            self,
            path: str,
            params: dict | None = None,
            timeout: float | None = None,
    ) -> dict:
        """代理 DELETE 内部接口；删除语义的参数（如 userId）走 query。"""
        response = await self.request("DELETE", path, params=_query(params), timeout=timeout)
        response.raise_for_status()
        return response.json()


def _query(params: dict | None) -> dict | None:
    """过滤值为 None 的查询参数。

    httpx 会把 None 序列化成 `key=`，上游 FastAPI 的 `int | None` 校验会因此返回 422；
    调用方用 None 表示“不传该参数”，这里统一丢弃，保持与直连数据库时的分页语义一致。
    """
    if params is None:
        return None
    return {key: value for key, value in params.items() if value is not None}


# 模块级单例：只保存 base_url 与超时，连接按请求创建
memory_client = MemoryServiceClient()
