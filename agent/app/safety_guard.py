"""安全结果兜底、可读文案与禁用动作冲突检测。

在架构中的角色：Safety Expert 不可用时给保守结果；Coordinator 和 Training Expert 共用
同一套“计划是否包含被禁止动作”的确定性检查，避免只相信 LLM 的 respectsConstraints。

被谁调用：app/chat_service.py、services/training/expert.py、services/safety/expert.py。
依赖：标准库 re。
"""

import re

RISK_LEVELS = {"low", "medium", "high", "unknown"}

# 同一分句里出现这些词，视为“限制/否定”，不再判定为违反约束
NEGATIONS = ("避免", "不要", "禁止", "不能", "不建议", "暂停", "减少", "替代", "改为", "不可")

# 约束开头常见的动词，去掉后得到具体动作词，例如“避免跑步” -> “跑步”
_ACTION_PREFIX = re.compile(r"^(避免|不要|禁止|不能|不建议|暂停|减少)\s*")
# 约束里可能用逗号/顿号分隔多个动作，先拆开再做前缀判断
_CONSTRAINT_SPLIT = re.compile(r"[，,。；;\n、]")
# 一个约束里可能组合多个动作，例如“避免跑步和跳跃”
_ACTION_SPLIT = re.compile(r"[和及、/]")


def as_bool(value) -> bool:
    """严格解析模型返回的布尔值，避免 bool("false") == True 的陷阱。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y", "是", "允许", "可以"}
    return False


def conservative_safety(reason: str = "安全评估服务不可用") -> dict:
    """Safety 失败时的保守结果：默认不允许，风险未知。"""
    return {
        "allowed": False,
        "riskLevel": "unknown",
        "constraints": [],
        "blockedReasons": [reason],
        "safeAlternatives": [],
        "sources": [],
    }


def _list(value) -> list[str]:
    """把模型返回的列表规整成去空字符串的列表。"""
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def safety_answer(result: dict | None) -> str:
    """把 SafetyResult 转成用户可读的安全建议，不额外调用 LLM。"""
    result = result or conservative_safety()
    allowed = bool(result.get("allowed"))
    risk = str(result.get("riskLevel") or "unknown")
    constraints = _list(result.get("constraints"))
    blocked = _list(result.get("blockedReasons"))
    alternatives = _list(result.get("safeAlternatives"))

    if not allowed:
        lines = ["根据安全评估，暂不建议继续。", f"风险等级：{risk}。"]
        if blocked:
            lines.append("原因：" + "；".join(blocked) + "。")
        if constraints:
            lines.append("限制：" + "；".join(constraints) + "。")
        if alternatives:
            lines.append("可考虑：" + "；".join(alternatives) + "。")
        lines.append("如症状持续或加重，请咨询医生或专业教练。")
        return "\n".join(lines)

    if not constraints:
        return "可以进行，注意控制强度并关注身体反馈。"
    lines = ["可以进行，但请遵守以下限制："]
    lines.extend(f"- {item}" for item in constraints)
    if alternatives:
        lines.append("可替代动作：" + "；".join(alternatives) + "。")
    lines.append("训练中如出现疼痛或不适，请立即停止并咨询专业人士。")
    return "\n".join(lines)


def _forbidden_actions(result: dict) -> list[str]:
    """从 constraints 提取具体动作词。

    只认 constraints，不把 blockedReasons 当动作：blockedReasons 是原因描述，
    例如“膝关节急性疼痛”，把它当动作会让“若膝关节急性疼痛加重则休息”被误判。
    约束可能写成“膝盖有伤，避免跑步和跳跃”，因此先按标点拆句，只处理以
    “避免/不要/禁止…”开头的片段，再把“跑步和跳跃”拆成两个动作。
    """
    actions: list[str] = []
    for item in _list(result.get("constraints")):
        for part in _CONSTRAINT_SPLIT.split(item):
            part = part.strip()
            if not _ACTION_PREFIX.match(part):
                continue
            rest = _ACTION_PREFIX.sub("", part).strip()
            for action in _ACTION_SPLIT.split(rest):
                action = action.strip()
                if action and len(action) <= 20 and action not in actions:
                    actions.append(action)
    return actions


def find_violation(text: str, result: dict | None) -> str | None:
    """在最终文本中查找未被否定的禁用动作；命中时返回该动作。

    以句号/分号/逗号/换行切分句，同一句里出现“避免/不要”等否定词则跳过，
    这样“避免跑步”不会被误判，“周一跑步”会被拦截；“不建议空腹训练，
    安排周一跑步”也能在第二个分句命中。
    """
    if not result:
        return None
    actions = _forbidden_actions(result)
    if not actions:
        return None
    for clause in re.split(r"[。；;\n，,]", text or ""):
        clause = clause.strip()
        if not clause:
            continue
        if any(negation in clause for negation in NEGATIONS):
            continue
        for action in actions:
            if action in clause:
                return action
    return None
