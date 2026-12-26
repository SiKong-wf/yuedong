"""运动与积分域工具（含粗粒度聚合快照、榜单精算、轻写与打卡确认卡）。"""

import asyncio
from datetime import datetime, timedelta
from typing import Any

from ..actions.ticket_store import create_ticket
from ..auth import UserIdentity
from ..config import settings
from ..engine.hooks import (
    check_sport_record_batch,
    count_distinct_duration_mentions,
    evaluate_sport_duration,
)
from ..gateway_client import GatewayClient, GatewayError, gateway_client
from ..rag.retriever import search_knowledge_chunks
from ..workspace.plan_store import fetch_records, read_plan, week_start_for, reconcile_plan_with_records


def _next_sign_milestone(continuous_days: int, signed_today: bool, now: datetime) -> dict[str, Any]:
    """计算当月连续签到里程碑倒计时（7天+10 / 14天+20 / 28天+40，跨月清零）。"""
    effective = continuous_days
    for target, reward in ((7, 10), (14, 20), (28, 40)):
        if effective < target:
            need = target - effective
            # 计算当月剩余天数（含今天若今天未签）
            next_month = (now.replace(day=28) + timedelta(days=4)).replace(day=1)
            month_last_day = (next_month - timedelta(days=1)).day
            remaining_signable_days = (month_last_day - now.day) + (0 if signed_today else 1)
            return {
                "nextTargetDays": target,
                "rewardPoints": reward,
                "daysNeeded": need,
                "achievableThisMonth": remaining_signable_days >= need,
            }
    return {
        "nextTargetDays": 28,
        "rewardPoints": 40,
        "daysNeeded": 0,
        "achievableThisMonth": True,
        "completedAll": True,
    }


def _extract_today_sport_points(today_data: Any) -> tuple[int, int]:
    """从 PointsTodayVO 提取当日已得运动积分与上限。"""
    if not isinstance(today_data, dict):
        return 0, 100
    for item in today_data.get("items") or []:
        if isinstance(item, dict) and item.get("type") == 1:
            net = today_data.get("sportNetPoints")
            if net is None:
                net = sum(int(i.get("points") or 0) for i in today_data["items"] if i.get("type") in (1, 4))
            return max(0, int(net)), int(item.get("maxPoints", 100))
    return 0, 100


async def get_coach_snapshot(
    identity: UserIdentity,
    days: int = 7,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """粗粒度聚合工具：一次并发拉齐我的运动、近期打卡、今日积分、签到日历、赛季排名，并与 PLAN.md 对账。"""
    client = gw or gateway_client
    token = identity.token
    days = max(1, min(int(days or 7), 90))
    now = datetime.now()
    plan = await read_plan(identity.user_id)
    start = week_start_for(plan, now)
    begin = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)

    results = await asyncio.gather(
        client.get("/api/sport/my-types", token, params={"all": "false"}),
        fetch_records(client, token, begin, now),
        client.get("/api/points/today", token),
        client.get("/api/sign-records", token),
        client.get("/api/boards/total/my-rank", token),
        return_exceptions=True,
    )

    warnings: list[str] = []

    def unpack(idx: int, label: str, default: Any) -> Any:
        val = results[idx]
        if isinstance(val, Exception):
            warnings.append(f"{label}查询失败：{val}")
            return default
        return val if val is not None else default

    my_sports = unpack(0, "我的运动", [])
    records_page = unpack(1, "运动记录", {})
    today_points = unpack(2, "今日积分", {})
    sign_info = unpack(3, "签到日历", {})
    rank_info = unpack(4, "赛季排名", {})

    records = records_page.get("list") if isinstance(records_page, dict) else []
    records = records if isinstance(records, list) else []

    signed_days = sign_info.get("signedDays") if isinstance(sign_info, dict) else []
    signed_days = [int(d) for d in (signed_days or [])]
    signed_today = now.day in signed_days
    continuous_days = int((sign_info or {}).get("continuousDays") or 0) if isinstance(sign_info, dict) else 0

    sport_pts_today, sport_daily_cap = _extract_today_sport_points(today_points)
    plan_records = records
    if start < begin or start > now:
        try:
            plan_records = (await fetch_records(client, token, start, start + timedelta(days=6)))["list"]
        except GatewayError:
            warnings.append("课表打卡进度暂不可用")
    plan_progress = reconcile_plan_with_records(plan, plan_records, now=now)

    return {
        "mySports": [
            {"id": s.get("id"), "name": s.get("name"), "icon": s.get("icon")}
            for s in (my_sports or [])
            if isinstance(s, dict)
        ],
        "recentRecords": [
            {
                "id": r.get("id"),
                "sportName": r.get("sportName"),
                "userSportId": r.get("userSportId"),
                "durationSec": r.get("duration"),
                "minutes": round(int(r.get("duration") or 0) / 60, 1),
                "submitTime": r.get("submitTime"),
            }
            for r in records[:20]
            if isinstance(r, dict)
        ],
        "todayPoints": {
            "total": int(today_points.get("totalPoints") or 0) if isinstance(today_points, dict) else 0,
            "sportPoints": sport_pts_today,
            "sportDailyCap": sport_daily_cap,
            "sportRemainingCap": max(0, sport_daily_cap - sport_pts_today),
            "items": today_points.get("items") if isinstance(today_points, dict) else [],
        },
        "sign": {
            "month": sign_info.get("month") if isinstance(sign_info, dict) else now.strftime("%Y-%m"),
            "signedToday": signed_today,
            "continuousDays": continuous_days,
            "milestone": _next_sign_milestone(continuous_days, signed_today, now),
        },
        "rank": {
            "seasonId": rank_info.get("seasonId") if isinstance(rank_info, dict) else None,
            "seasonName": rank_info.get("seasonName") if isinstance(rank_info, dict) else None,
            "myRank": rank_info.get("myRank") if isinstance(rank_info, dict) else None,
            "myPoints": rank_info.get("myPoints") if isinstance(rank_info, dict) else 0,
        },
        "planProgress": plan_progress,
        "warnings": warnings,
    }


