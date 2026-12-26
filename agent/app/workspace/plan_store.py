"""业务桥接层：coach_plan 当前周期训练课表（MySQL 8）与后端真实打卡自动对账。

严禁缓存进 Redis；每次读取实时渲染兼容旧 PLAN.md 的 Markdown 视图供上下文注入。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from ..db.engine import fmt_utc_iso, parse_utc_date, session_scope
from ..db.models import CoachPlan
from .models import PlanData, PlanItem
from .sandbox import render_frontmatter, utcnow_iso, validate_user_id

DAY_ORDER = {
    "Mon": 1, "周一": 1, "星期一": 1,
    "Tue": 2, "周二": 2, "星期二": 2,
    "Wed": 3, "周三": 3, "星期三": 3,
    "Thu": 4, "周四": 4, "星期四": 4,
    "Fri": 5, "周五": 5, "星期五": 5,
    "Sat": 6, "周六": 6, "星期六": 6,
    "Sun": 7, "周日": 7, "星期日": 7, "周天": 7,
}

DAY_LABELS = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}


def current_week_monday(now: datetime | None = None) -> str:
    dt = now or datetime.now()
    monday = dt - timedelta(days=dt.weekday())
    return monday.strftime("%Y-%m-%d")


async def fetch_records(client, token: str, begin: datetime, end: datetime) -> dict:
    """读取完整区间，课表面板、教练与开场脉搏共用相同的分页逻辑。"""
    rows = []
    page = 1
    while True:
        data = await client.get("/api/sport/records/page", token, params={
            "pageNo": page, "pageSize": 100,
            "beginTime": begin.strftime("%Y-%m-%d 00:00:00"),
            "endTime": end.strftime("%Y-%m-%d 23:59:59"),
        }) or {}
        batch = data.get("list") or []
        rows.extend(batch)
        if not batch or page >= int(data.get("pages") or 1):
            return {"list": rows}
        page += 1


def week_start_for(plan: PlanData, now: datetime) -> datetime:
    try:
        start = datetime.fromisoformat(plan.week_of) if plan.week_of else now
    except ValueError:
        start = now
    return (start - timedelta(days=start.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0, tzinfo=None)


async def fetch_plan_records(client, token: str, plan: PlanData, now: datetime) -> dict:
    start = week_start_for(plan, now)
    return await fetch_records(client, token, start, start + timedelta(days=6))


def _parse_optional_positive_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def _render_plan_markdown(plan: PlanData) -> str:
    meta: dict[str, Any] = {
        "title": plan.title,
        "week_of": plan.week_of,
        "goal": plan.goal,
        "notes": plan.notes,
        "updated_at": plan.updated_at or utcnow_iso(),
        "items": [
            {
                "day": item.day,
                "sport": item.sport,
                **({"user_sport_id": item.user_sport_id} if item.user_sport_id is not None else {}),
                "target_min": item.target_min,
                **({"note": item.note} if item.note else {}),
            }
            for item in plan.items
        ],
    }
    body_lines = [f"# {plan.title}"]
    if plan.goal:
        body_lines.append(f"周期目标：{plan.goal}")
    body_lines.append("")
    for item in plan.items:
        suffix = f"（{item.note}）" if item.note else ""
        body_lines.append(f"- {item.day}：{item.sport} {item.target_min} 分钟{suffix}")
    if plan.notes:
        body_lines.append("")
        body_lines.append(plan.notes)
    return render_frontmatter(meta, "\n".join(body_lines))


def _parse_plan_items(raw_items: Any, *, clamp_max: int | None = None) -> list[PlanItem]:
    items: list[PlanItem] = []
    for raw_item in raw_items or []:
        if not isinstance(raw_item, dict):
            continue
        sport = str(raw_item.get("sport") or "").strip()
        if not sport:
            continue
        try:
            target_min = max(1, int(raw_item.get("target_min") or raw_item.get("targetMin") or 30))
        except (TypeError, ValueError):
            target_min = 30
        if clamp_max is not None:
            target_min = min(target_min, clamp_max)
        user_sport_id = _parse_optional_positive_int(
            raw_item.get("user_sport_id") if raw_item.get("user_sport_id") is not None else raw_item.get("userSportId")
        )
        items.append(
            PlanItem(
                day=str(raw_item.get("day") or "").strip() or "灵活",
                sport=sport,
                target_min=target_min,
                note=str(raw_item.get("note") or "").strip(),
                user_sport_id=user_sport_id,
            )
        )
    return items


def _row_to_plan(row: CoachPlan | None) -> PlanData:
    if row is None:
        return PlanData()
    plan = PlanData(
        title=str(row.title or "").strip(),
        week_of=row.week_of.isoformat() if row.week_of else "",
        goal=str(row.goal or "").strip(),
        items=_parse_plan_items(row.items),
        notes=str(row.notes or ""),
        updated_at=fmt_utc_iso(row.updated_at),
    )
    plan.raw_markdown = _render_plan_markdown(plan)
    return plan


async def read_plan(user_id: int) -> PlanData:
    """直读 MySQL coach_plan 并实时渲染 Markdown 视图；无课表时返回空对象。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        row = (
            await session.execute(select(CoachPlan).where(CoachPlan.user_id == uid))
        ).scalar_one_or_none()
        return _row_to_plan(row)


