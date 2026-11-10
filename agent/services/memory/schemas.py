"""Memory Service 内部接口的请求模型：租约、上下文与聊天生命周期的入参与范围校验。

在架构中的角色：服务间 HTTP 契约的声明处。字段名保持 camelCase 以便与 Coordinator 的
JSON 直接对齐；ttlSeconds、recentLimit、message 长度在这里做约束，非法值直接 422，
不进业务层。

被谁调用：api_lease.py、api_context.py、api_chat.py 的路由函数入参。
依赖：pydantic.BaseModel、typing.Literal。
"""

from typing import Any, Literal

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


class ChatPrepareRequest(BaseModel):
    """聊天准备入参：有 conversationId 时续聊，为空时新建会话。

    clientMessageId 是前端生成的幂等键，同一会话内重复提交返回 409，不再写第二条用户消息。
    """

    userId: int
    message: str = Field(min_length=1, max_length=2000)
    conversationId: str | None = None
    clientMessageId: str | None = Field(default=None, max_length=36)


class ChatCompleteRequest(BaseModel):
    """聊天完成入参：把助手回答落库并投递记忆/摘要任务。

    leaseToken 必须是 prepare 时拿到的 token，用于确认本次回答仍由当前请求持有会话；
    steps 为 Agent 工具调用轨迹，status 区分正常完成、中断与失败（三种都要保留记录）。
    content 上限放到 100000，避免长回答或错误回执在完成阶段被 422 拒绝而丢掉落库；
    clientMessageId 用于派生助手消息幂等键（`:assistant` 命名空间），重复重试直接回放。
    """

    userId: int
    conversationId: str
    content: str = Field(min_length=1, max_length=100000)
    status: Literal["completed", "aborted", "error"] = "completed"
    steps: list[dict[str, Any]] = Field(default_factory=list)
    leaseToken: str = Field(min_length=1)
    clientMessageId: str | None = Field(default=None, max_length=36)


class ChatReleaseRequest(BaseModel):
    """聊天结束释放租约入参：只释放自己持有的 token。"""

    userId: int
    conversationId: str
    token: str
