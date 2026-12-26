"""静态权威层：coach_health 与 coach_health_proposal（MySQL 8 短事务持久化）。

原则：
- 严禁缓存进 Redis，每轮非无痕对话直读 MySQL 并渲染 `<user_workspace_data>` HEALTH.md 视图；
- AI 永远不能直接改 coach_health，只能写入 coach_health_proposal，由用户确认（或前端抽屉编辑）后原子落库；
- 全部读写 WHERE 必带 user_id = :auth_uid 防水平越权，时间统一使用 UTC_TIMESTAMP(3)。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.engine import fmt_utc_iso, session_scope
from ..db.models import CoachHealth, CoachHealthProposal, CoachUserMeta
from .models import HealthCondition, HealthProfile
from .sandbox import render_frontmatter, utcnow_iso, validate_user_id


async def _lock_user_row(session: AsyncSession, uid: int) -> None:
    """借用 coach_user_meta 主键行加记录锁串行化同用户写，彻底避免空表/缺失行间隙锁死锁。"""
    await session.execute(
        mysql_insert(CoachUserMeta)
        .values(
            user_id=uid,
            notes_revision=0,
            latest_session_summaries=[],
            updated_at=func.utc_timestamp(3),
        )
        .prefix_with("IGNORE")
    )
    await session.execute(
        select(CoachUserMeta.user_id)
        .where(CoachUserMeta.user_id == uid)
        .with_for_update()
    )


def _clean_str_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    result: list[str] = []
    for item in values:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def _parse_conditions(raw_conditions: Any, default_date: str = "") -> list[HealthCondition]:
    conditions: list[HealthCondition] = []
    for item in raw_conditions or []:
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
                forbidden_actions=_clean_str_list(
                    item.get("forbidden_actions") if item.get("forbidden_actions") is not None else item.get("forbiddenActions")
                ),
                safe_alternatives=_clean_str_list(
                    item.get("safe_alternatives") if item.get("safe_alternatives") is not None else item.get("safeAlternatives")
                ),
                confirmed_at=str(
                    item.get("confirmed_at") or item.get("confirmedAt") or default_date
                ),
            )
        )
    return conditions


def _render_health_markdown(profile: HealthProfile, *, now_iso: str | None = None) -> str:
    stamp = now_iso or profile.updated_at or utcnow_iso()
    forbidden = profile.all_forbidden_actions()
    alternatives = profile.all_safe_alternatives()
    meta: dict[str, Any] = {
        "updated_at": stamp,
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
                "confirmed_at": c.confirmed_at or stamp[:10],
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
                f"- [{cond.part}] {cond.description}｜禁止：{forb}｜可替代：{alt}（{cond.confirmed_at or stamp[:10]} 确认）"
            )
    else:
        lines.append("- 暂无已确认的伤病限制")
    if forbidden:
        lines.append("")
        lines.append(f"**全局禁用动作列表**：{'、'.join(forbidden)}")
    return render_frontmatter(meta, "\n".join(lines))


def _row_to_profile(row: CoachHealth | None) -> HealthProfile:
    if row is None:
        return HealthProfile()
    updated_iso = fmt_utc_iso(row.updated_at)
    profile = HealthProfile(
        basic_info=str(row.basic_info or "").strip(),
        equipment=_clean_str_list(row.equipment),
        conditions=_parse_conditions(row.conditions),
        forbidden_actions=_clean_str_list(row.forbidden_actions),
        safe_alternatives=_clean_str_list(row.safe_alternatives),
        updated_at=updated_iso,
    )
    profile.raw_markdown = _render_health_markdown(profile, now_iso=updated_iso)
    return profile


async def read_health(user_id: int) -> HealthProfile:
    """直读 MySQL coach_health 并实时渲染 Markdown 视图；不存在时返回空档案。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        row = (
            await session.execute(select(CoachHealth).where(CoachHealth.user_id == uid))
        ).scalar_one_or_none()
        return _row_to_profile(row)


