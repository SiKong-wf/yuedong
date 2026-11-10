"""ServiceClient 单测：全部走 httpx.MockTransport，不发起真实网络请求。"""

import httpx
import pytest

from app.config import settings
from services.common.http import ServiceClient
from services.common.request_context import reset_request_id, set_request_id


@pytest.fixture(autouse=True)
def _fixed_token(monkeypatch):
    """固定内部 token，避免测试受本地 .env 影响。"""
    monkeypatch.setattr(settings, "internal_token", "secret")


def test_base_url_trailing_slash_stripped():
    client = ServiceClient("http://127.0.0.1:8092/")
    assert client.base_url == "http://127.0.0.1:8092"


def test_timeout_defaults_to_settings(monkeypatch):
    """不传 timeout 时取全局配置，而不是写死的 30.0。"""
    monkeypatch.setattr(settings, "request_timeout", 7.5)
    assert ServiceClient("http://memory").timeout == 7.5
    assert ServiceClient("http://memory", timeout=1.5).timeout == 1.5


def test_headers_contains_internal_token_and_request_id():
    client = ServiceClient("http://memory")
    headers = client.headers("rid-1")
    assert headers["X-Internal-Token"] == "secret"
    assert headers["X-Request-Id"] == "rid-1"


def test_headers_generates_32_char_hex_request_id():
    client = ServiceClient("http://memory")
    generated = client.headers()["X-Request-Id"]
    assert len(generated) == 32
    assert all(char in "0123456789abcdef" for char in generated)


def test_headers_reuses_context_request_id():
    """未显式传入时沿用请求上下文里的 id，显式传入值优先于上下文。"""
    token = set_request_id("ctx-rid")
    try:
        client = ServiceClient("http://memory")
        assert client.headers()["X-Request-Id"] == "ctx-rid"
        assert client.headers("explicit-rid")["X-Request-Id"] == "explicit-rid"
    finally:
        reset_request_id(token)


async def test_request_injects_internal_headers_and_keeps_extra_headers():
    """内部头注入、request id 复用、非保留头透传；httpx 里头名统一小写。"""
    captured: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(request.headers)
        return httpx.Response(200, json={"ok": True})

    client = ServiceClient("http://memory", transport=httpx.MockTransport(handler))
    response = await client.request(
        "POST",
        "/internal/x",
        json={},
        headers={"X-Custom": "1"},
        request_id_value="rid-1",
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert captured["x-internal-token"] == "secret"
    assert captured["x-request-id"] == "rid-1"
    assert captured["x-custom"] == "1"


async def test_request_timeout_override_applies_per_call():
    """单次请求可覆盖超时（健康探测用 2 秒），且不影响客户端后续请求的默认超时。"""
    seen: list[dict[str, float]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json={"ok": True})

    client = ServiceClient("http://memory", timeout=30.0, transport=httpx.MockTransport(handler))
    await client.request("GET", "/internal/health", timeout=2.0)
    await client.request("GET", "/internal/memories")

    assert seen[0]["connect"] == 2.0
    assert seen[1]["connect"] == 30.0


async def test_request_rejects_caller_spoofing_of_reserved_headers():
    """调用方伪造保留头（含大小写变体）必须被丢弃，内部头获胜且不产生重复。"""
    seen: dict[str, httpx.Headers] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = request.headers
        return httpx.Response(200, json={"ok": True})

    client = ServiceClient("http://memory", transport=httpx.MockTransport(handler))
    await client.request(
        "POST",
        "/internal/x",
        json={},
        headers={
            "X-Internal-Token": "evil",
            "x-internal-token": "evil2",
            "X-Request-Id": "evil",
            "X-Custom": "1",
        },
    )

    received = seen["headers"]
    assert received["x-internal-token"] == "secret"
    assert received["x-request-id"] != "evil"
    assert len(received["x-request-id"]) == 32
    assert received["x-custom"] == "1"
    # 大小写变体被剔除后，头部容器里只剩一份内部头
    assert len(received.get_list("x-internal-token")) == 1
    assert len(received.get_list("x-request-id")) == 1
