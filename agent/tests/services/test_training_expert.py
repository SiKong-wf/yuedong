"""Training Expert 测试：Safety 否决、计划生成、冲突检查与失败降级。"""

import pytest
from fastapi.testclient import TestClient

import services.training.api as api_module
import services.training.expert as expert_module
from app.config import settings
from services.training.main import app


@pytest.fixture
def training_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_plan_requires_internal_token(training_client):
    response = training_client.post(
        "/internal/plan",
        headers={"X-Internal-Token": "wrong", "X-User-Id": "7"},
        json={"query": "给我一周计划"},
    )
    assert response.status_code == 401


def test_plan_returns_expert_result(training_client, monkeypatch):
    async def fake_create_plan(query, conversation_brief, user_id, data_result=None, safety_result=None):
        assert query == "给我一周计划"
        assert user_id == 7
        return {
            "plan": "周一游泳，周三骑行。",
            "rationale": "低冲击",
            "sources": ["memory:constraint.knee"],
            "respectsConstraints": True,
            "latencyMs": 10,
        }

    monkeypatch.setattr(api_module, "create_plan", fake_create_plan)

    response = training_client.post(
        "/internal/plan",
        headers={"X-User-Id": "7"},
        json={"query": "给我一周计划", "conversationBrief": ""},
    )

    assert response.status_code == 200
    assert response.json()["plan"].startswith("周一游泳")


async def test_safety_veto_skips_llm_and_memory(monkeypatch):
    async def fail_chat_json(*args, **kwargs):
        raise AssertionError("Safety 否决时不应调用 LLM")

    monkeypatch.setattr(expert_module, "chat_json", fail_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        safety_result={"allowed": False, "constraints": ["避免跑步"]},
    )

    assert result["plan"] == ""
    assert result["respectsConstraints"] is False
    assert "安全评估未通过" in result["rationale"]


async def test_plan_passes_data_and_safety_to_prompt(monkeypatch):
    captured: dict = {}

    async def fake_memories(user_id, query, top_k=5, timeout=None):
        return [{"key": "goal.weekly", "value": "每周三次"}]

    async def fake_knowledge(query, top_k=4, timeout=None):
        return [{"content": "低冲击训练", "source": "guide#1"}]

    async def fake_chat_json(system, user, max_tokens=900, timeout=None, usage_out=None, json_mode=False):
        captured["prompt"] = user
        return {
            "plan": "周一游泳，周三骑行。",
            "rationale": "结合膝盖限制",
            "respectsConstraints": True,
            "sources": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", fake_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", fake_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        data_result={"summary": "本周已运动 2 次"},
        safety_result={"allowed": True, "constraints": ["避免跑步"]},
    )

    assert result["plan"].startswith("周一游泳")
    assert "本周已运动 2 次" in captured["prompt"]
    assert "避免跑步" in captured["prompt"]
    assert any(item.startswith("memory:") for item in result["sources"])


async def test_plan_flags_violation(monkeypatch):
    async def empty_memories(*args, **kwargs):
        return []

    async def empty_knowledge(*args, **kwargs):
        return []

    async def fake_chat_json(*args, **kwargs):
        return {
            "plan": "周一跑步 5 公里。",
            "rationale": "提升心肺",
            "respectsConstraints": True,
            "sources": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", empty_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", empty_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        safety_result={"allowed": True, "constraints": ["避免跑步"]},
    )

    assert result["respectsConstraints"] is False


async def test_plan_falls_back_when_llm_fails(monkeypatch):
    async def empty_memories(*args, **kwargs):
        return []

    async def empty_knowledge(*args, **kwargs):
        return []

    async def broken_chat_json(*args, **kwargs):
        raise TimeoutError("llm timeout")

    monkeypatch.setattr(expert_module.memory_api, "search_memories", empty_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", empty_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", broken_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        safety_result={"allowed": True, "constraints": []},
    )

    assert result["plan"] == ""
    assert result["respectsConstraints"] is False
    assert "生成失败" in result["rationale"]
