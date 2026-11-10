"""Data Expert 测试：内部鉴权、JWT 透传、工具白名单与失败降级。"""

import pytest
from fastapi.testclient import TestClient

import services.data.api as api_module
import services.data.expert as expert_module
from app.config import settings
from services.data.main import app


@pytest.fixture
def data_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_query_requires_internal_token(data_client):
    response = data_client.post(
        "/internal/query",
        headers={"X-Internal-Token": "wrong", "X-User-Id": "7", "Authorization": "Bearer jwt"},
        json={"query": "我的积分"},
    )
    assert response.status_code == 401


def test_query_requires_user_token(data_client):
    response = data_client.post(
        "/internal/query",
        headers={"X-User-Id": "7"},
        json={"query": "我的积分"},
    )
    assert response.status_code == 401


def test_query_passes_token_and_returns_expert_result(data_client, monkeypatch):
    async def fake_query_data(query, conversation_brief, token):
        assert query == "我的积分"
        assert conversation_brief == "用户: 你好"
        assert token == "jwt"
        return {
            "available": True,
            "summary": "今日运动积分 20，签到积分 5。",
            "facts": [],
            "toolCalls": [{"tool": "get_today_points", "status": "ok"}],
            "latencyMs": 12,
        }

    monkeypatch.setattr(api_module, "query_data", fake_query_data)

    response = data_client.post(
        "/internal/query",
        headers={"X-User-Id": "7", "Authorization": "Bearer jwt"},
        json={"query": "我的积分", "conversationBrief": "用户: 你好"},
    )

    assert response.status_code == 200
    assert response.json()["summary"] == "今日运动积分 20，签到积分 5。"


async def test_expert_uses_business_tool_whitelist(monkeypatch):
    captured: dict = {}

    async def fake_run_agent(message, token, **kwargs):
        captured.update(kwargs)
        return {"answer": "今日积分 25", "steps": [{"tool": "get_today_points", "result": "{}"}]}

    monkeypatch.setattr(expert_module, "run_agent", fake_run_agent)

    result = await expert_module.query_data("我的积分", "背景", "jwt")

    assert result["available"] is True
    assert result["summary"] == "今日积分 25"
    assert "search_knowledge" not in captured["allowed_tools"]
    assert "get_today_points" in captured["allowed_tools"]
    assert captured["system_prompt"].startswith("你是悦动的数据查询专家")


async def test_expert_degrades_when_agent_fails(monkeypatch):
    async def broken_run_agent(*args, **kwargs):
        raise RuntimeError("mcp down")

    monkeypatch.setattr(expert_module, "run_agent", broken_run_agent)

    result = await expert_module.query_data("我的积分", "", "jwt")

    assert result["available"] is False
    assert "暂时无法查询" in result["summary"]
    assert result["toolCalls"] == []
