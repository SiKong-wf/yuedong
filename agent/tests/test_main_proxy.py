"""Coordinator 对外接口透明代理的测试。

被测对象：app.main 的会话/记忆/归档/健康检查接口，以及 app.memory_service_client 的
通用代理方法。测试边界：用假客户端替换 app.main.memory_client，并用 httpx.MockTransport
接管真实客户端的传输层，全程不连数据库、不发真实网络请求。

覆盖重点：请求参数与 body 透传、分页参数（含 None 过滤）、上游 404 透传而不是被压成
500、健康检查对 Memory Service 状态聚合，以及非流式对话的租约失效映射。
"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.chat_errors import LeaseLost
from app.config import settings
from app.main import app
from app.memory_service_client import MemoryServiceClient

# 网关注入的用户身份；用例只验证透传，不做真实鉴权
HEADERS = {"X-User-Id": "999999"}


def _status_error(status_code: int, detail) -> httpx.HTTPStatusError:
    """构造带 request/response 的 HTTPStatusError，模拟上游非 2xx 的结果。"""
    request = httpx.Request("GET", "http://memory/internal/conversations/missing")
    response = httpx.Response(status_code, request=request, json={"detail": detail})
    return httpx.HTTPStatusError("Memory Service 返回错误", request=request, response=response)


class FakeMemoryClient:
    """按 (method, path) 预置返回或异常的假客户端，并记录每次调用。

    调用记录格式为 (method, path, params, payload)，payload 取 None 表示该请求没有 body。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict | None, dict | None]] = []
        self.results: dict[tuple[str, str], dict] = {}
        self.errors: dict[tuple[str, str], Exception] = {}

    async def get(self, path: str, params: dict | None = None) -> dict:
        return self._handle("GET", path, params=params)

    async def post(self, path: str, payload: dict | None = None, params: dict | None = None) -> dict:
        return self._handle("POST", path, params=params, payload=payload)

    async def patch(self, path: str, payload: dict | None = None, params: dict | None = None) -> dict:
        return self._handle("PATCH", path, params=params, payload=payload)

    async def delete(self, path: str, params: dict | None = None) -> dict:
        return self._handle("DELETE", path, params=params)

    def _handle(
            self,
            method: str,
            path: str,
            params: dict | None = None,
            payload: dict | None = None,
    ) -> dict:
        """记录调用，命中预置异常时抛出，否则返回预置结果（缺省空对象）。"""
        self.calls.append((method, path, params, payload))
        error = self.errors.get((method, path))
        if error is not None:
            raise error
        return self.results.get((method, path), {})


@pytest.fixture
def fake_client(monkeypatch) -> FakeMemoryClient:
    """把 app.main 使用的模块级 Memory 客户端替换为假实现。"""
    fake = FakeMemoryClient()
    monkeypatch.setattr(main_module, "memory_client", fake)
    return fake


@pytest.fixture
def client(fake_client: FakeMemoryClient):
    """进程内测试客户端；app 已无 startup/shutdown，进入时不会创建 worker 或连数据库。"""
    with TestClient(app) as test_client:
        yield test_client


def test_list_conversations_proxies_payload(client, fake_client: FakeMemoryClient) -> None:
    """GET /agent/conversations 把 userId/limit 传给 Memory Service 并原样返回其 JSON。"""
    fake_client.results[("GET", "/internal/conversations")] = {
        "conversations": [{"id": "c1", "title": "新对话"}],
    }

    response = client.get("/agent/conversations", headers=HEADERS, params={"limit": 10})

    assert response.status_code == 200
    assert response.json() == {"conversations": [{"id": "c1", "title": "新对话"}]}
    assert fake_client.calls == [
        ("GET", "/internal/conversations", {"userId": 999999, "limit": 10}, None),
    ]


def test_create_conversation_sends_user_id(client, fake_client: FakeMemoryClient) -> None:
    """POST /agent/conversations 只透传 userId，返回 Memory Service 的会话对象。"""
    fake_client.results[("POST", "/internal/conversations")] = {"id": "c2", "title": "新对话"}

    response = client.post("/agent/conversations", headers=HEADERS)

    assert response.status_code == 200
    assert response.json() == {"id": "c2", "title": "新对话"}
    assert fake_client.calls == [
        ("POST", "/internal/conversations", None, {"userId": 999999}),
    ]


