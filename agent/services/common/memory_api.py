"""专家服务访问 Memory Service 的只读客户端。

在架构中的角色：Safety/Training 不持有数据库账号，通过 Memory 的内部 API 读取长期记忆
和知识库；User JWT 不进入这里，只由 Data Expert 使用。

被谁调用：services/safety/expert.py、services/training/expert.py。
依赖：config.settings.memory_service_url、services.common.http.ServiceClient。
"""

from app.config import settings
from services.common.http import ServiceClient


class MemoryInternalClient(ServiceClient):
    """Memory 只读接口封装；非 2xx 由 raise_for_status 抛错。"""

    def __init__(self) -> None:
        super().__init__(settings.memory_service_url)

    async def search_memories(
            self,
            user_id: int,
            query: str,
            top_k: int = 5,
            timeout: float | None = None,
    ) -> list[dict]:
        """按自然语言召回长期记忆，返回 Memory Service 的 memories 列表。"""
        response = await self.request(
            "POST",
            "/internal/memory/search",
            json={"userId": user_id, "query": query, "topK": top_k},
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json().get("memories") or []

    async def search_knowledge(
            self,
            query: str,
            top_k: int = 4,
            timeout: float | None = None,
    ) -> list[dict]:
        """检索知识库，返回 chunks 列表。"""
        response = await self.request(
            "POST",
            "/internal/knowledge/search",
            json={"query": query, "topK": top_k},
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json().get("chunks") or []


memory_api = MemoryInternalClient()
