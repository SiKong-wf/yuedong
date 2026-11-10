"""MCP 客户端：以 Streamable HTTP 连接只读工具服务器，并把工具描述转成 OpenAI tools。

在架构中的角色：Agent 进程与 MCP Server 进程之间的唯一通道。用户 token 只放在 MCP
会话的 HTTP 请求头里，既不写入 LLM messages，也不会出现在工具描述中。

被谁调用：app/agent.py 的 stream_agent。
依赖：config.settings（mcp_url / request_timeout）、mcp SDK。
"""

import json
import logging
from contextlib import AsyncExitStack
from typing import Any

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp_types import CallToolResult, TextContent

from .config import settings

logger = logging.getLogger(__name__)


async def open_session(stack: AsyncExitStack, token: str) -> ClientSession:
    """建立到 MCP Server 的会话，token 只放在 HTTP 请求头里。

    HTTP 客户端和会话都挂到传入的 AsyncExitStack 上，由调用方统一关闭。
    """
    http_client = create_mcp_http_client(
        headers={"Authorization": f"Bearer {token}"},
    )
    await stack.enter_async_context(http_client)
    read_stream, write_stream = await stack.enter_async_context(
        streamable_http_client(settings.mcp_url, http_client=http_client)
    )
    session = await stack.enter_async_context(
        ClientSession(
            read_stream,
            write_stream,
            read_timeout_seconds=settings.request_timeout,
        )
    )
    await session.initialize()
    return session


async def list_openai_tools(
        session: ClientSession,
        allowed_tools: set[str] | None = None,
) -> list[dict[str, Any]]:
    """把 MCP 工具描述转换成 DeepSeek/OpenAI tools 参数。

    allowed_tools 为 None 时保留全部工具（单 Agent / 兼容旧行为）；否则只保留白名单，
    Data Expert 用它排除 search_knowledge，避免数据专家承担知识库问答。
    """
    listed = await session.list_tools()
    tools: list[dict[str, Any]] = []
    for tool in listed.tools:
        if allowed_tools is not None and tool.name not in allowed_tools:
            continue
        tools.append({
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or tool.name,
                # MCP 的 inputSchema 与 OpenAI parameters 结构一致，直接透传
                "parameters": tool.input_schema or {"type": "object", "properties": {}},
            },
        })
    return tools


async def call_tool(session: ClientSession, name: str, arguments: dict[str, Any]) -> str:
    """调用 MCP 工具并把结果压平成字符串。

    只拼接文本内容块；工具报错或返回空内容时统一包装成 {"error": ...} 的 JSON，
    让模型能识别失败而不是把空结果当成“没有数据”。
    """
    result = await session.call_tool(name, arguments)
    if not isinstance(result, CallToolResult):
        return json.dumps(
            {"error": f"工具返回了非预期结果：{type(result).__name__}"},
            ensure_ascii=False,
        )

    texts = [block.text for block in result.content if isinstance(block, TextContent)]
    output = "\n".join(texts).strip()
    if result.is_error:
        return json.dumps({"error": output or "工具调用失败"}, ensure_ascii=False)
    return output or json.dumps({"error": "工具没有返回内容"}, ensure_ascii=False)
