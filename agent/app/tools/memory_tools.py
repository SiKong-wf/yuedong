"""文件级长期记忆与课表工具（带确定性 Hook 拦截与真实引用遥测）。"""

from typing import Any

from ..actions.ticket_store import create_ticket
from ..auth import UserIdentity
from ..engine.hooks import check_plan_against_health, validate_note_content
from ..workspace.health_store import read_health
from ..workspace.memory_store import forget_by_query, read_note, save_note, search_notes
from ..workspace.plan_store import save_plan


async def tool_read_note(identity: UserIdentity, slug: str) -> dict[str, Any]:
    """L0 读：按 slug 精读手记正文，同时记录真实引用遥测（used_count + 1）。"""
    entry = await read_note(identity.user_id, slug, track_usage=True)
    if entry is None:
        return {"found": False, "error": f"未找到标识为 {slug} 的手记"}
    return {"found": True, "note": entry.to_dict()}


def tool_search_notes(identity: UserIdentity, query: str) -> dict[str, Any]:
    """L0 读：跨活跃与已淡出手记按关键词检索。"""
    results = search_notes(identity.user_id, query, include_retired=True, limit=8)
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
        return {"saved": False, "blocked": True, "error": err}, None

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
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L1 轻写（含 Pre-Write 安全自愈 Hook）：写入 PLAN.md 前强制扫描 HEALTH.md 禁用动作。"""
    health = read_health(identity.user_id)
    violation = check_plan_against_health(items or [], notes, health)
    if violation is not None:
        # 不写盘！把结构化违规报告退回给模型，驱动模型当轮自动替换动作并重调 update_plan
        return violation, None

    plan = await save_plan(
        identity.user_id,
        title=title,
        goal=goal,
        items=items or [],
        notes=notes,
    )
    notice = {
        "kind": "plan_updated",
        "text": f"已更新本周课表：{plan.title}（共 {len(plan.items)} 项）",
    }
    return {"saved": True, "plan": plan.to_dict()}, notice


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
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L2 敏感写：AI 绝不能直接修改 HEALTH.md，只能签发健康变更确认卡由用户确认。"""
    clean_kind = (kind or "add").strip().lower()
    if clean_kind not in ("add", "update", "resolve"):
        clean_kind = "add"

    title_map = {
        "add": "确认新增健康/伤病红线",
        "update": "确认更新健康档案",
        "resolve": "确认解除伤病限制",
    }
    warning = (
        "解除伤病限制后，教练将不再自动拦截对应禁用动作，请务必确认身体已完全恢复。"
        if clean_kind == "resolve"
        else "确认后将写入你的健康档案（HEALTH.md），后续排课将严格遵守这些限制。"
    )

    details: list[dict[str, str]] = []
    if basic_info:
        details.append({"label": "基础画像", "value": basic_info})
    if equipment:
        details.append({"label": "可用器械", "value": "、".join(equipment)})
    if part:
        details.append({"label": "身体部位", "value": part})
    if description:
        details.append({"label": "情况描述", "value": description})
    if forbidden_actions:
        details.append({"label": "禁止动作", "value": "、".join(forbidden_actions)})
    if safe_alternatives:
        details.append({"label": "推荐替代", "value": "、".join(safe_alternatives)})

    summary = f"{part}：{description}" if part and description else (description or basic_info or "更新个人健康档案")
    card = await create_ticket(
        identity.user_id,
        action_type="health_update",
        title=title_map[clean_kind],
        summary=summary,
        warning=warning,
        details=details,
        payload={
            "kind": clean_kind,
            "part": part,
            "description": description,
            "forbiddenActions": forbidden_actions or [],
            "safeAlternatives": safe_alternatives or [],
            "basicInfo": basic_info,
            "equipment": equipment or [],
        },
    )
    return {"ticketCreated": True, "card": card}, card