async def _upsert_health_in_session(
    session: AsyncSession,
    uid: int,
    *,
    basic_info: str = "",
    equipment: list[str] | None = None,
    conditions: list[dict[str, Any]] | None = None,
    forbidden_actions: list[str] | None = None,
    safe_alternatives: list[str] | None = None,
) -> HealthProfile:
    now_date = utcnow_iso()[:10]
    cond_objs = _parse_conditions(conditions, default_date=now_date)
    clean_basic = (basic_info or "").strip()[:500]
    clean_eq = _clean_str_list(equipment or [])
    clean_forb = _clean_str_list(forbidden_actions or [])
    clean_alt = _clean_str_list(safe_alternatives or [])
    cond_dicts = [
        {
            "part": c.part,
            "description": c.description,
            "forbidden_actions": c.forbidden_actions,
            "safe_alternatives": c.safe_alternatives,
            "confirmed_at": c.confirmed_at or now_date,
        }
        for c in cond_objs
    ]

    stmt = mysql_insert(CoachHealth).values(
        user_id=uid,
        basic_info=clean_basic,
        equipment=clean_eq,
        conditions=cond_dicts,
        forbidden_actions=clean_forb,
        safe_alternatives=clean_alt,
        updated_at=func.utc_timestamp(3),
    )
    stmt = stmt.on_duplicate_key_update(
        basic_info=stmt.inserted.basic_info,
        equipment=stmt.inserted.equipment,
        conditions=stmt.inserted.conditions,
        forbidden_actions=stmt.inserted.forbidden_actions,
        safe_alternatives=stmt.inserted.safe_alternatives,
        updated_at=func.utc_timestamp(3),
    )
    await session.execute(stmt)
    row = (
        await session.execute(select(CoachHealth).where(CoachHealth.user_id == uid))
    ).scalar_one()
    return _row_to_profile(row)


async def save_health(
    user_id: int,
    *,
    basic_info: str = "",
    equipment: list[str] | None = None,
    conditions: list[dict[str, Any]] | None = None,
    forbidden_actions: list[str] | None = None,
    safe_alternatives: list[str] | None = None,
) -> HealthProfile:
    """保存用户确认后的健康档案（仅允许由用户抽屉编辑或确认卡回调触发）。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        return await _upsert_health_in_session(
            session,
            uid,
            basic_info=basic_info,
            equipment=equipment,
            conditions=conditions,
            forbidden_actions=forbidden_actions,
            safe_alternatives=safe_alternatives,
        )


async def _apply_health_patch_in_session(
    session: AsyncSession,
    uid: int,
    patch: dict[str, Any],
) -> HealthProfile:
    await _lock_user_row(session, uid)
    row = (
        await session.execute(select(CoachHealth).where(CoachHealth.user_id == uid))
    ).scalar_one_or_none()
    current = _row_to_profile(row)

    kind = str(patch.get("kind") or "add").lower()
    now_date = utcnow_iso()[:10]

    basic_info = str(patch.get("basicInfo") or patch.get("basic_info") or "").strip() or current.basic_info
    remove_set = {
        item.lower()
        for item in _clean_str_list(patch.get("removeEquipment") or patch.get("remove_equipment") or [])
    }
    equipment = [eq for eq in current.equipment if eq.lower() not in remove_set]
    existing_eq_lower = {eq.lower() for eq in equipment}
    for eq in _clean_str_list(patch.get("equipment") or []):
        if eq.lower() not in existing_eq_lower:
            equipment.append(eq)
            existing_eq_lower.add(eq.lower())

    conditions = [c.to_dict() for c in current.conditions]
    part = str(patch.get("part") or "").strip()
    desc = str(patch.get("description") or "").strip()
    forb = _clean_str_list(patch.get("forbiddenActions") or patch.get("forbidden_actions"))
    alt = _clean_str_list(patch.get("safeAlternatives") or patch.get("safe_alternatives"))

    if kind == "resolve" and part:
        conditions = [c for c in conditions if c["part"].lower() != part.lower()]
        top_forb = [a for a in current.forbidden_actions if a not in forb]
        return await _upsert_health_in_session(
            session,
            uid,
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

    return await _upsert_health_in_session(
        session,
        uid,
        basic_info=basic_info,
        equipment=equipment,
        conditions=conditions,
        forbidden_actions=list(dict.fromkeys(current.forbidden_actions + forb)),
        safe_alternatives=list(dict.fromkeys(current.safe_alternatives + alt)),
    )


async def apply_health_patch(user_id: int, patch: dict[str, Any]) -> HealthProfile:
    """将用户确认通过的健康变更提案合并到 coach_health（行锁保护，防并发丢更新）。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        return await _apply_health_patch_in_session(session, uid, patch)


