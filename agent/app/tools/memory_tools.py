"""文件级长期记忆与课表工具（带确定性 Hook 拦截与真实引用遥测）。"""

import logging
from typing import Any

from ..actions.ticket_store import create_ticket
from ..auth import UserIdentity
from ..engine.hooks import check_plan_against_health, validate_note_content
from ..gateway_client import GatewayClient, GatewayError, gateway_client
from ..workspace.health_store import read_health
from ..workspace.memory_store import forget_by_query, read_note, save_note, search_notes
from ..workspace.plan_store import save_plan

logger = logging.getLogger(__name__)


async def tool_read_note(identity: UserIdentity, slug: str) -> dict[str, Any]:
    """L0 读：按 slug 精读手记正文，同时记录真实引用遥测（used_count + 1）。"""
    entry = await read_note(identity.user_id, slug, track_usage=True)
    if entry is None:
        return {"found": False, "error": f"未找到标识为 {slug} 的手记"}
    return {"found": True, "note": entry.to_dict()}


async def tool_search_notes(identity: UserIdentity, query: str) -> dict[str, Any]:
    """L0 读：跨活跃与已淡出手记按关键词检索。"""
    results = await search_notes(identity.user_id, query, include_retired=True, limit=8)
    return {"count": len(results), "notes": results}


