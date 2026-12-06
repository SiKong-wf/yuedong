"""测试公共夹具：隔离每条用例的临时 coach_data 目录与假网关/假流式模型。"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.auth import UserIdentity
from app.config import settings


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个测试独享独立临时目录，绝不污染真实 coach_data。"""
    data_dir = tmp_path / "coach_data"
    monkeypatch.setattr(settings, "data_dir", str(data_dir))
    monkeypatch.setattr(settings, "memory_worker_enabled", False)
    return data_dir


@pytest.fixture
def user_identity() -> UserIdentity:
    return UserIdentity(user_id=2, token="test-jwt-token", username="runner_tom", role="USER")


@pytest.fixture
def admin_identity() -> UserIdentity:
    return UserIdentity(user_id=1, token="admin-jwt-token", username="admin", role="ADMIN")


class FakeGatewayClient:
    """可编程假 Java 网关，记录所有发出的请求并返回预设数据。"""

    def __init__(self, responses: dict[tuple[str, str], Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[dict[str, Any]] = []

    async def request(
        self,
        method: str,
        path: str,
        token: str | None = None,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        key = (method.upper(), path)
        self.calls.append({
            "method": method.upper(),
            "path": path,
            "token": token,
            "params": params,
            "json": json_body,
        })
        handler = self.responses.get(key)
        if callable(handler):
            return handler(params=params, json_body=json_body)
        if isinstance(handler, Exception):
            raise handler
        return handler

    async def get(self, path: str, token: str | None = None, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, token, params=params)

    async def post(
        self,
        path: str,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request("POST", path, token, params=params, json_body=json_body)

    async def delete(self, path: str, token: str | None = None) -> Any:
        return await self.request("DELETE", path, token)

    async def ping(self) -> bool:
        return True


def make_stream_chunks(text: str = "", tool_calls: list[dict[str, Any]] | None = None):
    """构造兼容 OpenAI AsyncStream 的假流式 chunk 异步迭代器。"""

    async def _gen():
        if tool_calls:
            for idx, tc in enumerate(tool_calls):
                yield SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(
                                content=None,
                                tool_calls=[
                                    SimpleNamespace(
                                        index=idx,
                                        id=tc.get("id", f"call_{idx}"),
                                        function=SimpleNamespace(
                                            name=tc["name"],
                                            arguments=tc["arguments"],
                                        ),
                                    )
                                ],
                            )
                        )
                    ],
                    usage=None,
                )
        for ch in [text[i : i + 6] for i in range(0, len(text), 6)]:
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content=ch, tool_calls=None))],
                usage=None,
            )
        yield SimpleNamespace(
            choices=[],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=30, total_tokens=130),
        )

    return _gen()
