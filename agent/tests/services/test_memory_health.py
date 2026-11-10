"""Memory Service 健康检查测试：覆盖内部 token 鉴权与数据库连通性。

被测对象：services.memory.main 的应用实例。
测试边界：只验证 /internal/health 一个端点；不覆盖租约、上下文、聊天等后续接口。
依赖：真实 PostgreSQL（健康检查会执行 SELECT 1），以及可 monkeypatch 的 settings.internal_token。
"""

from fastapi.testclient import TestClient

from app.config import settings
from services.memory.main import app


def test_health(monkeypatch):
    """正确 token 时返回 200，且 status 为 UP。"""
    monkeypatch.setattr(settings, "internal_token", "secret")
    client = TestClient(app)
    response = client.get(
        "/internal/health",
        headers={"X-Internal-Token": "secret"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "UP"


def test_health_rejects_wrong_token(monkeypatch):
    """token 错误时返回 401，不泄露服务状态。"""
    monkeypatch.setattr(settings, "internal_token", "secret")
    client = TestClient(app)
    response = client.get(
        "/internal/health",
        headers={"X-Internal-Token": "wrong"},
    )
    assert response.status_code == 401


def test_health_rejects_missing_token(monkeypatch):
    """缺少 X-Internal-Token 头时返回 401。"""
    monkeypatch.setattr(settings, "internal_token", "secret")
    client = TestClient(app)
    response = client.get("/internal/health")
    assert response.status_code == 401


def test_health_without_configured_token_returns_500(monkeypatch):
    """未配置 INTERNAL_TOKEN 属于部署错误：fail-closed 返回 500 而非放行。"""
    monkeypatch.setattr(settings, "internal_token", "")
    client = TestClient(app)
    response = client.get(
        "/internal/health",
        headers={"X-Internal-Token": "secret"},
    )
    assert response.status_code == 500