async def get_leaderboard_gap(
    identity: UserIdentity,
    top_n: int = 10,
    target_rank: int | None = None,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """查询赛季总榜并精确计算距离目标名次（默认前 10 或上一名）的分差与所需运动分钟数。"""
    client = gw or gateway_client
    size = max(5, min(int(top_n or 10), 20))
    board = await client.get(
        "/api/boards/total",
        identity.token,
        params={"pageNo": 1, "pageSize": size},
    )
    if not isinstance(board, dict):
        return {"error": "榜单数据为空"}

    items = [item for item in (board.get("list") or []) if isinstance(item, dict)]
    my_rank = board.get("myRank")
    my_points = int(board.get("myPoints") or 0)

    # 目标名次：优先用显式指定，其次在榜内时追上一名，否则默认追第 10 名（或榜尾）
    goal_rank = int(target_rank) if target_rank else (max(1, int(my_rank) - 1) if my_rank and int(my_rank) <= size else min(10, len(items)))
    candidates = items
    if goal_rank > size:
        page = await client.get("/api/boards/total", identity.token, params={
            "pageNo": (goal_rank - 1) // size + 1, "pageSize": size, "seasonId": board.get("seasonId"),
        })
        candidates = (page or {}).get("list") or []
    target_entry = next((x for x in candidates if x.get("rank") == goal_rank), None)

    gap_info: dict[str, Any] = {}
    if target_entry is not None:
        target_pts = int(target_entry.get("points") or 0)
        diff = max(0, target_pts - my_points + 1) if (not my_rank or int(my_rank) > int(target_entry.get("rank") or 0)) else 0
        gap_info = {
            "targetRank": target_entry.get("rank"),
            "targetNickname": target_entry.get("nickname"),
            "targetPoints": target_pts,
            "pointsToSurpass": diff,
            "sportMinutesNeededWithoutSign": diff * 10,
        }

    return {
        "seasonName": board.get("seasonName"),
        "myRank": my_rank,
        "myPoints": my_points,
        "totalRankedUsers": board.get("total"),
        "topList": items,
        "gapAnalysis": gap_info,
    }


async def check_in_today(
    identity: UserIdentity,
    gw: GatewayClient | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L1 轻写：执行今日签到，返回 (工具结果, 前端轻提示 notice)。"""
    client = gw or gateway_client
    try:
        res = await client.post("/api/sign-records", identity.token)
    except GatewayError as exc:
        if "已签到" in str(exc) or exc.biz_code == 40005:
            return {"alreadySigned": True, "message": "你今天已经签到过了"}, None
        raise
    total_pts = int((res or {}).get("totalPoints") or 1) if isinstance(res, dict) else 1
    sign_days = int((res or {}).get("signDays") or 1) if isinstance(res, dict) else 1
    reward = int((res or {}).get("rewardPoints") or 0) if isinstance(res, dict) else 0
    notice = {
        "kind": "check_in",
        "text": f"已完成今日签到（+{total_pts} 分，本月已连签 {sign_days} 天"
        + (f"，含连签奖励 +{reward} 分" if reward > 0 else "")
        + "）",
    }
    return {"signed": True, "result": res}, notice


async def create_my_sport(
    identity: UserIdentity,
    name: str,
    icon: str = "🏃",
    gw: GatewayClient | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L1 轻写：新增用户自定义「我的运动」。"""
    client = gw or gateway_client
    clean_name = (name or "").strip()
    if len(clean_name) < 2 or len(clean_name) > 20:
        return {"error": "运动名称长度须在 2~20 个字之间"}, None
    clean_icon = (icon or "🏃").strip()[:16]
    new_id = await client.post(
        "/api/sport/my-types",
        identity.token,
        json_body={"name": clean_name, "icon": clean_icon},
    )
    notice = {"kind": "sport_created", "text": f"已为你新增「我的运动」：{clean_icon} {clean_name}"}
    return {"created": True, "id": new_id, "name": clean_name, "icon": clean_icon}, notice


async def propose_sport_record(
    identity: UserIdentity,
    action: str,
    *,
    items: list[dict[str, Any]] | None = None,
    record_id: int | None = None,
    record_label: str = "",
    gw: GatewayClient | None = None,
    user_message: str = "",
    turn_sport_seconds: dict[str, int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L2 敏感写：签发「提交运动打卡」或「删除运动记录」确认卡。"""
    client = gw or gateway_client
    clean_action = (action or "create").strip().lower()

    if clean_action == "delete":
        if not record_id:
            return {"error": "删除运动记录必须提供 record_id（请先调用 get_coach_snapshot 查看记录 ID）"}, None
        card = await create_ticket(
            identity.user_id,
            action_type="sport_record_delete",
            title="确认删除运动记录",
            summary=record_label or f"删除运动记录 #{record_id}",
            warning="物理删除后将同步扣回该条记录已入账的积分，并退还当日运动积分额度。",
            details=[{"label": "记录 ID", "value": str(record_id)}],
            payload={"recordId": int(record_id)},
        )
        return {"ticketCreated": True, "card": card}, card

    if not items:
        return {"error": "打卡项目 items 不能为空"}, None

    # 实时拉取我的运动与今日已用额度，用确定性代码对齐 userSportId 与精准计分
    my_sports_raw, today_raw = await asyncio.gather(
        client.get("/api/sport/my-types", identity.token, params={"all": "false"}),
        client.get("/api/points/today", identity.token),
        return_exceptions=True,
    )
    my_sports = my_sports_raw if isinstance(my_sports_raw, list) else []
    sport_pts_today, daily_cap = _extract_today_sport_points(
        today_raw if isinstance(today_raw, dict) else {}
    )

    by_name = {
        str(s.get("name") or "").strip().lower(): s
        for s in my_sports
        if isinstance(s, dict) and s.get("name")
    }

    ticket_items: list[dict[str, Any]] = []
    details: list[dict[str, str]] = []
    tips: list[str] = []
    running_pts = sport_pts_today

    for raw in items[:5]:
        if not isinstance(raw, dict):
            continue
        sport_name = str(raw.get("sport_name") or raw.get("sport") or "").strip()
        icon = str(raw.get("icon") or "🏃").strip()[:16]
        try:
            minutes = float(raw.get("minutes") or 0)
        except (TypeError, ValueError):
            return {"error": f"运动「{sport_name}」的分钟数无效"}, None

        eval_res = evaluate_sport_duration(minutes, today_sport_points=running_pts, daily_cap=daily_cap)
        if not eval_res["valid"]:
            return {"error": eval_res["error"]}, None

        if not sport_name:
            return {"error": "请指定运动名称"}, None
        matched = by_name.get(sport_name.lower())
        if matched is None:
            for k, val in by_name.items():
                if sport_name.lower() in k or k in sport_name.lower():
                    matched = val
                    break

        entry: dict[str, Any] = {
            "sportName": matched["name"] if matched else sport_name,
            "durationSec": eval_res["durationSec"],
            "minutes": eval_res["minutes"],
            "expectedPoints": eval_res["expectedPoints"],
        }
        if matched:
            entry["userSportId"] = int(matched["id"])
        else:
            if len(sport_name) < 2 or len(sport_name) > 20:
                return {"error": f"新建运动名称「{sport_name}」长度需在 2~20 字之间"}, None
            entry["createSportName"] = sport_name
            entry["createSportIcon"] = icon

        ticket_items.append(entry)
        running_pts += eval_res["expectedPoints"]
        create_hint = "（将自动新建项目）" if not matched else ""
        details.append({
            "label": f"{entry['sportName']}{create_hint}",
            "value": f"{eval_res['minutes']} 分钟（{eval_res['durationSec']} 秒）· 预计 +{eval_res['expectedPoints']} 分",
        })
        if eval_res["tip"]:
            tips.append(f"{entry['sportName']}：{eval_res['tip']}")

    # Pre-Write 确定性防拆单 / 防擅自截断硬拦截
    batch_block = check_sport_record_batch(
        ticket_items,
        user_message=user_message,
        prior_turn_seconds=turn_sport_seconds,
    )
    if batch_block is not None:
        return batch_block, None

    if turn_sport_seconds is not None:
        for item in ticket_items:
            key = str(item.get("userSportId") or str(item.get("sportName") or "").strip().lower())
            turn_sport_seconds[key] = turn_sport_seconds.get(key, 0) + int(item.get("durationSec") or 0)

    total_expected = sum(i["expectedPoints"] for i in ticket_items)
    summary_names = " + ".join(f"{i['sportName']} {i['minutes']}分钟" for i in ticket_items)
    card = await create_ticket(
        identity.user_id,
        action_type="sport_record_create",
        title="确认提交运动打卡",
        summary=f"{summary_names}（预计 +{total_expected} 分）",
        warning="；".join(tips),
        details=details,
        payload={"items": ticket_items},
    )
    result_payload: dict[str, Any] = {
        "ticketCreated": True,
        "expectedTotalPoints": total_expected,
        "tips": tips,
        "card": card,
    }
    mention_count = count_distinct_duration_mentions(user_message)
    if mention_count >= 2 and len(ticket_items) < mention_count:
        result_payload["completenessWarning"] = (
            f"检测到用户原话提及约 {mention_count} 段独立运动时长，但本次仅提议了 {len(ticket_items)} 项运动，"
            "请核对是否遗漏其他运动打卡项。"
        )
    return result_payload, card


_HEALTH_GUARD_SOURCES = frozenset({
    "training-guide.md",
    "running-training.md",
    "strength-training.md",
    "swim-cycle-rope.md",
    "flexibility-recovery.md",
    "injury-prevention.md",
    "special-groups.md",
})


async def search_knowledge(
    query: str,
    limit: int = 3,
    mode: str | None = None,
    *,
    user_id: int | None = None,
    incognito: bool = False,
) -> dict[str, Any]:
    """混合知识检索：Markdown 标题分块 → BM25 + 语义向量双路召回 → RRF 融合 → 精排（带引用来源、绝对置信度拒答与用户伤病红线联防）。"""
    effective_mode = mode or settings.rag_mode
    result = search_knowledge_chunks(
        settings.knowledge_path,
        query,
        limit=limit,
        mode=effective_mode,
        threshold=settings.rag_refuse_threshold,
        use_concepts=settings.rag_use_concepts,
    )
    if user_id is not None and not incognito and not result.get("shouldRefuse"):
        chunks = result.get("chunks") or []
        if any(isinstance(c, dict) and c.get("source") in _HEALTH_GUARD_SOURCES for c in chunks):
            from ..workspace.health_store import read_health

            health = await read_health(user_id)
            forbidden = health.all_forbidden_actions()
            if forbidden:
                result["userHealthGuard"] = {
                    "forbiddenActions": forbidden,
                    "safeAlternatives": health.all_safe_alternatives(),
                    "reminder": "回答训练或伤病建议时，必须排除上述用户 HEALTH.md 禁用动作并优先推荐安全替代项。",
                }
    return result
