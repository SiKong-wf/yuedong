"""请求 ID 上下文与 HTTP 中间件。

在架构中的角色：一次外部请求进入 Coordinator 后，请求 ID 通过 ContextVar 在同一协程
链路内传递，ServiceClient 自动复用该 ID 调用下游服务，下游中间件再写回响应头，
从而把跨服务日志串成一条链路。

被谁调用：各服务 main.py 通过 install_observability 注册中间件；ServiceClient 读取。
依赖：fastapi.Request、contextvars。
"""

import uuid
from contextvars import ContextVar, Token

from fastapi import Request

_request_id: ContextVar[str] = ContextVar("request_id", default="")


def set_request_id(value: str) -> Token:
    """把请求 ID 写入当前上下文，返回可回滚的 Token。"""
    return _request_id.set(value)


def reset_request_id(token: Token) -> None:
    """恢复上下文到设置前的状态，避免请求间串号。"""
    _request_id.reset(token)


def current_request_id() -> str:
    """读取当前上下文里的请求 ID，未设置时返回空字符串。"""
    return _request_id.get() or ""


def request_id(value: str | None = None) -> str:
    """优先用显式传入或上游上下文里的 ID，都没有时生成 32 位十六进制 ID。"""
    return value or current_request_id() or uuid.uuid4().hex


async def request_context_middleware(request: Request, call_next):
    """为每个请求建立请求 ID 上下文，并在响应头回写 X-Request-Id。

    上游已带 X-Request-Id 时沿用，保证跨服务链路一致；否则生成新 ID。
    无论处理是否异常，都在 finally 中恢复上下文，避免污染后续请求。
    """
    rid = request_id(request.headers.get("X-Request-Id"))
    token = set_request_id(rid)
    try:
        response = await call_next(request)
    finally:
        reset_request_id(token)
    response.headers["X-Request-Id"] = rid
    return response
