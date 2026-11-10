"""Coordinator 访问专家服务的内部 HTTP 客户端。

在架构中的角色：把 Data/General 的路径、camelCase 请求体和用户 JWT 透传封装起来，
Coordinator 只关心“调用成功/失败”，失败由编排层决定是否回退单 Agent。
依赖：config.settings、services.common.http.ServiceClient、httpx。
"""

from app.config import settings
from services.common.http import ServiceClient


class DataExpertClient(ServiceClient):
    """Data Expert 客户端；只有它会拿到用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.data_service_url, timeout=settings.data_timeout)

    async def query(
            self,
            *,
            user_id: int,
            query: str,
            conversation_brief: str,
            token: str,
    ) -> dict:
        """调用 POST /internal/query，JWT 与 X-User-Id 只在请求头中传递。"""
        response = await self.request(
            "POST",
            "/internal/query",
            json={"query": query, "conversationBrief": conversation_brief},
            headers={
                "Authorization": f"Bearer {token}",
                "X-User-Id": str(user_id),
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


class GeneralExpertClient(ServiceClient):
    """General Expert 客户端；不携带用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.general_service_url, timeout=settings.general_timeout)

    async def answer(
            self,
            *,
            query: str,
            conversation_brief: str,
            data_result: dict | None = None,
            safety_result: dict | None = None,
    ) -> dict:
        """调用 POST /internal/answer，补调结果通过 body 回填。"""
        response = await self.request(
            "POST",
            "/internal/answer",
            json={
                "query": query,
                "conversationBrief": conversation_brief,
                "dataResult": data_result,
                "safetyResult": safety_result,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


class SafetyExpertClient(ServiceClient):
    """Safety Expert 客户端；只传 X-User-Id，不携带用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.safety_service_url, timeout=settings.safety_timeout)

    async def review(
            self,
            *,
            user_id: int,
            query: str,
            conversation_brief: str,
    ) -> dict:
        """调用 POST /internal/review。"""
        response = await self.request(
            "POST",
            "/internal/review",
            json={"query": query, "conversationBrief": conversation_brief},
            headers={"X-User-Id": str(user_id)},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


class TrainingExpertClient(ServiceClient):
    """Training Expert 客户端；不携带用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.training_service_url, timeout=settings.training_timeout)

    async def plan(
            self,
            *,
            user_id: int,
            query: str,
            conversation_brief: str,
            data_result: dict | None = None,
            safety_result: dict | None = None,
    ) -> dict:
        """调用 POST /internal/plan，Data/Safety 结果通过 body 回填。"""
        response = await self.request(
            "POST",
            "/internal/plan",
            json={
                "query": query,
                "conversationBrief": conversation_brief,
                "dataResult": data_result,
                "safetyResult": safety_result,
            },
            headers={"X-User-Id": str(user_id)},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


data_client = DataExpertClient()
general_client = GeneralExpertClient()
safety_client = SafetyExpertClient()
training_client = TrainingExpertClient()
