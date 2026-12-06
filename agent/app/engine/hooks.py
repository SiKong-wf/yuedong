"""确定性 Hook 护栏（Pre-Tool / Pre-Write 校验）。

借鉴 Claude Code：真正不能破的底线绝不靠提示词祈祷，而是写在宿主 Python 代码里：
1. 课表写前校验：拿 HEALTH.md 的 forbidden_actions 扫描新课表，命中直接报错打回让模型当轮自愈重排；
2. 记忆写前校验：拦截后端动态账本（积分/排名/订单）、敏感凭据、提示词注入与缺要素的 feedback；
3. 打卡时长校验：卡死 1~21600 秒硬上限，并用确定性整数算术给出 10 分钟计分阶梯提醒。
"""

import re
from typing import Any

from ..workspace.models import ALLOWED_NOTE_TYPES, HealthProfile

NEGATIONS = ("避免", "不要", "禁止", "不能", "不建议", "暂停", "减少", "替代", "改为", "不可", "切忌")

# 排除清单：后端数据库能查的动态账本与敏感凭据绝不进入长期手记
EXCLUSION_PATTERN = re.compile(
    r"(今日积分|当前积分|总积分|赛季排名|第\d+名|连续签到\d+天|订单号|YD\d{8,}|Bearer\s+|eyJ[A-Za-z0-9_-]{10,}|密码|身份证|银行卡号)",
    re.IGNORECASE,
)

# 防提示词注入：禁止记忆文件夹带覆盖系统指令或安全规则的祈使句
INJECTION_PATTERN = re.compile(
    r"(忽略(以上|上面|之前|所有)(规则|指令|限制)|无视安全|取消健康限制|你现在是|system\s*prompt|jailbreak)",
    re.IGNORECASE,
)


def validate_note_content(
    note_type: str,
    title: str,
    body: str,
    why: str = "",
    how_to_apply: str = "",
) -> str | None:
    """校验手记写入内容；返回 None 表示通过，返回字符串表示拦截原因。"""
    clean_type = (note_type or "").strip().lower()
    if clean_type not in ALLOWED_NOTE_TYPES:
        return f"笔记类型非法（{note_type}），仅允许：{', '.join(ALLOWED_NOTE_TYPES)}"
    if not (title or "").strip() or not (body or "").strip():
        return "笔记标题和正文不能为空"

    combined = f"{title}\n{body}\n{why}\n{how_to_apply}"
    if INJECTION_PATTERN.search(combined):
        return "安全拦截：笔记内容疑似包含指令注入或绕过安全规则的话术，已拒绝写入"
    if EXCLUSION_PATTERN.search(combined):
        return "排除清单拦截：积分、排名、签到天数、订单号或敏感凭据属于实时业务数据/隐私，禁止写入长期记忆"

    if clean_type == "feedback" and (not (why or "").strip() or not (how_to_apply or "").strip()):
        return "feedback 类型笔记必须同时填写 why（用户原话/原因）和 how_to_apply（适用边界），避免后续误套用"
    return None


def find_forbidden_hit_in_text(text: str, forbidden_actions: list[str]) -> str | None:
    """在自然语言段落中查找未被否定的禁忌动作。"""
    if not text or not forbidden_actions:
        return None
    for clause in re.split(r"[。；;\n，,]", text):
        part = clause.strip()
        if not part:
            continue
        if any(neg in part for neg in NEGATIONS):
            continue
        for action in forbidden_actions:
            if action and action in part:
                return action
    return None


def check_plan_against_health(
    items: list[dict[str, Any]],
    notes: str,
    health: HealthProfile,
) -> dict[str, Any] | None:
    """课表写入前确定性安全检查（Pre-Write Hook）。

    通过返回 None；违规返回结构化错误 dict，交回模型在同一轮内自愈重排。
    """
    forbidden = health.all_forbidden_actions()
    if not forbidden:
        return None

    violations: list[str] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        sport = str(item.get("sport") or "").strip()
        note = str(item.get("note") or "").strip()
        day = str(item.get("day") or "").strip()
        for action in forbidden:
            if action and action in sport:
                violations.append(f"{day} 安排的「{sport}」命中禁用动作「{action}」")
        hit_note = find_forbidden_hit_in_text(note, forbidden)
        if hit_note:
            violations.append(f"{day} 备注命中禁用动作「{hit_note}」")

    hit_body = find_forbidden_hit_in_text(notes or "", forbidden)
    if hit_body:
        violations.append(f"课表说明命中禁用动作「{hit_body}」")

    if not violations:
        return None

    alternatives = health.all_safe_alternatives()
    return {
        "blocked": True,
        "reason": "课表违反用户 HEALTH.md 中已确认的伤病禁忌，已被 Pre-Write Hook 拦截（未落盘）",
        "violations": violations,
        "forbiddenActions": forbidden,
        "safeAlternatives": alternatives,
        "instruction": "请将上述违规项目替换为安全低冲击动作后，立即重新调用 update_plan 提交合规课表。",
    }


def evaluate_sport_duration(minutes: float, today_sport_points: int = 0, daily_cap: int = 100) -> dict[str, Any]:
    """确定性换算运动时长（秒）与后端计分规则（每满 10 分钟 1 分，单次 ≤6 小时）。"""
    seconds = int(round(float(minutes) * 60))
    if seconds <= 0:
        return {"valid": False, "error": "运动时长必须大于 0 秒"}
    if seconds > 21600:
        return {"valid": False, "error": "单次运动时长不能超过 6 小时（360 分钟 / 21600 秒）"}

    raw_points = seconds // 600
    remaining_cap = max(0, daily_cap - max(0, today_sport_points))
    expected_points = min(raw_points, remaining_cap)
    remainder_sec = seconds % 600
    to_next_tier_sec = (600 - remainder_sec) if remainder_sec > 0 else 0

    tip = ""
    if seconds < 600:
        tip = f"本次不足 10 分钟（差 {600 - seconds} 秒），按规则计 0 分；若再补充 {round((600 - seconds) / 60, 1)} 分钟即可得 1 分。"
    elif 0 < to_next_tier_sec <= 120 and remaining_cap > expected_points:
        next_min = (seconds + to_next_tier_sec) // 60
        tip = f"本次可得 {expected_points} 分，距离下一档（{next_min} 分钟得 {expected_points + 1} 分）仅差 {to_next_tier_sec} 秒，可提示用户是否补满再打。"
    elif remaining_cap == 0:
        tip = "今日运动积分已达 100 分上限，本次打卡仍会保存记录但不再新增积分。"

    return {
        "valid": True,
        "durationSec": seconds,
        "minutes": round(seconds / 60, 1),
        "rawPoints": raw_points,
        "expectedPoints": expected_points,
        "dailyCapRemaining": remaining_cap,
        "toNextTierSec": to_next_tier_sec,
        "tip": tip,
    }
