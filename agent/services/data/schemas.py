"""Data Expert 内部接口请求体。"""

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    """一次数据查询；conversationBrief 是 Coordinator 已裁剪的上下文。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