async def tool_save_note(
    identity: UserIdentity,
    *,
    note_type: str,
    title: str,
    body: str,
    hook: str = "",
    why: str = "",
    how_to_apply: str = "",
    slug: str | None = None,
    expires: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L1 轻写：经 Pre-Write Hook 校验后写入 notes/*.md 并重建 MEMORY.md。"""
    err = validate_note_content(note_type, title, body, why, how_to_apply)
    if err:
        return {"saved": False, "blocked": True, "rule": "validate_note_content", "error": err}, None

    entry = await save_note(
        identity.user_id,
        note_type=note_type,
        title=title,
        hook=hook,
        body=body,
        why=why,
        how_to_apply=how_to_apply,
        slug=slug,
        expires=expires,
    )
    notice = {
        "kind": "memory_saved",
        "slug": entry.slug,
        "text": f"已记住（{entry.note_type}）：{entry.title}",
        "undoable": True,
    }
    return {"saved": True, "note": entry.to_dict()}, notice


async def tool_forget_note(
    identity: UserIdentity,
    query_or_slug: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L1 轻写：唯一命中直接淡出到 retired/；多条模糊命中返回候选列表让模型当场追问。"""
    res = await forget_by_query(identity.user_id, query_or_slug)
    if res["status"] == "forgotten":
        title = res.get("title") or res.get("slug")
        notice = {
            "kind": "memory_forgotten",
            "slug": res.get("slug"),
            "text": f"已淡出记忆：{title}",
            "restorable": True,
        }
        return res, notice
    return res, None


async def tool_update_plan(
    identity: UserIdentity,
    *,
    title: str,
    goal: str = "",
    items: list[dict[str, Any]] | None = None,
    notes: str = "",
    allow_unmatched: bool = False,
    gw: GatewayClient | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L1 轻写（Pre-Write 健康红线 Hook + 运动项目强一致等值匹配门禁）。"""
    raw_items = [item for item in (items or []) if isinstance(item, dict)]

    # 门禁 1（最高优先）：伤病红线硬拦截，避免出现“先问要不要新增禁用动作”的顺序倒挂
    health = await read_health(identity.user_id)
    violation = check_plan_against_health(raw_items, notes, health)
    if violation is not None:
        # 不写盘！把结构化违规报告退回给模型，驱动模型当轮自动替换动作并重调 update_plan
        return violation, None

    # 门禁 2：实时查询用户「我的运动」，做严格等值匹配并自动绑定 user_sport_id
    client = gw or gateway_client
    resolved_items: list[dict[str, Any]] = [dict(item) for item in raw_items]
    unmatched_sports: list[str] = []
    gateway_warning: str | None = None

    my_sports_raw: Any = None
    try:
        my_sports_raw = await client.get("/api/sport/my-types", identity.token, params={"all": "false"})
    except GatewayError as exc:
        logger.warning("update_plan 查询我的运动失败，降级保存课表：%s", exc)
        gateway_warning = f"暂时无法校验「我的运动」列表（{exc}），已按原样保存课表，待恢复后对账。"

    if isinstance(my_sports_raw, list):
        existing_sports: list[dict[str, Any]] = []
        exact_by_name: dict[str, dict[str, Any]] = {}
        for row in my_sports_raw:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()
            sport_id = row.get("id")
            if not name or sport_id is None:
                continue
            try:
                clean_id = int(sport_id)
            except (TypeError, ValueError):
                continue
            entry = {"id": clean_id, "name": name}
            existing_sports.append(entry)
            exact_by_name.setdefault(name.lower(), entry)

        seen_unmatched: set[str] = set()
        for item in resolved_items:
            sport_name = str(item.get("sport") or "").strip()
            if not sport_name:
                continue
            matched = exact_by_name.get(sport_name.lower())
            if matched is not None:
                item["sport"] = matched["name"]
                item["user_sport_id"] = matched["id"]
            else:
                item.pop("user_sport_id", None)
                item.pop("userSportId", None)
                key = sport_name.lower()
                if key not in seen_unmatched:
                    seen_unmatched.add(key)
                    unmatched_sports.append(sport_name)

        if unmatched_sports and not allow_unmatched:
            # 刻意不设置 blocked=True，避免将正常业务确认混入 Trace 的安全 Hook 拦截指标
            return {
                "saved": False,
                "needsUserDecision": True,
                "unmatchedSports": unmatched_sports,
                "existingSports": existing_sports,
                "instruction": (
                    "课表草案包含用户「我的运动」中尚未创建的运动项目，本次暂未写入 PLAN.md。"
                    "若用户本轮尚未明确要求新增这些项目，严禁擅自调用 create_my_sport！"
                    "请先向用户展示完整课表草案并列出未创建项目，明确询问："
                    "（1）是否为你新增这些运动项目并保存课表；"
                    "（2）或替换为已有运动项目；"
                    "（3）或暂不新增、按临时项直接保存（用户明确同意不新增时，携带 allow_unmatched=true 重新调用 update_plan）。"
                ),
            }, None

    plan = await save_plan(
        identity.user_id,
        title=title,
        goal=goal,
        items=resolved_items,
        notes=notes,
    )
    notice = {
        "kind": "plan_updated",
        "text": f"已更新本周课表：{plan.title}（共 {len(plan.items)} 项）",
    }
    payload: dict[str, Any] = {"saved": True, "plan": plan.to_dict()}
    if unmatched_sports:
        payload["unmatchedSports"] = unmatched_sports
    if gateway_warning:
        payload["warning"] = gateway_warning
    return payload, notice


async def tool_propose_health_update(
    identity: UserIdentity,
    *,
    kind: str = "add",
    part: str = "",
    description: str = "",
    forbidden_actions: list[str] | None = None,
    safe_alternatives: list[str] | None = None,
    basic_info: str = "",
    equipment: list[str] | None = None,
    remove_equipment: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L2 敏感写：AI 绝不能直接修改 HEALTH.md，只能签发变更确认卡由用户确认。"""
    clean_kind = (kind or "add").strip().lower()
    if clean_kind not in ("add", "update", "resolve"):
        clean_kind = "add"

    clean_part = (part or "").strip()
    clean_desc = (description or "").strip()
    clean_basic = (basic_info or "").strip()
    clean_forb = [str(x).strip() for x in (forbidden_actions or []) if str(x or "").strip()]
    clean_alt = [str(x).strip() for x in (safe_alternatives or []) if str(x or "").strip()]
    clean_eq = [str(x).strip() for x in (equipment or []) if str(x or "").strip()]
    clean_rem_eq = [str(x).strip() for x in (remove_equipment or []) if str(x or "").strip()]

    is_condition_change = bool(clean_part or clean_desc or clean_forb or clean_alt or clean_kind == "resolve")

    if is_condition_change:
        title_map = {
            "add": "确认新增健康/伤病红线",
            "update": "确认更新健康档案",
            "resolve": "确认解除伤病限制",
        }
        title = title_map[clean_kind]
        warning = (
            "解除伤病限制后，教练将不再自动拦截对应禁用动作，请务必确认身体已完全恢复。"
            if clean_kind == "resolve"
            else "确认后将写入你的健康档案（HEALTH.md），后续排课将严格遵守这些限制。"
        )
    else:
        title = "确认更新运动条件与器械"
        warning = "确认后将同步到你的个人档案（HEALTH.md），后续排课与装备推荐将自动参考。"

    details: list[dict[str, str]] = []
    if clean_basic:
        details.append({"label": "基础画像", "value": clean_basic})
    if clean_eq:
        details.append({"label": "新增器械" if clean_rem_eq else "可用器械", "value": "、".join(clean_eq)})
    if clean_rem_eq:
        details.append({"label": "移除器械", "value": "、".join(clean_rem_eq)})
    if clean_part:
        details.append({"label": "身体部位", "value": clean_part})
    if clean_desc:
        details.append({"label": "情况描述", "value": clean_desc})
    if clean_forb:
        details.append({"label": "禁止动作", "value": "、".join(clean_forb)})
    if clean_alt:
        details.append({"label": "推荐替代", "value": "、".join(clean_alt)})

    if clean_part and clean_desc:
        summary = f"{clean_part}：{clean_desc}"
    elif clean_desc:
        summary = clean_desc
    else:
        summary_parts: list[str] = []
        if clean_basic:
            summary_parts.append(clean_basic)
        if clean_eq:
            summary_parts.append(f"新增器械：{'、'.join(clean_eq)}")
        if clean_rem_eq:
            summary_parts.append(f"移除器械：{'、'.join(clean_rem_eq)}")
        summary = "；".join(summary_parts) or "更新个人健康与运动条件档案"

    card = await create_ticket(
        identity.user_id,
        action_type="health_update",
        title=title,
        summary=summary,
        warning=warning,
        details=details,
        payload={
            "kind": clean_kind,
            "part": clean_part,
            "description": clean_desc,
            "forbiddenActions": clean_forb,
            "safeAlternatives": clean_alt,
            "basicInfo": clean_basic,
            "equipment": clean_eq,
            "removeEquipment": clean_rem_eq,
        },
    )
    return {"ticketCreated": True, "card": card}, card
