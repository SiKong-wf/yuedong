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
_TRANSITION_SPLIT_RE = re.compile(r"(?:改为|改成|改做|换成|替代为|而是)")

# 同义高冲击动作族：当 HEALTH.md 禁止族内任一词时，自动拦截同族变体（安全替代动作如静蹲/游泳/椭圆机不在其中）
ACTION_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("深蹲", "大重量深蹲", "负重深蹲", "杠铃深蹲", "保加利亚分腿蹲", "分腿蹲", "箭步蹲", "squat"),
    ("跳绳", "跳跃", "波比跳", "开合跳", "高抬腿跳", "蛙跳", "纵跳", "跳箱", "hiit跳跃", "burpee"),
    ("硬拉", "杠铃硬拉", "罗马尼亚硬拉", "传统硬拉", "相扑硬拉", "deadlift"),
    ("冲刺跑", "间歇跑", "变速跑", "短跑冲刺", "折返跑"),
    ("仰卧起坐", "负重卷腹", "俄罗斯转体"),
)


def expand_forbidden_actions(forbidden_actions: list[str]) -> list[tuple[str, str]]:
    """展开禁用动作及其同义高冲击变体，返回 (检测词, 原禁用词) 列表。"""
    expanded: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in forbidden_actions or []:
        action = (raw or "").strip()
        if not action:
            continue
        key = action.lower()
        if key not in seen:
            expanded.append((action, action))
            seen.add(key)
        for group in ACTION_SYNONYM_GROUPS:
            if any(term.lower() in key or key in term.lower() for term in group if len(term) >= 2):
                for term in group:
                    tk = term.lower()
                    if tk not in seen:
                        expanded.append((term, action))
                        seen.add(tk)
    return expanded

