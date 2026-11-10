"""Training Expert 内部接口请求体。"""

from typing import Any

from pydantic import BaseModel, Field


class PlanRequest(BaseModel):
    """一次训练计划请求；Data/Safety 结果由 Coordinator 传入。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
    dataResult: dict[str, Any] | None = None
    safetyResult: dict[str, Any] | None = None
