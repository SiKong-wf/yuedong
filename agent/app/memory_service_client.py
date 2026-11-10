"""Coordinator 访问 Memory Service 的 HTTP 客户端。

在架构中的角色：把聊天生命周期（prepare/complete/release）与租约续期封装成异步方法，
Coordinator 通过它间接读写会话与消息，不再直连数据库；内部 token 与请求追踪 id 由
ServiceClient 统一注入。

被谁调用：app/chat_service.py。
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


# 模块级单例：只保存 base_url 与超时，连接按请求创建
memory_client = MemoryServiceClient()