async def save_plan(
    user_id: int,
    *,
    title: str,
    goal: str = "",
    items: list[dict[str, Any]] | None = None,
    notes: str = "",
    week_of: str | None = None,
) -> PlanData:
    """短事务 upsert coach_plan（UTC_TIMESTAMP(3)）。"""
    uid = validate_user_id(user_id)
    clean_items = _parse_plan_items(items, clamp_max=360)
    clean_title = (title or "我的周训练课表").strip()[:120]
    clean_week_str = (week_of or current_week_monday()).strip()
    clean_week_date = parse_utc_date(clean_week_str) or parse_utc_date(current_week_monday())
    clean_goal = (goal or "").strip()[:500]
    clean_notes = (notes or "").strip()
    items_json = [
        {
            "day": item.day,
            "sport": item.sport,
            **({"user_sport_id": item.user_sport_id} if item.user_sport_id is not None else {}),
            "target_min": item.target_min,
            **({"note": item.note} if item.note else {}),
        }
        for item in clean_items
    ]

    async with session_scope() as session:
        stmt = mysql_insert(CoachPlan).values(
            user_id=uid,
            week_of=clean_week_date,
            title=clean_title,
            goal=clean_goal,
            notes=clean_notes,
            items=items_json,
            updated_at=func.utc_timestamp(3),
        )
        stmt = stmt.on_duplicate_key_update(
            week_of=stmt.inserted.week_of,
            title=stmt.inserted.title,
            goal=stmt.inserted.goal,
            notes=stmt.inserted["notes"],
            items=stmt.inserted["items"],
            updated_at=func.utc_timestamp(3),
        )
        await session.execute(stmt)
        row = (
            await session.execute(select(CoachPlan).where(CoachPlan.user_id == uid))
        ).scalar_one()
        return _row_to_plan(row)


def _parse_submit_dt(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _sport_exact_matches(plan_sport: str, record_sport: str) -> bool:
    """严格等值匹配运动名（去首尾空白且大小写不敏感），杜绝子串包含串台。"""
    a = (plan_sport or "").strip().lower()
    b = (record_sport or "").strip().lower()
    return bool(a and b and a == b)


def reconcile_plan_with_records(
    plan: PlanData,
    records: list[dict[str, Any]],
    now: datetime | None = None,
) -> dict[str, Any]:
    """用确定性代码将本周真实运动记录与课表逐项对账（ID 优先 + 名称严格等值两轮核销）。"""
    ref_now = now or datetime.now()
    week_start = week_start_for(plan, ref_now)
    week_end = week_start + timedelta(days=7)
    today_weekday = ref_now.weekday() + 1  # 1..7
    today_label = DAY_LABELS[today_weekday]

    week_records: list[dict[str, Any]] = []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        dt = _parse_submit_dt(rec.get("submitTime") or rec.get("createTime"))
        if dt is None or not week_start <= dt < week_end:
            continue
        week_records.append(rec)

    remaining_minutes: list[dict[str, Any]] = [
        {
            "userSportId": _parse_optional_positive_int(rec.get("userSportId")),
            "sport": str(rec.get("sportName") or "").strip(),
            "minutes": round(int(rec.get("duration") or 0) / 60, 1),
            "weekday": (_parse_submit_dt(rec.get("submitTime") or rec.get("createTime")) or ref_now).weekday() + 1,
        }
        for rec in week_records
    ]

    done_per_item: list[float] = [0.0] * len(plan.items)

    # 第一轮：优先按 user_sport_id 精确核销（抗运动中途改名且绝不误抢）
    for idx, item in enumerate(plan.items):
        if item.user_sport_id is None:
            continue
        done_min = done_per_item[idx]
        for rec in remaining_minutes:
            if rec["minutes"] <= 0:
                continue
            if rec["userSportId"] == item.user_sport_id:
                take = min(rec["minutes"], max(0.0, item.target_min - done_min))
                done_min += take
                rec["minutes"] -= take
                if done_min >= item.target_min:
                    break
        done_per_item[idx] = done_min

    # 第二轮：对无 ID 的旧课表/临时项（或按 ID 未命中但存在同名新建运动的项）做严格等值名核销
    for idx, item in enumerate(plan.items):
        if item.user_sport_id is not None and done_per_item[idx] > 0:
            continue
        done_min = done_per_item[idx]
        for rec in remaining_minutes:
            if rec["minutes"] <= 0:
                continue
            if _sport_exact_matches(item.sport, rec["sport"]):
                take = min(rec["minutes"], max(0.0, item.target_min - done_min))
                done_min += take
                rec["minutes"] -= take
                if done_min >= item.target_min:
                    break
        done_per_item[idx] = done_min

    item_results: list[dict[str, Any]] = []
    total_target = 0
    total_done_capped = 0
    completed_count = 0
    today_items: list[dict[str, Any]] = []

    for idx, item in enumerate(plan.items):
        total_target += item.target_min
        done_min = done_per_item[idx]
        completed = done_min >= item.target_min * 0.9
        if completed:
            completed_count += 1
        total_done_capped += min(item.target_min, int(round(done_min)))
        day_num = DAY_ORDER.get(item.day)
        is_today = day_num == today_weekday and week_start <= ref_now < week_end
        entry = {
            "day": item.day,
            "sport": item.sport,
            "userSportId": item.user_sport_id,
            "targetMin": item.target_min,
            "doneMin": round(done_min, 1),
            "remainingMin": max(0, int(round(item.target_min - done_min))),
            "completed": completed,
            "isToday": is_today,
            "note": item.note,
        }
        item_results.append(entry)
        if is_today:
            today_items.append(entry)

    total_actual_week_min = round(
        sum(int(rec.get("duration") or 0) for rec in week_records) / 60, 1
    )
    completion_rate = round((total_done_capped / total_target) * 100) if total_target > 0 else 0

    return {
        "hasPlan": bool(plan.items),
        "title": plan.title,
        "weekOf": week_start.date().isoformat(),
        "todayLabel": today_label,
        "totalTargetMin": total_target,
        "totalActualWeekMin": total_actual_week_min,
        "completedItems": completed_count,
        "totalItems": len(plan.items),
        "completionRate": completion_rate,
        "todayItems": today_items,
        "items": item_results,
    }
