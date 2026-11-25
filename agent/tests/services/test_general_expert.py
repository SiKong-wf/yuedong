"""General Expert 测试：鉴权、JSON 结果、needsData/needsSafety 与失败兜底。"""

import pytest
from fastapi.testclient import TestClient

import services.general.api as api_module
import services.general.expert as expert_module
from app.config import settings
from services.general.main import app


@pytest.fixture
def general_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_answer_requires_internal_token(general_client):
    response = general_client.post(
        "/internal/answer",
        headers={"X-Internal-Token": "wrong"},
        json={"query": "跑步有什么好处"},
    )
    assert response.status_code == 401


def test_answer_returns_expert_result(general_client, monkeypatch):
    async def fake_answer(query, conversation_brief, data_result=None, safety_result=None):
        assert query == "跑步有什么好处"
        assert data_result is None
        return {
            "answer": "跑步可以提升心肺耐力。",
            "sources": [],
            "needsData": False,
            "needsSafety": False,
            "latencyMs": 8,
        }

    monkeypatch.setattr(api_module, "answer_question", fake_answer)

    response = general_client.post(
        "/internal/answer",
        json={"query": "跑步有什么好处", "conversationBrief": "用户: 你好"},
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "跑步可以提升心肺耐力。"


async def test_expert_parses_json_and_data_result(monkeypatch):
    captured: dict = {}

    async def fake_chat_json(system, user, max_tokens=900, timeout=None, usage_out=None, json_mode=False):
        captured["prompt"] = user
        return {
            "answer": "结合你的数据，今天适合轻松活动。",
            "sources": [],
            "needsData": False,
            "needsSafety": False,
        }

    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.answer_question(
        "今天怎么安排",
        "用户: 最近很累",
        data_result={"summary": "今天积分 25"},
    )

    assert result["answer"].startswith("结合你的数据")
    assert "今天积分 25" in captured["prompt"]
    assert result["needsData"] is False
    assert result["available"] is True


async def test_expert_falls_back_when_llm_fails(monkeypatch):
    async def broken_chat_json(*args, **kwargs):
        raise TimeoutError("llm timeout")

    monkeypatch.setattr(expert_module, "chat_json", broken_chat_json)

    result = await expert_module.answer_question("你好", "")

    assert "暂时无法回答" in result["answer"]
    assert result["available"] is False
    assert result["needsData"] is False
    assert result["needsSafety"] is False
