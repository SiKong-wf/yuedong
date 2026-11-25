"""Safety Expert 测试：鉴权、记忆约束合并、失败保守降级。"""

import pytest
from fastapi.testclient import TestClient

import services.safety.api as api_module
import services.safety.expert as expert_module
from app.config import settings
from services.safety.main import app


@pytest.fixture
def safety_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_review_requires_internal_token(safety_client):
    response = safety_client.post(
        "/internal/review",
        headers={"X-Internal-Token": "wrong", "X-User-Id": "7"},
        json={"query": "膝盖疼怎么练"},
    )
    assert response.status_code == 401


def test_review_requires_user_id(safety_client):
    response = safety_client.post("/internal/review", json={"query": "膝盖疼怎么练"})
    assert response.status_code == 401


def test_review_returns_expert_result(safety_client, monkeypatch):
    async def fake_review(query, conversation_brief, user_id):
        assert query == "膝盖疼怎么练"
        assert user_id == 7
        return {
            "allowed": True,
            "riskLevel": "medium",
            "constraints": ["避免跑步"],
            "blockedReasons": [],
            "safeAlternatives": ["游泳"],
            "sources": ["memory:constraint.knee"],
        }

    monkeypatch.setattr(api_module, "review_safety", fake_review)

    response = safety_client.post(
        "/internal/review",
        headers={"X-User-Id": "7"},
        json={"query": "膝盖疼怎么练", "conversationBrief": ""},
    )

    assert response.status_code == 200
    assert response.json()["riskLevel"] == "medium"


async def test_expert_merges_memory_constraints_and_sources(monkeypatch):
    async def fake_memories(user_id, query, top_k=5, timeout=None):
        return [{
            "key": "constraint.knee",
            "type": "constraint",
            "value": "膝盖有伤，避免跑步",
        }]

    async def fake_knowledge(query, top_k=4, timeout=None):
        return [{"content": "低冲击训练建议", "source": "training-guide#1"}]

    async def fake_chat_json(system, user, max_tokens=900, timeout=None, usage_out=None, json_mode=False):
        assert "膝盖有伤" in user
        return {
            "allowed": True,
            "riskLevel": "medium",
            "constraints": ["避免深蹲"],
            "blockedReasons": [],
            "safeAlternatives": ["游泳"],
            "sources": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", fake_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", fake_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.review_safety("膝盖疼怎么练", "", 7)

    assert result["allowed"] is True
    assert "膝盖有伤，避免跑步" in result["constraints"]
    assert "避免深蹲" in result["constraints"]
    assert any(item.startswith("memory:") for item in result["sources"])
    assert any(item.startswith("knowledge:") for item in result["sources"])


async def test_expert_returns_conservative_when_llm_fails(monkeypatch):
    async def empty_memories(user_id, query, top_k=5, timeout=None):
        return []

    async def empty_knowledge(query, top_k=4, timeout=None):
        return []

    async def broken_chat_json(*args, **kwargs):
        raise TimeoutError("llm timeout")

    monkeypatch.setattr(expert_module.memory_api, "search_memories", empty_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", empty_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", broken_chat_json)

    result = await expert_module.review_safety("膝盖疼", "", 7)

    assert result["allowed"] is False
    assert result["riskLevel"] == "unknown"
    assert result["blockedReasons"] == ["安全评估服务不可用"]


async def test_expert_conservative_when_memory_fails(monkeypatch):
    async def broken_memories(*args, **kwargs):
        raise RuntimeError("memory down")

    async def broken_knowledge(*args, **kwargs):
        raise RuntimeError("knowledge down")

    async def fake_chat_json(*args, **kwargs):
        return {
            "allowed": True,
            "riskLevel": "low",
            "constraints": [],
            "blockedReasons": [],
            "safeAlternatives": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", broken_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", broken_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.review_safety("今天能训练吗", "", 7)

    # 丢失长期伤病约束时不能假装评估通过
    assert result["allowed"] is False
    assert result["riskLevel"] == "unknown"
    assert result["blockedReasons"] == ["安全评估记忆检索不可用"]
    assert result["sources"] == []


async def test_expert_treats_string_false_as_veto(monkeypatch):
    """模型把 allowed 返回成字符串 "false" 时不能按真值放行。"""

    async def empty_memories(*args, **kwargs):
        return []

    async def empty_knowledge(*args, **kwargs):
        return []

    async def fake_chat_json(*args, **kwargs):
        return {
            "allowed": "false",
            "riskLevel": "high",
            "constraints": ["避免跑步"],
            "blockedReasons": ["急性疼痛"],
            "safeAlternatives": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", empty_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", empty_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.review_safety("膝盖疼能跑步吗", "", 7)

    assert result["allowed"] is False
