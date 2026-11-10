"""Memory Service 内部接口的请求模型：租约与上下文的入参与范围校验。

在架构中的角色：服务间 HTTP 契约的声明处。字段名保持 camelCase 以便与 Coordinator 的
JSON 直接对齐；ttlSeconds、recentLimit 在这里做上下界约束，非法值直接 422，不进业务层。

被谁调用：api_lease.py、api_context.py 的路由函数入参。
依赖：pydantic.BaseModel。
"""

from pydantic import BaseModel, Field


class LeaseRequest(BaseModel):
    """抢占租约入参。

    ttlSeconds 供调用方声明期望的续租节奏并原样回显；数据库侧的僵尸判定实际取
    settings.generation_lease_seconds，这里只校验取值范围避免明显错误的调用。
    """

    userId: int
    conversationId: str
    ttlSeconds: int = Field(default=90, ge=1, le=600)


class LeaseRenewRequest(LeaseRequest):
    """续租与释放入参：在抢占参数基础上必须带持有者 token。"""

    token: str


class ContextRequest(BaseModel):
    """上下文查询入参。

    query 用于长期记忆召回（为空时仍返回摘要与最近消息）；recentLimit 作为最近消息
    条数上限传给 build_context（由 build_context 裁剪到 1..50），不再是保留字段。
    """

    userId: int
    conversationId: str
    query: str = ""
    recentLimit: int = Field(default=12, ge=1, le=50)
