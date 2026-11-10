"""Safety Expert 内部接口请求体。"""

from pydantic import BaseModel, Field


class ReviewRequest(BaseModel):
    """一次安全评估；conversationBrief 是 Coordinator 已裁剪的上下文。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
