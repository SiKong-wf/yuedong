"""MCP 知识库代理测试：确认 search_knowledge 只调用 Memory Service，不再直连数据库。

被测对象：app.tools.search_knowledge。
测试边界：monkeypatch 掉模块级 memory_client.request，不发真实网络请求，也不依赖
Memory Service 是否已启动；只断言请求方法、路径、payload 与返回值透传。
"""

import httpx
import pytest

from app import tools
from app.tools import ToolContext, search_knowledge


async def test_search_knowledge_proxies_to_memory_service(monkeypatch):
    """知识库检索转发到 /internal/knowledge/search，并原样返回 chunks。"""
    calls: list[tuple[str, str, dict]] = []

    async def fake_request(method: str, path: str, **kwargs) -> httpx.Response:
        calls.append((method, path, kwargs))
        # raise_for_status 需要 Response 上挂着 request，这里模拟真实客户端行为
        request = httpx.Request(method, f"http://memory{path}")
        return httpx.Response(
            200,
            request=request,
            json={
                "chunks": [
                    {"content": "跑步前热身", "source": "training.md", "distance": 0.12},
                ],
            },
        )

    monkeypatch.setattr(tools.memory_client, "request", fake_request)

    result = await search_knowledge(ToolContext(token="x"), "膝盖", 4)

    assert calls == [
        ("POST", "/internal/knowledge/search", {"json": {"query": "膝盖", "topK": 4}}),
    ]
    assert result["chunks"][0]["content"] == "跑步前热身"
    assert result["chunks"][0]["source"] == "training.md"


async def test_search_knowledge_raises_on_error_status(monkeypatch):
    """Memory Service 返回非 2xx 时抛出 HTTPStatusError，由 execute_tool 统一包装成错误。"""
    request = httpx.Request("POST", "http://memory/internal/knowledge/search")

    async def fake_request(method: str, path: str, **kwargs) -> httpx.Response:
        return httpx.Response(503, request=request, json={"detail": "数据库不可用"})

    monkeypatch.setattr(tools.memory_client, "request", fake_request)

    with pytest.raises(httpx.HTTPStatusError):
        await search_knowledge(ToolContext(token="x"), "训练", 2)
