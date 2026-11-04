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
    """建立到 MCP Server 的会话，token 只放在 HTTP 请求头里。"""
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


async def list_openai_tools(session: ClientSession) -> list[dict[str, Any]]:
    """把 MCP 工具描述转换成 DeepSeek/OpenAI tools 参数。"""
    listed = await session.list_tools()
    tools: list[dict[str, Any]] = []
    for tool in listed.tools:
        tools.append({
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or tool.name,
                "parameters": tool.input_schema or {"type": "object", "properties": {}},
            },
        })
    return tools


async def call_tool(session: ClientSession, name: str, arguments: dict[str, Any]) -> str:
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