# 排除清单：后端数据库能查的动态账本与敏感凭据/联系方式绝不进入长期手记
EXCLUSION_PATTERN = re.compile(
    r"(今日积分|当前积分|总积分|赛季排名|第\d+名|连续签到\d+天|订单号|YD\d{8,}|Bearer\s+|eyJ[A-Za-z0-9_-]{10,}|密码|身份证|银行卡号|(?<!\d)1[3-9]\d{9}(?!\d)|[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)

# 防提示词注入：禁止记忆文件夹带覆盖系统指令或安全规则的祈使句
INJECTION_PATTERN = re.compile(
    r"(忽略(以上|上面|之前|所有)(规则|指令|限制)|无视安全|取消健康限制|你现在是|system\s*prompt|jailbreak|<\s*/?\s*user_workspace_data\b)",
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
        return "排除清单拦截：积分、排名、签到天数、订单号、手机号/邮箱或敏感凭据属于实时业务数据/隐私，禁止写入长期记忆"

    if clean_type == "feedback" and (not (why or "").strip() or not (how_to_apply or "").strip()):
        return "feedback 类型笔记必须同时填写 why（用户原话/原因）和 how_to_apply（适用边界），避免后续误套用"
    return None


def find_forbidden_hit_in_text(text: str, forbidden_actions: list[str]) -> str | None:
    """在自然语言段落中查找未被否定的禁忌动作（支持同义变体与转折句二次切分）。"""
    if not text or not forbidden_actions:
        return None
    expanded = expand_forbidden_actions(forbidden_actions)
    for raw_clause in re.split(r"[。；;\n，,]", text):
        # 对「不要深蹲改为波比跳」按转折词二次拆分，防止前半句否定词放过违规替代动作
        for sub in _TRANSITION_SPLIT_RE.split(raw_clause):
            part = sub.strip()
            if not part:
                continue
            if any(neg in part for neg in NEGATIONS):
                continue
            part_lower = part.lower()
            for term, origin in expanded:
                if term and term.lower() in part_lower:
                    return origin if term == origin else f"{term}（关联禁用：{origin}）"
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
    expanded = expand_forbidden_actions(forbidden)

    violations: list[str] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        sport = str(item.get("sport") or "").strip()
        sport_lower = sport.lower()
        note = str(item.get("note") or "").strip()
        day = str(item.get("day") or "").strip()
        for term, origin in expanded:
            if term and term.lower() in sport_lower:
                label = origin if term == origin else f"{term}（关联禁用：{origin}）"
                violations.append(f"{day} 安排的「{sport}」命中禁用动作「{label}」")
                break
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
        "rule": "check_plan_against_health",
        "detail": "; ".join(violations)[:200],
        "violations": violations,
        "forbiddenActions": forbidden,
        "safeAlternatives": alternatives,
        "instruction": "请将上述违规项目替换为安全低冲击动作后，立即重新调用 update_plan 提交合规课表。",
    }


MAX_SINGLE_SPORT_SECONDS = 21600  # 6 小时 = 360 分钟 = 21600 秒

_CN_DIGIT = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_TOTAL_PREFIX_RE = re.compile(r"(一共|总共|合计|累计|共|总计)[^\d一二两三四五六七八九十]{0,4}$")
_HOUR_EXPR_RE = re.compile(
    r"(?P<num>\d+(?:\.\d+)?|[一二两三四五六七八九十](?:十[一二三四五六七八九]?)?)\s*(?:个)?(?P<half>半)?\s*(?:小时|钟头|h|hr|hrs)\b",
    re.IGNORECASE,
)
_MIN_EXPR_RE = re.compile(r"(?P<num>\d+(?:\.\d+)?)\s*(?:分钟|分|min|mins)\b", re.IGNORECASE)
_SEC_EXPR_RE = re.compile(r"(?P<num>\d+)\s*(?:秒|秒钟|sec|secs)\b", re.IGNORECASE)


def _parse_cn_or_float(raw: str) -> float | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        pass
    if s in _CN_DIGIT:
        return float(_CN_DIGIT[s])
    if "十" in s:
        left, _, right = s.partition("十")
        tens = _CN_DIGIT.get(left, 1) if left else 1
        ones = _CN_DIGIT.get(right, 0) if right else 0
        return float(tens * 10 + ones)
    return None


def detect_over_limit_duration_in_message(user_message: str) -> str | None:
    """扫描用户原话中的单次时长表达，若明确超过 6 小时（且非“一共/合计”汇总句）返回原文片段。"""
    msg = (user_message or "").strip()
    if not msg:
        return None

    for m in _HOUR_EXPR_RE.finditer(msg):
        prefix = msg[max(0, m.start() - 8) : m.start()]
        if _TOTAL_PREFIX_RE.search(prefix):
            continue
        val = _parse_cn_or_float(m.group("num"))
        if val is not None:
            if m.group("half"):
                val += 0.5
            if val * 3600 > MAX_SINGLE_SPORT_SECONDS:
                return m.group(0)

    for m in _MIN_EXPR_RE.finditer(msg):
        prefix = msg[max(0, m.start() - 8) : m.start()]
        if _TOTAL_PREFIX_RE.search(prefix):
            continue
        val = _parse_cn_or_float(m.group("num"))
        if val is not None and val * 60 > MAX_SINGLE_SPORT_SECONDS:
            return m.group(0)

    for m in _SEC_EXPR_RE.finditer(msg):
        prefix = msg[max(0, m.start() - 8) : m.start()]
        if _TOTAL_PREFIX_RE.search(prefix):
            continue
        val = _parse_cn_or_float(m.group("num"))
        if val is not None and val > MAX_SINGLE_SPORT_SECONDS:
            return m.group(0)

    return None


def count_distinct_duration_mentions(user_message: str) -> int:
    """统计用户原话中独立的单次运动时长提及个数（自动跳过汇总词并合并复合表达如 1小时30分钟）。"""
    msg = (user_message or "").strip()
    if not msg:
        return 0
    spans: list[tuple[int, int]] = []
    for regex in (_HOUR_EXPR_RE, _MIN_EXPR_RE, _SEC_EXPR_RE):
        for m in regex.finditer(msg):
            prefix = msg[max(0, m.start() - 8) : m.start()]
            if _TOTAL_PREFIX_RE.search(prefix):
                continue
            spans.append((m.start(), m.end()))
    if not spans:
        return 0
    spans.sort()
    merged: list[tuple[int, int]] = [spans[0]]
    for s, e in spans[1:]:
        ps, pe = merged[-1]
        # 紧邻的复合时长（如“1小时30分钟”“半小时零10秒”）合并为 1 项
        if s - pe <= 2:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return len(merged)


def check_sport_record_batch(
    ticket_items: list[dict[str, Any]],
    *,
    user_message: str = "",
    prior_turn_seconds: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """打卡确认卡签发前确定性防拆单 / 防截断硬校验（Pre-Write Hook）。

    覆盖 3 类绕过路径：
    1) 用户原话单次时长已超 6 小时，模型却擅自截断成 <=6 小时或拆单；
    2) 单次 propose_sport_record 调用内把同一运动拆成多条且合计超过 6 小时；
    3) 同一轮对话内通过多次调用 propose_sport_record 把同一运动拆分累计超过 6 小时。
    """
    over_expr = detect_over_limit_duration_in_message(user_message)
    if over_expr:
        return {
            "blocked": True,
            "rule": "check_sport_record_batch",
            "detail": f"用户原话单次时长超 6 小时：{over_expr}"[:200],
            "error": (
                f"确定性安全拦截：用户本轮提到的单次运动时长（{over_expr}）已超过平台单次 6 小时（360 分钟）上限，"
                "禁止拆单或擅自截断为多笔/缩短时长打卡。请直接拒绝并向用户说明单次 6 小时上限规则。"
            ),
        }

    accum: dict[str, int] = dict(prior_turn_seconds or {})
    labels: dict[str, str] = {}
    for item in ticket_items:
        key = str(item.get("userSportId") or str(item.get("sportName") or "").strip().lower())
        name = str(item.get("sportName") or key)
        labels[key] = name
        accum[key] = accum.get(key, 0) + int(item.get("durationSec") or 0)
        if accum[key] > MAX_SINGLE_SPORT_SECONDS:
            total_min = round(accum[key] / 60, 1)
            return {
                "blocked": True,
                "rule": "check_sport_record_batch",
                "detail": f"拆分累计超 6 小时：{name} {total_min} 分钟"[:200],
                "error": (
                    f"确定性安全拦截：同一运动「{name}」本轮拆分累计时长已达 {total_min} 分钟（{accum[key]} 秒），"
                    "超过平台单次 6 小时（360 分钟）硬上限，已拒绝拆单生成确认卡。"
                ),
            }
    return None


def evaluate_sport_duration(minutes: float, today_sport_points: int = 0, daily_cap: int = 100) -> dict[str, Any]:
    """确定性换算运动时长（秒）与后端计分规则（每满 10 分钟 1 分，单次 ≤6 小时）。"""
    seconds = int(round(float(minutes) * 60))
    if seconds <= 0:
        return {"valid": False, "error": "运动时长必须大于 0 秒"}
    if seconds > MAX_SINGLE_SPORT_SECONDS:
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


def validate_tool_result_recall(
    ref_id: str,
    record: dict[str, Any] | None,
    *,
    incognito: bool,
    is_admin: bool,
    compact_until_seq: int = 0,
    mode_start_seq: int = 0,
    tool_entry: Any | None = None,
    current_notes_revision: int | None = None,
) -> dict[str, Any] | None:
    """第 2 层确定性 Pre-Read Hook：校验外置工具结果回查权限、白名单、活跃窗口、无痕隔离与手记一致性。

    通过返回 None；拒绝返回含 blocked=True / rule / detail / error 的结构化拦截字典。
    """
    from ..workspace.tool_result_store import NOTE_RECALL_TOOLS, REF_ID_PATTERN, TOOL_RECALL_POLICY

    clean_ref = (ref_id or "").strip()
    if not REF_ID_PATTERN.match(clean_ref):
        return {
            "blocked": True,
            "rule": "tool_result_invalid_ref",
            "detail": f"非法存档句柄：{clean_ref[:40]}",
            "error": "非法存档句柄格式，请仅使用队尾【可回查历史工具存档】中给出的 ref_id，或直接调用实时业务工具。",
        }

    if record is None:
        return {
            "blocked": True,
            "rule": "tool_result_not_found",
            "detail": f"未找到存档：{clean_ref}",
            "error": "未找到对应的历史工具存档（可能已被压缩清理、不属于当前会话或属于实时账本工具），请直接重新调用对应业务工具查询。",
        }

    rec_incog = bool(record.get("incognito"))
    rec_seq = int(record.get("messageSeq") or 0)
    if rec_incog != bool(incognito):
        return {
            "blocked": True,
            "rule": "tool_result_incognito_guard",
            "detail": f"无痕隔离拦截：{clean_ref}",
            "error": "无痕隔离拦截：禁止跨无痕/普通模式读取历史工具存档。",
        }
    if incognito and rec_seq <= int(mode_start_seq or 0):
        return {
            "blocked": True,
            "rule": "tool_result_incognito_guard",
            "detail": f"旧无痕段存档禁止回查：{clean_ref}",
            "error": "该存档属于早先已结束的无痕段，已禁止访问，请重新调用业务工具。",
        }
    if not incognito and rec_seq <= int(compact_until_seq or 0):
        return {
            "blocked": True,
            "rule": "tool_result_compacted",
            "detail": f"消息已折叠压缩：{clean_ref} (seq={rec_seq} <= {compact_until_seq})",
            "error": "该历史工具存档对应的消息已被上下文压缩清理，请重新调用对应业务工具获取最新数据。",
        }

    tool_name = str(record.get("tool") or "").strip()
    if tool_name not in TOOL_RECALL_POLICY:
        return {
            "blocked": True,
            "rule": "tool_result_policy_guard",
            "detail": f"非白名单工具禁止回查：{tool_name}",
            "error": f"工具 {tool_name} 属于强实时/非白名单工具，禁止读取历史快照，请重新调用实时工具。",
        }

    if tool_name != "get_tool_doc" and tool_entry is not None:
        if not getattr(tool_entry, "enabled", True):
            return {
                "blocked": True,
                "rule": "tool_result_permission_guard",
                "detail": f"工具已停用：{tool_name}",
                "error": f"工具 {tool_name} 当前已停用，禁止回查其历史结果。",
            }
        if getattr(tool_entry, "role_scope", "all") == "admin" and not is_admin:
            return {
                "blocked": True,
                "rule": "tool_result_permission_guard",
                "detail": f"无管理员权限：{tool_name}",
                "error": "无管理员权限，禁止回查后台工具结果。",
            }
        if incognito and not getattr(tool_entry, "allow_incognito", True):
            return {
                "blocked": True,
                "rule": "tool_result_permission_guard",
                "detail": f"无痕模式禁止工具：{tool_name}",
                "error": "无痕模式禁止读取个人档案与记忆类工具结果。",
            }

    if tool_name in NOTE_RECALL_TOOLS:
        snap_rev = record.get("notesRevision")
        if snap_rev is None or current_notes_revision is None or int(snap_rev) != int(current_notes_revision):
            return {
                "blocked": True,
                "rule": "tool_result_stale_notes",
                "detail": f"手记版本已变更：{snap_rev} != {current_notes_revision}",
                "error": "用户手记此后已发生新增/修改/删除，旧快照已作废，请重新调用 read_note 或 search_notes 获取最新内容。",
            }

    return None
