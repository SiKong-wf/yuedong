"""路由测试：规则优先、LLM 只兜底、LLM 失败回退 general。"""

import pytest

from app import routing


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("我今天多少积分", "data"),
        ("我的排名是多少", "data"),
        ("推荐一些商品", "data"),
        ("我的运动记录", "data"),
        ("这周怎么安排训练", "training"),
        ("给我一个训练计划", "training"),
        ("膝盖疼能不能跑步", "safety"),
        ("我受伤了还能运动吗", "safety"),
        ("这个动作安全吗", "safety"),
        ("心脏病能高强度训练吗", "safety"),
        ("我膝盖有伤，这周怎么练", "training"),
    ],
)
def test_rule_route_hits_expected_route(message, expected):
    decision = routing.rule_route(message)
    assert decision is not None
    assert decision.route == expected


def test_rule_route_returns_none_for_unmatched_question():
    assert routing.rule_route("跑步有什么好处") is None


async def test_route_query_uses_llm_only_when_rules_miss(monkeypatch):
    calls: list[str] = []

    async def fake_llm_route(message: str):
        calls.append(message)
        return routing.RouteDecision("general", False, False, "一般问答", "llm")

    decision = await routing.route_query("跑步有什么好处", router=fake_llm_route)

    assert decision.route == "general"
    assert decision.source == "llm"
    assert calls == ["跑步有什么好处"]


async def test_route_query_does_not_call_llm_when_rule_hits(monkeypatch):
    async def fail_router(message: str):
        raise AssertionError("规则命中时不应调用 LLM 路由")

    decision = await routing.route_query("我今天多少积分", router=fail_router)

    assert decision.route == "data"
    assert decision.source == "rule"


async def test_route_query_falls_back_to_general_when_llm_fails(monkeypatch):
    async def broken_router(message: str):
        raise TimeoutError("路由超时")

    decision = await routing.route_query("跑步有什么好处", router=broken_router)

    assert decision.route == "general"
    assert decision.source == "fallback"
    assert "路由失败" in decision.reason


async def test_llm_route_normalizes_training_flags(monkeypatch):
    async def fake_chat_json(system, user, max_tokens=900, timeout=None, json_mode=False):
        return {"route": "training", "needs_data": False, "needs_safety": False, "reason": "要计划"}

    monkeypatch.setattr(routing, "chat_json", fake_chat_json)

    decision = await routing.llm_route("帮我提升体能")

    assert decision.route == "training"
    assert decision.needs_data is True
    assert decision.needs_safety is True


async def test_llm_route_rejects_unknown_route(monkeypatch):
    async def fake_chat_json(system, user, max_tokens=900, timeout=None, json_mode=False):
        return {"route": "unknown"}

    monkeypatch.setattr(routing, "chat_json", fake_chat_json)

    with pytest.raises(ValueError):
        await routing.llm_route("随便问问")
