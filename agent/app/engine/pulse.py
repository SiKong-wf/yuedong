"""零 Token 开场脉搏（GET /agent/pulse）。

不调用大模型，纯 Python 并发拉取用户实时状态 + 本地 PLAN.md / HEALTH.md，
在 <100ms 内动态生成千人千面的顶部状态条与一键快捷胶囊。
"""

import asyncio
from datetime import datetime, timedelta
from typing import Any

from ..actions.ticket_store import list_pending_tickets
from ..auth import UserIdentity
from ..db.redis_client import get_pulse_cache, set_pulse_cache
from ..gateway_client import GatewayClient, gateway_client
from ..tools.coach_tools import _extract_today_sport_points, _next_sign_milestone
from ..workspace.health_store import list_proposals, read_health
from ..workspace.plan_store import fetch_plan_records, read_plan, reconcile_plan_with_records


def _parse_dt(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


async def build_coach_pulse(
    identity: UserIdentity,
    gw: GatewayClient | None = None,
    now: datetime | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """构建零 Token 动态欢迎页数据：状态摘要 + 智能胶囊 + 待处理提案/确认卡数。

    Redis `yuedong:coach:pulse:{uid}` 仅做 3 秒 TTL 防连点缓存；传 `force=True`（?force=1）绕过读并刷新缓存；
    Redis 异常时 Fail-Open 直接实时计算。
    """
    if not force:
        cached = await get_pulse_cache(identity.user_id)
        if cached is not None:
            return cached

    client = gw or gateway_client
    ref_now = now or datetime.now()
    plan = await read_plan(identity.user_id)

    results = await asyncio.gather(
        client.get("/api/points/today", identity.token),
        client.get("/api/sign-records", identity.token),
        fetch_plan_records(client, identity.token, plan, ref_now),
        client.get("/api/orders/page", identity.token, params={"pageNo": 1, "pageSize": 5, "status": 0}),
        client.get("/api/boards/total/my-rank", identity.token),
        client.get("/api/user/me", identity.token),
        return_exceptions=True,
    )

    today_pts = results[0] if isinstance(results[0], dict) else {}
    sign_info = results[1] if isinstance(results[1], dict) else {}
    rec_page = results[2] if isinstance(results[2], dict) else {}
    unpaid_page = results[3] if isinstance(results[3], dict) else {}
    rank_info = results[4] if isinstance(results[4], dict) else {}
    me_info = results[5] if isinstance(results[5], dict) else {}

    sport_pts, daily_cap = _extract_today_sport_points(today_pts)
    signed_days = [int(d) for d in (sign_info.get("signedDays") or [])]
    signed_today = ref_now.day in signed_days
    continuous = int(sign_info.get("continuousDays") or 0)
    milestone = _next_sign_milestone(continuous, signed_today, ref_now)

    records = rec_page.get("list") if isinstance(rec_page.get("list"), list) else []
    plan_progress = reconcile_plan_with_records(plan, records, now=ref_now)
    health, pending_proposals, pending_tickets = await asyncio.gather(
        read_health(identity.user_id),
        list_proposals(identity.user_id, only_pending=True),
        list_pending_tickets(identity.user_id),
    )
    unpaid_orders = unpaid_page.get("list") if isinstance(unpaid_page.get("list"), list) else []

    capsules: list[dict[str, str]] = []

    # 1. 签到提醒胶囊（临近连签大奖优先）
    if not signed_today:
        days_left = milestone.get("daysNeeded", 0)
        reward = milestone.get("rewardPoints", 10)
        if days_left == 1:
            capsules.append({
                "tag": "🔥 连签冲刺",
                "label": f"今天签到直接领 +{reward} 分连签大奖！",
                "prompt": "帮我完成今天的签到，并看看我的积分和排名",
            })
        elif days_left == 2:
            capsules.append({
                "tag": "🔥 每日签到",
                "label": f"今天还没签（明天满 {milestone['nextTargetDays']} 天领 +{reward} 分）",
                "prompt": "帮我完成今日签到",
            })
        else:
            capsules.append({
                "tag": "✅ 每日签到",
                "label": f"今日尚未签到（本月已连签 {continuous} 天）",
                "prompt": "帮我完成今日签到",
            })

    # 2. 今日课表待办胶囊
    today_todos = [i for i in plan_progress["todayItems"] if not i["completed"]]
    if today_todos:
        first = today_todos[0]
        capsules.append({
            "tag": "🏃 今日课表",
            "label": f"今日计划：{first['sport']} {first['targetMin']} 分钟（已完成，一键打卡）",
            "prompt": f"我刚完成了今天的课表：{first['sport']} {first['targetMin']} 分钟，帮我打卡并复盘一下本周进度",
        })
        capsules.append({
            "tag": "😮‍💨 状态微调",
            "label": f"今天太累，帮我调整「{first['sport']}」课表",
            "prompt": f"今天状态有点累，帮我微调一下今天的 {first['sport']} 计划",
        })
    elif not plan_progress["hasPlan"]:
        capsules.append({
            "tag": "📅 定制课表",
            "label": "还没有本周训练课表，帮我定制一份",
            "prompt": "结合我的运动记录和条件，帮我制定一份本周训练课表并保存",
        })
    else:
        capsules.append({
            "tag": "📊 本周复盘",
            "label": f"本周课表进度 {plan_progress['completionRate']}%，查看冲榜建议",
            "prompt": "帮我复盘一下本周课表完成度，顺便算算我想冲进赛季前十还要怎么练",
        })

    # 3. 待支付订单即将超时关闭提醒
    for order in unpaid_orders[:1]:
        if not isinstance(order, dict):
            continue
        created = _parse_dt(order.get("createTime"))
        if created:
            left_min = 30 - int((ref_now - created).total_seconds() // 60)
            if 0 < left_min <= 30:
                capsules.append({
                    "tag": "⏰ 待付订单",
                    "label": f"订单 {order.get('orderNo')} 约 {left_min} 分钟后自动关闭",
                    "prompt": f"查看我的待支付订单 {order.get('orderNo')}，帮我决定支付还是取消",
                })

    # 4. 补足默认高价值示例胶囊
    if len(capsules) < 4:
        capsules.append({
            "tag": "🛍️ 装备导购",
            "label": "结合我的运动习惯，看看商城什么装备+优惠券最划算",
            "prompt": "结合我的运动记录和健康条件，看看商城里有什么值得买的装备，顺便帮我算下秒杀和最划算的优惠券",
        })

    if identity.is_admin:
        capsules.append({
            "tag": "🛡️ 运营巡检",
            "label": "排查疑似超长刷分记录与低库存商品",
            "prompt": "帮我巡检一下近期是否有疑似超长刷分记录，顺便看看低库存商品和优惠券发放情况",
        })

    display_name = str(me_info.get("nickname") or "").strip() or identity.username or "运动伙伴"

    payload = {
        "greeting": f"你好，{display_name}",
        "todaySportPoints": sport_pts,
        "dailyCap": daily_cap,
        "signedToday": signed_today,
        "continuousSignDays": continuous,
        "myRank": rank_info.get("myRank"),
        "mySeasonPoints": rank_info.get("myPoints") or 0,
        "seasonName": rank_info.get("seasonName") or "",
        "hasHealthProfile": bool(health.conditions or health.basic_info or health.equipment),
        "planProgress": plan_progress,
        "pendingHealthProposals": len(pending_proposals),
        "pendingTickets": len(pending_tickets),
        "capsules": capsules[:5],
    }
    await set_pulse_cache(identity.user_id, payload)
    return payload
