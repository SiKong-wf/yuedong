"""静态权威层：HEALTH.md 读写与待确认健康变更提案管理。

原则：
- HEALTH.md 每轮全量注入（非无痕模式），不走概率检索；
- AI 永远不能直接改 HEALTH.md，只能创建 proposal，由用户确认（或前端直接编辑）后落盘。
"""

import uuid
from typing import Any

from .models import HealthCondition, HealthProfile
from .sandbox import (
    atomic_write_json,
    atomic_write_text,
    parse_frontmatter,
    read_json,
    render_frontmatter,
    safe_join,
    user_lock,
    utcnow_iso,
)


def _health_path(user_id: int):
    return safe_join(user_id, "HEALTH.md")


def _proposals_path(user_id: int):
    return safe_join(user_id, "health_proposals.json")


def _clean_str_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    result: list[str] = []
    for item in values:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def read_health(user_id: int) -> HealthProfile:
    """读取并解析用户 HEALTH.md；不存在时返回空档案。"""
    path = _health_path(user_id)
    if not path.exists():
        return HealthProfile()
    raw = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw)

    conditions: list[HealthCondition] = []
    for item in meta.get("conditions") or []:
        if not isinstance(item, dict):
            continue
        part = str(item.get("part") or "").strip()
        desc = str(item.get("description") or "").strip()
        if not part and not desc:
            continue
        conditions.append(
            HealthCondition(
                part=part or "通用",
                description=desc,
                forbidden_actions=_clean_str_list(item.get("forbidden_actions")),
                safe_alternatives=_clean_str_list(item.get("safe_alternatives")),
                confirmed_at=str(item.get("confirmed_at") or ""),
            )
        )

    return HealthProfile(
        basic_info=str(meta.get("basic_info") or "").strip(),
        equipment=_clean_str_list(meta.get("equipment")),
        conditions=conditions,
        forbidden_actions=_clean_str_list(meta.get("forbidden_actions")),
        safe_alternatives=_clean_str_list(meta.get("safe_alternatives")),
        updated_at=str(meta.get("updated_at") or ""),
        raw_markdown=raw,
    )


def _render_health_markdown(profile: HealthProfile) -> str:
    now = utcnow_iso()
    forbidden = profile.all_forbidden_actions()
    alternatives = profile.all_safe_alternatives()
    meta: dict[str, Any] = {
        "updated_at": now,
        "basic_info": profile.basic_info,
        "equipment": profile.equipment,
        "forbidden_actions": forbidden,
        "safe_alternatives": alternatives,
        "conditions": [
            {
                "part": c.part,
                "description": c.description,
                "forbidden_actions": c.forbidden_actions,
                "safe_alternatives": c.safe_alternatives,
                "confirmed_at": c.confirmed_at or now[:10],
            }
            for c in profile.conditions
        ],
    }

    lines: list[str] = ["## 基础画像与条件"]
    lines.append(f"- 基本情况：{profile.basic_info or '未填写'}")
    lines.append(f"- 可用器械：{'、'.join(profile.equipment) if profile.equipment else '未填写'}")
    lines.append("")
    lines.append("## 伤病与运动红线（已确认）")
    if profile.conditions:
        for cond in profile.conditions:
            forb = "、".join(cond.forbidden_actions) or "无明确禁忌动作"
            alt = "、".join(cond.safe_alternatives) or "无"
            lines.append(
                f"- [{cond.part}] {cond.description}｜禁止：{forb}｜可替代：{alt}（{cond.confirmed_at or now[:10]} 确认）"
            )
    else:
        lines.append("- 暂无已确认的伤病限制")
    if forbidden:
        lines.append("")
        lines.append(f"**全局禁用动作列表**：{'、'.join(forbidden)}")
    return render_frontmatter(meta, "\n".join(lines))


async def save_health(
    user_id: int,
    *,
    basic_info: str = "",
    equipment: list[str] | None = None,
    conditions: list[dict[str, Any]] | None = None,
    forbidden_actions: list[str] | None = None,
    safe_alternatives: list[str] | None = None,
) -> HealthProfile:
    """保存用户确认后的 HEALTH.md（仅允许由用户抽屉编辑或确认卡回调触发）。"""
    async with user_lock(user_id):
        now_date = utcnow_iso()[:10]
        cond_objs: list[HealthCondition] = []
        for item in conditions or []:
            if not isinstance(item, dict):
                continue
            part = str(item.get("part") or "").strip()
            desc = str(item.get("description") or "").strip()
            if not part and not desc:
                continue
            cond_objs.append(
                HealthCondition(
                    part=part or "通用",
                    description=desc,
                    forbidden_actions=_clean_str_list(
                        item.get("forbiddenActions") or item.get("forbidden_actions")
                    ),
                    safe_alternatives=_clean_str_list(
                        item.get("safeAlternatives") or item.get("safe_alternatives")
                    ),
                    confirmed_at=str(item.get("confirmedAt") or item.get("confirmed_at") or now_date),
                )
            )
        profile = HealthProfile(
            basic_info=(basic_info or "").strip(),
            equipment=_clean_str_list(equipment or []),
            conditions=cond_objs,
            forbidden_actions=_clean_str_list(forbidden_actions or []),
            safe_alternatives=_clean_str_list(safe_alternatives or []),
            updated_at=utcnow_iso(),
        )
        content = _render_health_markdown(profile)
        atomic_write_text(_health_path(user_id), content)
        profile.raw_markdown = content
        return profile