def _proposal_to_dict(row: CoachHealthProposal) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "status": row.status,
        "source": row.source,
        "payload": dict(row.payload) if isinstance(row.payload, dict) else {},
        "createdAt": fmt_utc_iso(row.created_at),
        "updatedAt": fmt_utc_iso(row.updated_at),
        "mergeCount": int(row.merge_count or 1),
    }
    if row.status in ("confirmed", "rejected"):
        out["decidedAt"] = fmt_utc_iso(row.updated_at)
    return out


async def list_proposals(user_id: int, only_pending: bool = True) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        stmt = select(CoachHealthProposal).where(CoachHealthProposal.user_id == uid)
        if only_pending:
            stmt = stmt.where(CoachHealthProposal.status == "pending")
        stmt = stmt.order_by(CoachHealthProposal.updated_at.asc(), CoachHealthProposal.id.asc())
        rows = (await session.execute(stmt)).scalars().all()
        return [_proposal_to_dict(r) for r in rows]


def _merge_unique_ci(existing: list[str], incoming: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in existing + incoming:
        clean = str(item or "").strip()
        if clean and clean.lower() not in seen:
            merged.append(clean)
            seen.add(clean.lower())
    return merged


def _merge_proposal_payload(old_payload: dict[str, Any], new_payload: dict[str, Any]) -> dict[str, Any]:
    merged = dict(old_payload)
    old_desc = str(old_payload.get("description") or "").strip()
    new_desc = str(new_payload.get("description") or "").strip()
    if new_desc:
        if not old_desc or old_desc.lower() in new_desc.lower():
            merged["description"] = new_desc
        elif new_desc.lower() not in old_desc.lower():
            merged["description"] = f"{old_desc}；{new_desc}"[:300]

    for snake, camel in (
        ("forbidden_actions", "forbiddenActions"),
        ("safe_alternatives", "safeAlternatives"),
    ):
        old_vals = _clean_str_list(old_payload.get(snake) or old_payload.get(camel))
        new_vals = _clean_str_list(new_payload.get(snake) or new_payload.get(camel))
        if old_vals or new_vals:
            merged[snake] = _merge_unique_ci(old_vals, new_vals)
            merged.pop(camel, None)

    new_basic = str(new_payload.get("basic_info") or new_payload.get("basicInfo") or "").strip()
    if new_basic:
        merged["basic_info"] = new_basic
        merged.pop("basicInfo", None)

    old_add_eq = _clean_str_list(old_payload.get("equipment"))
    new_add_eq = _clean_str_list(new_payload.get("equipment"))
    old_rem_eq = _clean_str_list(old_payload.get("remove_equipment") or old_payload.get("removeEquipment"))
    new_rem_eq = _clean_str_list(new_payload.get("remove_equipment") or new_payload.get("removeEquipment"))

    new_add_lower = {x.lower() for x in new_add_eq}
    new_rem_lower = {x.lower() for x in new_rem_eq}
    combined_add = [x for x in _merge_unique_ci(old_add_eq, new_add_eq) if x.lower() not in new_rem_lower]
    combined_rem = [x for x in _merge_unique_ci(old_rem_eq, new_rem_eq) if x.lower() not in new_add_lower]
    if combined_add or "equipment" in old_payload or "equipment" in new_payload:
        merged["equipment"] = combined_add
    if (
        combined_rem
        or "remove_equipment" in old_payload
        or "remove_equipment" in new_payload
        or "removeEquipment" in old_payload
        or "removeEquipment" in new_payload
    ):
        merged["remove_equipment"] = combined_rem
        merged.pop("removeEquipment", None)
    return merged


def _is_same_pending_proposal(old_payload: dict[str, Any], new_payload: dict[str, Any]) -> bool:
    old_kind = str(old_payload.get("kind") or "add").strip().lower()
    new_kind = str(new_payload.get("kind") or "add").strip().lower()
    if (old_kind == "resolve") != (new_kind == "resolve"):
        return False

    old_part = str(old_payload.get("part") or "").strip().lower()
    new_part = str(new_payload.get("part") or "").strip().lower()
    if old_part or new_part:
        return bool(old_part) and old_part == new_part

    old_desc = str(old_payload.get("description") or "").strip().lower()
    new_desc = str(new_payload.get("description") or "").strip().lower()
    if not old_desc and not new_desc:
        return True
    return bool(old_desc) and old_desc == new_desc


async def add_proposal(user_id: int, payload: dict[str, Any], source: str = "background") -> dict[str, Any]:
    """后台或工具检测到健康信号时，仅写入待确认提案（同部位/同条件行锁合并去重），绝不擅改 coach_health。"""
    uid = validate_user_id(user_id)
    clean_source = str(source or "background")[:128]
    clean_part = str(payload.get("part") or "").strip()[:64]
    clean_kind = str(payload.get("kind") or "add").strip().lower()[:16] or "add"

    async with session_scope() as session:
        await _lock_user_row(session, uid)
        pending_rows = (
            await session.execute(
                select(CoachHealthProposal)
                .where(
                    CoachHealthProposal.user_id == uid,
                    CoachHealthProposal.status == "pending",
                )
                .order_by(CoachHealthProposal.updated_at.desc(), CoachHealthProposal.id.desc())
            )
        ).scalars().all()

        for row in pending_rows:
            old_payload = row.payload if isinstance(row.payload, dict) else {}
            if _is_same_pending_proposal(old_payload, payload):
                row.payload = _merge_proposal_payload(old_payload, payload)
                row.source = clean_source
                if clean_part:
                    row.part = clean_part
                row.kind = clean_kind
                row.merge_count = int(row.merge_count or 1) + 1
                row.updated_at = func.utc_timestamp(3)
                await session.flush()
                await session.refresh(row)
                return _proposal_to_dict(row)

        prop_id = uuid.uuid4().hex[:12]
        await session.execute(
            mysql_insert(CoachHealthProposal).values(
                id=prop_id,
                user_id=uid,
                part=clean_part,
                kind=clean_kind,
                status="pending",
                merge_count=1,
                source=clean_source,
                payload=dict(payload),
                created_at=func.utc_timestamp(3),
                updated_at=func.utc_timestamp(3),
            )
        )
        created = (
            await session.execute(
                select(CoachHealthProposal).where(
                    CoachHealthProposal.id == prop_id,
                    CoachHealthProposal.user_id == uid,
                )
            )
        ).scalar_one()
        return _proposal_to_dict(created)


async def resolve_proposal(user_id: int, proposal_id: str, accept: bool) -> dict[str, Any] | None:
    """用户点击接受或忽略某条待确认健康提案（单短事务原子更新提案与 coach_health）。"""
    uid = validate_user_id(user_id)
    pid = str(proposal_id or "").strip()
    if not pid:
        return None

    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachHealthProposal)
                .where(
                    CoachHealthProposal.id == pid,
                    CoachHealthProposal.user_id == uid,
                    CoachHealthProposal.status == "pending",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            return None

        row.status = "confirmed" if accept else "rejected"
        row.updated_at = func.utc_timestamp(3)
        payload = dict(row.payload) if isinstance(row.payload, dict) else {}
        if accept:
            await _apply_health_patch_in_session(session, uid, payload)
        await session.flush()
        await session.refresh(row)
        return _proposal_to_dict(row)
