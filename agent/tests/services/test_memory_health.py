"""Memory Service 健康检查测试：覆盖内部 token 鉴权与数据库连通性。

被测对象：services.memory.main 的应用实例。
测试边界：只验证 /internal/health 一个端点；不覆盖租约、上下文、聊天等后续接口。
依赖：真实 PostgreSQL（健康检查会执行 SELECT 1），以及共享夹具 memory_client 提供的
内部 token 与连接池生命周期管理。
"""

import services.memory.main as memory_main
from app.config import settings


def test_health(memory_client):
    """正确 token 时返回 200，且 status 为 UP、service 标识为 memory。"""
    response = memory_client.get("/internal/health")
    assert response.status_code == 200
    assert response.json()["status"] == "UP"
    assert response.json()["service"] == "memory"


def test_health_rejects_wrong_token(memory_client):
    """token 错误时返回 401，不泄露服务状态。"""
    response = memory_client.get(
        "/internal/health",
        headers={"X-Internal-Token": "wrong"},
    )
    assert response.status_code == 401


def test_health_rejects_missing_token(memory_client):
    """缺少 X-Internal-Token 头时返回 401。"""
    # 夹具默认带上正确 token，这里移除默认头以模拟未携带
    memory_client.headers.pop("x-internal-token")
    response = memory_client.get("/internal/health")
    assert response.status_code == 401


def test_health_without_configured_token_returns_500(memory_client, monkeypatch):
    """未配置 INTERNAL_TOKEN 属于部署错误：fail-closed 返回 500 而非放行。"""
    monkeypatch.setattr(settings, "internal_token", "")
    response = memory_client.get("/internal/health")
    assert response.status_code == 500


def test_health_db_down(memory_client, monkeypatch):
    """数据库不可用时返回 503 + JSON detail，与未配置 token 的 500 区分开。

    通过 monkeypatch 替换 services.memory.main.SessionLocal，无需真实数据库。
    """

    class BrokenSession:
        async def __aenter__(self):
            raise RuntimeError("db down")

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(memory_main, "SessionLocal", lambda: BrokenSession())
    response = memory_client.get("/internal/health")
    assert response.status_code == 503
    assert response.json()["detail"] == "数据库不可用"