async def apply_health_patch(user_id: int, patch: dict[str, Any]) -> HealthProfile:
    """将用户确认通过的健康变更提案合并到 HEALTH.md。"""
    current = read_health(user_id)
    kind = str(patch.get("kind") or "add").lower()
    now_date = utcnow_iso()[:10]

    basic_info = str(patch.get("basicInfo") or patch.get("basic_info") or "").strip() or current.basic_info
    equipment = list(current.equipment)
    for eq in _clean_str_list(patch.get("equipment") or []):
        if eq not in equipment:
            equipment.append(eq)

    conditions = [c.to_dict() for c in current.conditions]
    part = str(patch.get("part") or "").strip()
    desc = str(patch.get("description") or "").strip()
    forb = _clean_str_list(patch.get("forbiddenActions") or patch.get("forbidden_actions"))
    alt = _clean_str_list(patch.get("safeAlternatives") or patch.get("safe_alternatives"))

    if kind == "resolve" and part:
        conditions = [c for c in conditions if c["part"].lower() != part.lower()]
        # 同时清理顶层残留的关联禁忌词
        top_forb = [a for a in current.forbidden_actions if a not in forb]
        return await save_health(
            user_id,
            basic_info=basic_info,
            equipment=equipment,
            conditions=conditions,
            forbidden_actions=top_forb,
            safe_alternatives=current.safe_alternatives,
        )

    if part or desc:
        matched = False
        for c in conditions:
            if part and c["part"].lower() == part.lower():
                c["description"] = desc or c["description"]
                c["forbidden_actions"] = list(dict.fromkeys(c["forbidden_actions"] + forb))
                c["safe_alternatives"] = list(dict.fromkeys(c["safe_alternatives"] + alt))
                c["confirmed_at"] = now_date
                matched = True
                break
        if not matched:
            conditions.append(
                {
                    "part": part or "通用",
                    "description": desc or part,
                    "forbidden_actions": forb,
                    "safe_alternatives": alt,
                    "confirmed_at": now_date,
                }
            )

    return await save_health(
        user_id,
        basic_info=basic_info,
        equipment=equipment,
        conditions=conditions,
        forbidden_actions=list(dict.fromkeys(current.forbidden_actions + forb)),
        safe_alternatives=list(dict.fromkeys(current.safe_alternatives + alt)),
    )


def list_proposals(user_id: int, only_pending: bool = True) -> list[dict[str, Any]]:
    rows = read_json(_proposals_path(user_id), [])
    if not isinstance(rows, list):
        return []
    if only_pending:
        return [r for r in rows if isinstance(r, dict) and r.get("status") == "pending"]
    return [r for r in rows if isinstance(r, dict)]


async def add_proposal(user_id: int, payload: dict[str, Any], source: str = "background") -> dict[str, Any]:
    """后台或工具检测到健康信号时，仅写入待确认提案列表，绝不擅改 HEALTH.md。"""
    async with user_lock(user_id):
        rows = list_proposals(user_id, only_pending=False)
        proposal = {
            "id": uuid.uuid4().hex[:12],
            "status": "pending",
            "source": source,
            "payload": payload,
            "createdAt": utcnow_iso(),
        }
        rows.append(proposal)
        # 只保留最近 30 条提案记录
        atomic_write_json(_proposals_path(user_id), rows[-30:])
        return proposal


async def resolve_proposal(user_id: int, proposal_id: str, accept: bool) -> dict[str, Any] | None:
    """用户点击接受或忽略某条待确认健康提案。"""
    target_payload: dict[str, Any] | None = None
    target_row: dict[str, Any] | None = None
    async with user_lock(user_id):
        rows = list_proposals(user_id, only_pending=False)
        for row in rows:
            if row.get("id") == proposal_id and row.get("status") == "pending":
                row["status"] = "confirmed" if accept else "rejected"
                row["decidedAt"] = utcnow_iso()
                target_payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
                target_row = dict(row)
                break
        if target_row is None:
            return None
        atomic_write_json(_proposals_path(user_id), rows)

    if accept and target_payload is not None:
        await apply_health_patch(user_id, target_payload)
    return target_row
