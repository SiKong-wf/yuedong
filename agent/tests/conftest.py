"""测试共享夹具：统一 Memory Service 的鉴权头与事件循环/连接池生命周期。

用 with 持有 TestClient，保证同一测试内所有请求复用同一个事件循环；退出前在同一循环里
dispose 连接池，否则 asyncpg 连接会绑定到已关闭的循环，污染下一个测试。把这段隔离放在
共享夹具里，用例文件不再各自管理 TestClient，避免测试执行顺序影响结果。
"""

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import engine
from services.memory.main import app as memory_app


@pytest.fixture
def test_user_id() -> int:
    return 999999


@pytest.fixture
def memory_client(monkeypatch):
    """带内部 token 的 Memory Service 测试客户端，退出时释放共享连接池。"""
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(memory_app, headers={"X-Internal-Token": "secret"}) as client:
        yield client
        client.portal.call(engine.dispose)
