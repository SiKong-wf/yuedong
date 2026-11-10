"""安全兜底与冲突检测测试：不依赖 LLM。"""

from app.safety_guard import (
    conservative_safety,
    find_violation,
    safety_answer,
)


def test_conservative_safety_shape():
    result = conservative_safety("安全评估服务不可用")

    assert result["allowed"] is False
    assert result["riskLevel"] == "unknown"
    assert result["blockedReasons"] == ["安全评估服务不可用"]
    assert result["constraints"] == []


def test_safety_answer_for_veto_contains_reason_and_advice():
    text = safety_answer({
        "allowed": False,
        "riskLevel": "high",
        "constraints": ["避免跑步"],
        "blockedReasons": ["膝关节急性疼痛"],
        "safeAlternatives": ["游泳"],
    })

    assert "暂不建议" in text
    assert "膝关节急性疼痛" in text
    assert "游泳" in text
    assert "咨询医生" in text


def test_safety_answer_for_allowed_contains_constraints():
    text = safety_answer({
        "allowed": True,
        "riskLevel": "medium",
        "constraints": ["避免跑步", "避免深蹲"],
        "blockedReasons": [],
        "safeAlternatives": ["骑行"],
    })

    assert "可以进行" in text
    assert "避免跑步" in text
    assert "骑行" in text


def test_find_violation_detects_unnegated_action():
    safety = {
        "constraints": ["避免跑步"],
        "blockedReasons": [],
    }

    assert find_violation("周一跑步 5 公里，周三游泳。", safety) == "跑步"


def test_find_violation_ignores_negated_action():
    safety = {
        "constraints": ["避免跑步"],
        "blockedReasons": [],
    }

    assert find_violation("周一游泳，避免跑步和跳跃。", safety) is None
    assert find_violation("不要跑步，改为骑行。", safety) is None


def test_find_violation_returns_none_without_constraints():
    assert find_violation("周一跑步", {}) is None
