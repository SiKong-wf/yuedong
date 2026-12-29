"""测试公共夹具：真实 MySQL 8 (yuedong_coach_test) + 真实 Redis 7/8 (DB 15) 测用同源隔离。

每条用例独享：
- MySQL yuedong_coach_test 12 张表清空（不触碰正式 yuedong_coach）；
- Redis DB 15 下独立键前缀 yuedong:coach:test:* 清空；
- 独立临时 trace_log_dir（file 模式兼容旧 trace/ops_mcp 测试，stdout 模式由专项用例覆盖）。
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote_plus, unquote, urlparse

import pymysql
import pytest
import pytest_asyncio
import redis as sync_redis
from sqlalchemy import create_engine

from app.auth import UserIdentity
from app.config import settings
from app.db import engine as db_engine_mod
from app.db import redis_client as redis_mod
from app.db.models import Base

ALL_TABLES = [
    "coach_tool_result",
    "coach_message_extra",
    "coach_message",
    "coach_conversation",
    "coach_stage1_pending",
    "coach_stage1_failed",
    "coach_rejected_note",
    "coach_user_meta",
    "coach_note",
    "coach_plan",
    "coach_health_proposal",
    "coach_health",
    "coach_action_ticket",
    "coach_tool_registry",
]


def _test_mysql_params() -> dict[str, Any]:
    override = os.getenv("COACH_TEST_MYSQL_URL", "").strip()
    if override:
        parsed = urlparse(override.replace("mysql+aiomysql://", "mysql://").replace("mysql+pymysql://", "mysql://"))
        return {
            "host": parsed.hostname or "127.0.0.1",
            "port": int(parsed.port or 3306),
            "user": unquote(parsed.username or "root"),
            "password": unquote(parsed.password or ""),
            "database": (parsed.path or "/yuedong_coach_test").lstrip("/") or "yuedong_coach_test",
        }
    return {
        "host": settings.mysql_host,
        "port": int(settings.mysql_port),
        "user": settings.mysql_user,
        "password": settings.mysql_password,
        "database": os.getenv("COACH_TEST_MYSQL_DATABASE", "yuedong_coach_test"),
    }


def _test_redis_url() -> str:
    override = os.getenv("COACH_TEST_REDIS_URL", "").strip()
    if override:
        return override
    pwd = os.getenv("REDIS_PASSWORD", settings.redis_password).strip()
    host = os.getenv("REDIS_HOST", settings.redis_host).strip() or "127.0.0.1"
    port = int(os.getenv("REDIS_PORT", str(settings.redis_port)))
    db = int(os.getenv("COACH_TEST_REDIS_DB", "15"))
    if pwd:
        return f"redis://:{pwd}@{host}:{port}/{db}"
    return f"redis://{host}:{port}/{db}"


def _truncate_test_mysql(params: dict[str, Any]) -> None:
    conn = pymysql.connect(
        host=params["host"],
        port=params["port"],
        user=params["user"],
        password=params["password"],
        database=params["database"],
        charset="utf8mb4",
        autocommit=False,
    )
    try:
        with conn.cursor() as cur:
            for tbl in ALL_TABLES:
                cur.execute(f"DELETE FROM `{tbl}`")
        conn.commit()
    finally:
        conn.close()


def _flush_test_redis(redis_url: str, prefix: str) -> None:
    client = sync_redis.from_url(redis_url, decode_responses=True, socket_timeout=2.0)
    try:
        pattern = f"{prefix}:*"
        keys = list(client.scan_iter(match=pattern, count=200))
        if keys:
            client.delete(*keys)
    finally:
        client.close()


@pytest.fixture(scope="session", autouse=True)
def ensure_test_schema() -> None:
    """会话级确保 yuedong_coach_test 存在且与 ORM 12 表一致。"""
    params = _test_mysql_params()
    conn = pymysql.connect(
        host=params["host"],
        port=params["port"],
        user=params["user"],
        password=params["password"],
        charset="utf8mb4",
        autocommit=True,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{params['database']}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        conn.close()

    user_enc = quote_plus(params["user"])
    pwd_enc = quote_plus(params["password"])
    auth = f"{user_enc}:{pwd_enc}" if params["password"] else user_enc
    sync_url = (
        f"mysql+pymysql://{auth}"
        f"@{params['host']}:{params['port']}/{params['database']}?charset=utf8mb4"
    )
    eng = create_engine(sync_url)
    try:
        Base.metadata.create_all(eng)
    finally:
        eng.dispose()


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个测试独享干净的 yuedong_coach_test 表、Redis DB 15 前缀与独立临时 trace 目录。"""
    params = _test_mysql_params()
    redis_url = _test_redis_url()
    test_prefix = "yuedong:coach:test"

    data_dir = tmp_path / "coach_data"
    monkeypatch.setattr(settings, "data_dir", str(data_dir))
    monkeypatch.setattr(settings, "rag_mode", "bm25")
    monkeypatch.setattr(settings, "rag_api_rerank_conditional", True)
    monkeypatch.setattr(settings, "trace_sink", "file")
    monkeypatch.setattr(settings, "trace_log_dir", "")
    monkeypatch.setattr(settings, "memory_worker_enabled", False)
    monkeypatch.setattr(settings, "coach_mysql_url", "")
    monkeypatch.setattr(settings, "mysql_host", params["host"])
    monkeypatch.setattr(settings, "mysql_port", params["port"])
    monkeypatch.setattr(settings, "mysql_user", params["user"])
    monkeypatch.setattr(settings, "mysql_password", params["password"])
    monkeypatch.setattr(settings, "coach_mysql_database", params["database"])
    monkeypatch.setattr(settings, "coach_redis_url", redis_url)
    monkeypatch.setattr(settings, "redis_key_prefix", test_prefix)

    # 重置进程级异步引擎/Redis 句柄，防止跨 pytest-asyncio 函数级 loop 复用旧句柄
    db_engine_mod._engine = None
    db_engine_mod._session_factory = None
    db_engine_mod._engine_url = None
    db_engine_mod._engine_loop = None
    redis_mod._redis = None
    redis_mod._redis_url = None
    redis_mod._redis_loop = None

    _truncate_test_mysql(params)
    _flush_test_redis(redis_url, test_prefix)
    yield data_dir

    db_engine_mod._engine = None
    db_engine_mod._session_factory = None
    db_engine_mod._engine_url = None
    db_engine_mod._engine_loop = None
    redis_mod._redis = None
    redis_mod._redis_url = None
    redis_mod._redis_loop = None


@pytest_asyncio.fixture(autouse=True)
async def _cleanup_async_pools():
    """在每个异步用例的同一事件循环内优雅关闭 MySQL/Redis 连接池，避免 aiomysql __del__ 跨循环告警。"""
    yield
    await redis_mod.close_redis()
    await db_engine_mod.close_db()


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
