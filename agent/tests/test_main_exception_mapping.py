"""对外接口的异常映射回归测试。

被测对象：app.main 的 PATCH/DELETE /agent/conversations/{id}。历史回归点：仓储层曾定义了一份
独立的 ConversationNotFound，而路由只捕获 app.chat_errors.ConversationNotFound，导致会话
不存在时抛未捕获异常返回 500。现在仓储复用同一异常类型，缺失会话必须稳定返回 404。

测试边界：只验证状态码映射，不校验响应体；启动时把 worker_loop 换成 no-op，避免后台
任务真的去消费数据库里的任务（Phase 0 尚未移除 worker，见 Task 7）。
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.db import engine
from app.main import app


@pytest.fixture(autouse=True)
def _silence_worker(monkeypatch):
    """禁用启动时创建的 memory worker：测试只关心 HTTP 映射，不应触发后台消费。"""

    async def _noop() -> None:
        # 一直挂起直到 shutdown 取消，模拟一个不消费任务的后台循环
        await asyncio.sleep(3600)

    monkeypatch.setattr(main_module, "worker_loop", _noop)


@pytest.fixture
def client():
    """每个用例独占一个 TestClient/事件循环，退出前在同一个循环里释放连接池。

    否则 asyncpg 连接会绑定到上一个用例已关闭的事件循环，第二个用例直接 500。
    """
    with TestClient(app) as test_client:
        yield test_client
        test_client.portal.call(engine.dispose)


def test_delete_missing_conversation_returns_404(client):
    response = client.delete(
        "/agent/conversations/does-not-exist",
        headers={"X-User-Id": "999999"},
    )
    assert response.status_code == 404


def test_rename_missing_conversation_returns_404(client):
    response = client.patch(
        "/agent/conversations/does-not-exist",
        headers={"X-User-Id": "999999"},
        json={"title": "x"},
    )
    assert response.status_code == 404
