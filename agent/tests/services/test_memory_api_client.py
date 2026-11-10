"""Memory 只读客户端测试：路径、payload、返回解包，不发真实网络请求。"""

from services.common import memory_api as memory_api_module


class FakeResponse:
    def __init__(self, body: dict) -> None:
        self._body = body

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._body


async def test_search_memories_posts_user_and_query(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)
        return FakeResponse({"memories": [{"key": "constraint.knee", "value": "避免跑步"}]})

    client = memory_api_module.MemoryInternalClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.search_memories(7, "膝盖疼", top_k=3)

    assert result == [{"key": "constraint.knee", "value": "避免跑步"}]
    assert captured["method"] == "POST"
    assert captured["path"] == "/internal/memory/search"
    assert captured["json"] == {"userId": 7, "query": "膝盖疼", "topK": 3}


async def test_search_knowledge_posts_query(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)
        return FakeResponse({"chunks": [{"content": "低冲击训练", "source": "guide#1"}]})

    client = memory_api_module.MemoryInternalClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.search_knowledge("膝盖 训练", top_k=2)

    assert result[0]["source"] == "guide#1"
    assert captured["path"] == "/internal/knowledge/search"
    assert captured["json"] == {"query": "膝盖 训练", "topK": 2}