def test_list_messages_forwards_paging_params(client, fake_client: FakeMemoryClient) -> None:
    """消息分页参数逐个透传，未传 before_seq 时保持 None，由客户端负责丢弃。"""
    path = "/internal/conversations/c1/messages"
    fake_client.results[("GET", path)] = {"conversation": {"id": "c1"}, "messages": []}

    response = client.get("/agent/conversations/c1/messages", headers=HEADERS, params={"limit": 2})

    assert response.status_code == 200
    assert response.json() == {"conversation": {"id": "c1"}, "messages": []}
    assert fake_client.calls == [
        ("GET", path, {"userId": 999999, "before_seq": None, "limit": 2}, None),
    ]


@pytest.mark.parametrize(
    ("http_method", "body"),
    [
        ("PATCH", {"title": "改名"}),
        ("DELETE", None),
    ],
)
def test_missing_conversation_passes_404_through(
        client,
        fake_client: FakeMemoryClient,
        http_method: str,
        body: dict | None,
) -> None:
    """上游 404 必须原样返回 404（而不是代理层吞成 500），并保留中文 detail。"""
    path = "/internal/conversations/missing"
    fake_client.errors[(http_method, path)] = _status_error(404, "会话不存在")

    response = client.request(
        http_method,
        "/agent/conversations/missing",
        headers=HEADERS,
        json=body,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "会话不存在"
    # 用户身份同样透传到删除/改名的 query 参数
    assert fake_client.calls[-1][0] == http_method
    assert fake_client.calls[-1][2] == {"userId": 999999}


def test_rename_and_delete_send_user_id(client, fake_client: FakeMemoryClient) -> None:
    """改名带标题 body，删除无 body，两者都以 query 传递 userId。"""
    fake_client.results[("PATCH", "/internal/conversations/c1")] = {"id": "c1", "title": "新标题"}
    fake_client.results[("DELETE", "/internal/conversations/c1")] = {"ok": True}

    renamed = client.patch("/agent/conversations/c1", headers=HEADERS, json={"title": "新标题"})
    deleted = client.delete("/agent/conversations/c1", headers=HEADERS)

    assert renamed.status_code == 200
    assert renamed.json()["title"] == "新标题"
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert fake_client.calls == [
        ("PATCH", "/internal/conversations/c1", {"userId": 999999}, {"title": "新标题"}),
        ("DELETE", "/internal/conversations/c1", {"userId": 999999}, None),
    ]


def test_archive_endpoints_proxy(client, fake_client: FakeMemoryClient) -> None:
    """手动归档把 userId 放 body 并回传 jobId；查询归档以 query 传递 userId。"""
    fake_client.results[("POST", "/internal/conversations/c1/archive")] = {
        "ok": True,
        "jobId": 7,
    }
    fake_client.results[("GET", "/internal/conversations/c1/archive")] = {
        "id": 1,
        "snapshotVersion": 2,
    }

    archived = client.post("/agent/conversations/c1/archive", headers=HEADERS)
    snapshot = client.get("/agent/conversations/c1/archive", headers=HEADERS)

    assert archived.status_code == 200
    assert archived.json()["jobId"] == 7
    assert snapshot.status_code == 200
    assert snapshot.json()["snapshotVersion"] == 2
    assert fake_client.calls == [
        ("POST", "/internal/conversations/c1/archive", None, {"userId": 999999}),
        ("GET", "/internal/conversations/c1/archive", {"userId": 999999}, None),
    ]


def test_memories_and_forget_preview_proxy(client, fake_client: FakeMemoryClient) -> None:
    """记忆列表、forget 预览与记忆删除分别走 GET/POST/DELETE 内部接口。"""
    fake_client.results[("GET", "/internal/memories")] = {"memories": [{"id": 1}]}
    fake_client.results[("POST", "/internal/memory/forget-preview")] = {
        "strategy": "exact",
        "candidates": [],
    }
    fake_client.results[("DELETE", "/internal/memories/1")] = {"ok": True}

    listed = client.get("/agent/memories", headers=HEADERS)
    preview = client.post(
        "/agent/memories/forget-preview",
        headers=HEADERS,
        json={"query": "忘掉我的膝盖伤"},
    )
    removed = client.delete("/agent/memories/1", headers=HEADERS)

    assert listed.json() == {"memories": [{"id": 1}]}
    assert preview.json()["strategy"] == "exact"
    assert removed.json() == {"ok": True}
    assert fake_client.calls == [
        ("GET", "/internal/memories", {"userId": 999999, "limit": 100}, None),
        (
            "POST",
            "/internal/memory/forget-preview",
            None,
            {"userId": 999999, "query": "忘掉我的膝盖伤"},
        ),
        ("DELETE", "/internal/memories/1", {"userId": 999999}, None),
    ]


def test_health_reports_memory_up(client, fake_client: FakeMemoryClient) -> None:
    """Memory Service 健康时整体 UP，memory 字段为 UP。"""
    fake_client.results[("GET", "/internal/health")] = {"status": "UP"}

    response = client.get("/agent/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "UP"
    assert body["memory"] == "UP"
    assert body["model"] == settings.deepseek_model


def test_health_degrades_when_memory_down(client, fake_client: FakeMemoryClient) -> None:
    """Memory Service 不可用时自身仍返回 200，但整体降级为 DEGRADED。"""
    fake_client.errors[("GET", "/internal/health")] = _status_error(503, "数据库不可用")

    response = client.get("/agent/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "DEGRADED"
    assert body["memory"] == "DOWN"


def test_chat_maps_lease_lost_to_409(client, monkeypatch) -> None:
    """非流式对话在租约失效时返回 409，而不是落到兜底的 500。"""
    async def _raise_lease_lost(*args, **kwargs):
        raise LeaseLost("c1")

    monkeypatch.setattr(main_module, "run_chat", _raise_lease_lost)

    response = client.post(
        "/agent/chat",
        headers={**HEADERS, "Authorization": "Bearer token"},
        json={"message": "hi"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "会话生成租约已失效，请重试"


class _RecordingClient(MemoryServiceClient):
    """把 MockTransport 注入真实客户端，用真实请求构造逻辑记录出站请求。"""

    def __init__(self, transport: httpx.AsyncBaseTransport) -> None:
        super().__init__()
        self.transport = transport


def _recording_transport(records: list[httpx.Request]) -> httpx.MockTransport:
    """记录请求并统一返回 {"ok": true} 的传输层替身。"""
    def handler(request: httpx.Request) -> httpx.Response:
        records.append(request)
        return httpx.Response(200, json={"ok": True})

    return httpx.MockTransport(handler)


async def test_client_get_drops_none_params_and_adds_internal_token() -> None:
    """通用 GET 丢弃 None 查询参数，并带上内部 token 头。"""
    records: list[httpx.Request] = []
    memory = _RecordingClient(_recording_transport(records))

    result = await memory.get(
        "/internal/conversations",
        params={"userId": 1, "before_seq": None},
    )

    assert result == {"ok": True}
    url = str(records[0].url)
    assert "userId=1" in url
    # httpx 会把 None 序列化成 before_seq=，上游数值校验会 422，必须提前丢弃
    assert "before_seq" not in url
    assert records[0].headers["x-internal-token"] == settings.internal_token


async def test_client_write_methods_send_body_and_query() -> None:
    """post/patch 发送 JSON body，patch/delete 以 query 传 userId。"""
    records: list[httpx.Request] = []
    memory = _RecordingClient(_recording_transport(records))

    await memory.post("/internal/conversations", payload={"userId": 1})
    await memory.patch(
        "/internal/conversations/c1",
        payload={"title": "新标题"},
        params={"userId": 1},
    )
    await memory.delete("/internal/memories/3", params={"userId": 1})

    assert [request.method for request in records] == ["POST", "PATCH", "DELETE"]
    assert json.loads(records[0].content) == {"userId": 1}
    assert json.loads(records[1].content) == {"title": "新标题"}
    assert "userId=1" in str(records[1].url)
    assert "userId=1" in str(records[2].url)
    assert records[2].content == b""
