"""General Expert 内部接口请求体。"""

from typing import Any

from pydantic import BaseModel, Field


class AnswerRequest(BaseModel):
    """一次通用问答；dataResult/safetyResult 由 Coordinator 补调后回填。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
    dataResult: dict[str, Any] | None = None
    safetyResult: dict[str, Any] | None = None
