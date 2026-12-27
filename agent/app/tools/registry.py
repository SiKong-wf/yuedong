"""工具注册表、渐进式按需挂载与角色/无痕物理裁剪。

原则（借鉴 Claude Code 8.3 与权限配置）：
1. 常规对话只挂载核心高频工具，减少每轮固定工具定义 Token 税；
2. 涉及装备/商城/券/秒杀/订单时动态挂载商城工具包；
3. 非 ADMIN 用户物理不挂载管理端工具；
4. 无痕会话物理不挂载个人记忆与档案工具。
"""

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..auth import UserIdentity
from ..gateway_client import GatewayClient, GatewayError
from ..workspace.sandbox import SandboxViolation
from .admin_tools import admin_audit_overview
from .coach_tools import (
    check_in_today,
    create_my_sport,
    get_coach_snapshot,
    get_leaderboard_gap,
    propose_sport_record,
    search_knowledge,
)
from .memory_tools import (
    tool_forget_note,
    tool_propose_health_update,
    tool_read_note,
    tool_save_note,
    tool_search_notes,
    tool_update_plan,
)
from .router import (
    RouteDecision,
    SHOP_KEYWORD_PATTERN,
    build_shop_context_hint,
    sanitize_task_state,
    should_mount_shop_tools,
)
from .shop_tools import (
    calc_best_deal,
    get_my_orders_and_coupons,
    propose_shop_action,
    search_gear_and_deals,
)

SHOP_TRIGGER_PATTERN = SHOP_KEYWORD_PATTERN


@dataclass
class ToolExecResult:
    """单次工具执行的统一返回（含观测元数据，默认值保证旧调用兼容）。"""

    output_json: str
    notice: dict[str, Any] | None = None
    action_card: dict[str, Any] | None = None
    exec_ms: int = 0
    status: str = "ok"
    result_bytes: int = 0
    rag_trace: dict[str, Any] | None = None
    hook: dict[str, Any] | None = None
    error: str | None = None


def _fn(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


CORE_TOOLS: list[dict[str, Any]] = [
    _fn(
        "get_coach_snapshot",
        "并发查询用户当前全景状态：我的运动列表、近期运动记录、今日积分与日上限剩余、当月签到日历与连签里程碑、赛季排名，以及与本周 PLAN.md 的自动对账进度。",
        {"days": {"type": "integer", "description": "查询最近几天记录，默认 7，范围 1~90"}},
    ),
    _fn(
        "get_leaderboard_gap",
        "查询赛季总榜并精确计算距离目标名次（默认前 10 或上一名）的分差与所需运动时长。",
        {
            "top_n": {"type": "integer", "description": "拉取前几名，默认 10，范围 5~20"},
            "target_rank": {"type": "integer", "description": "目标追赶的名次（可选）"},
        },
    ),
    _fn(
        "check_in_today",
        "执行今日每日签到（+1分，连签7/14/28天自动触发额外奖励）。轻量正向操作，可直接调用。",
        {},
    ),
    _fn(
        "create_my_sport",
        "为用户新增一个「我的运动」自定义项目。",
        {
            "name": {"type": "string", "description": "运动名称，2~20 字"},
            "icon": {"type": "string", "description": "Emoji 图标，如 🏃、🚴、🧘"},
        },
        required=["name"],
    ),
    _fn(
        "propose_sport_record",
        "生成「提交运动打卡」或「删除运动记录」的确认卡片（L2 敏感操作）。系统会自动换算秒数、校验 6 小时上限并提示 10 分钟计分阶梯。",
        {
            "action": {"type": "string", "enum": ["create", "delete"], "description": "create 打卡 / delete 删记录"},
            "items": {
                "type": "array",
                "description": "action=create 时必填，支持一次提议多项运动打卡",
                "items": {
                    "type": "object",
                    "properties": {
                        "sport_name": {"type": "string", "description": "运动名称"},
                        "minutes": {"type": "number", "description": "运动时长（分钟）"},
                        "icon": {"type": "string", "description": "若需新建运动时的 Emoji 图标"},
                    },
                    "required": ["sport_name", "minutes"],
                },
            },
            "record_id": {"type": "integer", "description": "action=delete 时必填的运动记录 ID"},
            "record_label": {"type": "string", "description": "删除卡片展示说明"},
        },
        required=["action"],
    ),
    _fn(
        "search_knowledge",
        "检索平台积分规则、签到说明、常见 FAQ 与科学训练基础指导。",
        {"query": {"type": "string", "description": "检索关键词"}},
        required=["query"],
    ),
]

MEMORY_TOOLS: list[dict[str, Any]] = [
    _fn(
        "read_note",
        "按目录页中的 slug 精读某篇教练手记的正文（含 Why 原因与 How to apply 适用边界）。",
        {"slug": {"type": "string", "description": "MEMORY.md 目录页方括号里的标识，如 feedback-no-morning"}},
        required=["slug"],
    ),
    _fn(
        "search_notes",
        "当 MEMORY.md 前 30 行目录里没找到相关条目时，跨全部活跃和已淡出手记按关键词检索。",
        {"query": {"type": "string", "description": "搜索词"}},
        required=["query"],
    ),
    _fn(
        "save_note",
        "记住一条跨会话有用的私人软信息（作息/喜好/风格 profile、纠偏 feedback、目标 goal、临时日程/短期体感 episode）；严禁记录积分/排名/打卡记录/订单/帮亲友问的信息，也不要把身高体重、固定可用器械或伤病红线重复记入此工具（请改调 propose_health_update）。feedback 类型必须写清 why 和 how_to_apply。",
        {
            "note_type": {"type": "string", "enum": ["profile", "feedback", "goal", "episode"]},
            "title": {"type": "string", "description": "简短标题（≤20字）"},
            "hook": {"type": "string", "description": "目录页一句话提示钩子"},
            "body": {"type": "string", "description": "详细内容"},
            "why": {"type": "string", "description": "用户原话或原因（feedback 必填）"},
            "how_to_apply": {"type": "string", "description": "下次排课/建议的明确适用边界（feedback 必填）"},
            "slug": {"type": "string", "description": "更新已有手记时传入原 slug，新建可留空"},
            "expires": {"type": "string", "description": "有效期 YYYY-MM-DD（episode/goal 可填）"},
        },
        required=["note_type", "title", "body"],
    ),
    _fn(
        "forget_note",
        "遗忘/淡出某条长期手记；唯一命中直接移入 retired/，多条相似候选会返回列表供你追问用户确认。",
        {"query_or_slug": {"type": "string", "description": "手记 slug 或自然语言描述"}},
        required=["query_or_slug"],
    ),
    _fn(
        "update_plan",
        "保存或更新用户的本周训练课表（PLAN.md）。写入前会先经健康红线 Hook 校验，再与用户「我的运动」做严格等值匹配并绑定 ID；若包含未创建运动会返回 needsUserDecision=true 暂不保存，此时严禁擅自调 create_my_sport，必须先征询用户决定。",
        {
            "title": {"type": "string", "description": "课表标题"},
            "goal": {"type": "string", "description": "本周目标"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "day": {"type": "string", "description": "周一..周日 或 灵活"},
                        "sport": {"type": "string", "description": "运动名称（优先严格使用「我的运动」已有准确名称）"},
                        "target_min": {"type": "integer", "description": "目标分钟数"},
                        "note": {"type": "string", "description": "强度或注意事项"},
                    },
                    "required": ["day", "sport", "target_min"],
                },
            },
            "notes": {"type": "string", "description": "补充训练叮嘱"},
            "allow_unmatched": {
                "type": "boolean",
                "description": "默认 false。仅当用户明确拒绝新增未创建运动、要求按临时项目直接保存课表时才传 true。",
            },
        },
        required=["title", "items"],
    ),
    _fn(
        "propose_health_update",
        "提议新增、更新或解除用户的身体条件、长期可用器械增删或伤病红线（HEALTH.md），生成确认卡由用户确认后才落盘。",
        {
            "kind": {"type": "string", "enum": ["add", "update", "resolve"]},
            "part": {"type": "string", "description": "部位，如 左膝 / 腰椎"},
            "description": {"type": "string", "description": "伤病或限制描述"},
            "forbidden_actions": {"type": "array", "items": {"type": "string"}, "description": "禁止动作列表"},
            "safe_alternatives": {"type": "array", "items": {"type": "string"}, "description": "推荐替代动作"},
            "basic_info": {"type": "string", "description": "身高体重体能等基础画像"},
            "equipment": {"type": "array", "items": {"type": "string"}, "description": "新增的长期可用器械列表"},
            "remove_equipment": {"type": "array", "items": {"type": "string"}, "description": "需从档案中移除的不再持有器械列表"},
        },
        required=["kind"],
    ),
]

SHOP_TOOLS: list[dict[str, Any]] = [
    _fn(
        "search_gear_and_deals",
        "搜索商城运动装备商品，并自动关联当前进行中的限时秒杀活动价格与库存。",
        {
            "keyword": {"type": "string", "description": "搜索关键词，如 护膝 / 跑鞋 / 哑铃"},
            "category_id": {"type": "integer", "description": "商品分类 ID（可选）"},
        },
    ),
    _fn(
        "calc_best_deal",
        "精确精算某商品的最低实付方案：自动对比日常价、秒杀价、已领优惠券与领券中心可领券。",
        {
            "product_id": {"type": "integer", "description": "商品 ID"},
            "quantity": {"type": "integer", "description": "购买数量，默认 1"},
        },
        required=["product_id"],
    ),
    _fn(
        "get_my_orders_and_coupons",
        "查看用户近期订单（含待支付订单）与当前未使用的优惠券列表。",
        {},
    ),
    _fn(
        "propose_shop_action",
        "生成商城敏感操作确认卡：领券(receive_coupon)、下单(create_order，若需先领券再用可直接传 coupon_id 一步生成下单卡)、秒杀(seckill)、模拟支付(pay_order)、取消订单(cancel_order)。",
        {
            "action": {
                "type": "string",
                "enum": ["receive_coupon", "create_order", "seckill", "pay_order", "cancel_order"],
            },
            "product_id": {"type": "integer"},
            "product_name": {"type": "string"},
            "quantity": {"type": "integer"},
            "coupon_id": {"type": "integer", "description": "领券中心券模板 ID"},
            "user_coupon_id": {"type": "integer", "description": "用户已领券 ID"},
            "seckill_id": {"type": "integer"},
            "order_id": {"type": "integer"},
            "estimated_pay_yuan": {"type": "string", "description": "预计实付金额文案，如 ¥90.00"},
        },
        required=["action"],
    ),
]

ADMIN_TOOLS: list[dict[str, Any]] = [
    _fn(
        "admin_audit_overview",
        "【管理员专属】巡检全站超长疑似刷分运动记录、低库存商品与优惠券发放核销概况。",
        {"low_stock_threshold": {"type": "integer", "description": "低库存警戒阈值，默认 10"}},
    ),
]


def route_tools(
    identity: UserIdentity,
    user_message: str,
    *,
    incognito: bool = False,
    task_state: dict[str, Any] | None = None,
    history: list[dict[str, Any]] | None = None,
    current_seq: int | None = None,
    strategy: str = "context",
) -> RouteDecision:
    """多轮上下文感知的工具路由 + 权限/无痕物理裁剪。"""
    tools = [t for t in CORE_TOOLS if not incognito or t["function"]["name"] != "get_coach_snapshot"]
    if not incognito:
        tools.extend(MEMORY_TOOLS)

    clean_task_state = sanitize_task_state(task_state)
    shop_mounted, reason, resolved = should_mount_shop_tools(
        user_message,
        task_state=clean_task_state,
        history=history,
        current_seq=current_seq,
        strategy=strategy,
    )
    if shop_mounted:
        tools.extend(SHOP_TOOLS)
    if identity.is_admin:
        tools.extend(ADMIN_TOOLS)

    context_hint = (
        build_shop_context_hint(clean_task_state, resolved, current_seq=current_seq)
        if shop_mounted
        else ""
    )
    candidates = list(clean_task_state.get("candidates") or []) if isinstance(clean_task_state, dict) else []
    return RouteDecision(
        tools=tools,
        shop_mounted=shop_mounted,
        reason=reason,
        strategy=strategy,
        resolved_candidate=resolved,
        context_hint=context_hint,
        candidates=candidates,
    )


def select_tools(
    identity: UserIdentity,
    user_message: str,
    *,
    incognito: bool = False,
    task_state: dict[str, Any] | None = None,
    history: list[dict[str, Any]] | None = None,
    current_seq: int | None = None,
    strategy: str = "context",
) -> list[dict[str, Any]]:
    """渐进式工具选择 + 权限/无痕物理裁剪（兼容旧调用签名）。"""
    return route_tools(
        identity,
        user_message,
        incognito=incognito,
        task_state=task_state,
        history=history,
        current_seq=current_seq,
        strategy=strategy,
    ).tools


async def dispatch_tool(
    name: str,
    arguments: dict[str, Any],
    identity: UserIdentity,
    *,
    incognito: bool = False,
    gw: GatewayClient | None = None,
    user_message: str = "",
    turn_sport_seconds: dict[str, int] | None = None,
    conv_id: str | None = None,
    task_id: str | None = None,
) -> ToolExecResult:
    """统一分发工具调用，把异常转换成结构化 JSON 回灌给模型。"""
    started = time.perf_counter()
    args = arguments if isinstance(arguments, dict) else {}
    notice: dict[str, Any] | None = None
    card: dict[str, Any] | None = None
    rag_trace: dict[str, Any] | None = None
    rag_latency_ms: float = 0.0

    def _elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    # 物理权限与无痕二次硬守门（防止模型幻觉调用被裁剪掉的工具）
    memory_tool_names = {"get_coach_snapshot", "read_note", "search_notes", "save_note", "forget_note", "update_plan", "propose_health_update"}
    if incognito and name in memory_tool_names:
        detail = "无痕模式禁止读写个人档案与记忆"
        return ToolExecResult(
            json.dumps({"error": detail}, ensure_ascii=False),
            exec_ms=_elapsed(),
            status="blocked",
            result_bytes=len(json.dumps({"error": detail}, ensure_ascii=False).encode("utf-8")),
            hook={"verdict": "block", "rule": "incognito_guard", "detail": detail},
            error=detail,
        )
    if name == "admin_audit_overview" and not identity.is_admin:
        detail = "无管理员权限，拒绝调用后台工具"
        payload = json.dumps({"error": detail}, ensure_ascii=False)
        return ToolExecResult(
            payload,
            exec_ms=_elapsed(),
            status="blocked",
            result_bytes=len(payload.encode("utf-8")),
            hook={"verdict": "block", "rule": "admin_guard", "detail": detail},
            error=detail,
        )

    try:
        if name == "get_coach_snapshot":
            data = await get_coach_snapshot(identity, days=int(args.get("days") or 7), gw=gw)
        elif name == "get_leaderboard_gap":
            data = await get_leaderboard_gap(
                identity,
                top_n=int(args.get("top_n") or 10),
                target_rank=args.get("target_rank"),
                gw=gw,
            )
        elif name == "check_in_today":
            data, notice = await check_in_today(identity, gw=gw)
        elif name == "create_my_sport":
            data, notice = await create_my_sport(
                identity,
                name=str(args.get("name") or ""),
                icon=str(args.get("icon") or "🏃"),
                gw=gw,
            )
        elif name == "propose_sport_record":
            data, card = await propose_sport_record(
                identity,
                action=str(args.get("action") or "create"),
                items=args.get("items"),
                record_id=args.get("record_id"),
                record_label=str(args.get("record_label") or ""),
                gw=gw,
                user_message=user_message,
                turn_sport_seconds=turn_sport_seconds,
            )
        elif name == "search_knowledge":
            _rag_start = time.perf_counter()
            data = await search_knowledge(
                str(args.get("query") or ""),
                user_id=identity.user_id,
                incognito=incognito,
            )
            rag_latency_ms = (time.perf_counter() - _rag_start) * 1000.0
            if isinstance(data, dict):
                rag_trace = {**data, "_latency_ms": round(rag_latency_ms, 2)}
        elif name == "read_note":
            data = await tool_read_note(identity, str(args.get("slug") or ""))
        elif name == "search_notes":
            data = await tool_search_notes(identity, str(args.get("query") or ""))
        elif name == "save_note":
            data, notice = await tool_save_note(
                identity,
                note_type=str(args.get("note_type") or ""),
                title=str(args.get("title") or ""),
                body=str(args.get("body") or ""),
                hook=str(args.get("hook") or ""),
                why=str(args.get("why") or ""),
                how_to_apply=str(args.get("how_to_apply") or ""),
                slug=args.get("slug"),
                expires=args.get("expires"),
            )
        elif name == "forget_note":
            data, notice = await tool_forget_note(identity, str(args.get("query_or_slug") or ""))
        elif name == "update_plan":
            data, notice = await tool_update_plan(
                identity,
                title=str(args.get("title") or ""),
                goal=str(args.get("goal") or ""),
                items=args.get("items") or [],
                notes=str(args.get("notes") or ""),
                allow_unmatched=bool(args.get("allow_unmatched", False)),
                gw=gw,
            )
        elif name == "propose_health_update":
            data, card = await tool_propose_health_update(
                identity,
                kind=str(args.get("kind") or "add"),
                part=str(args.get("part") or ""),
                description=str(args.get("description") or ""),
                forbidden_actions=args.get("forbidden_actions"),
                safe_alternatives=args.get("safe_alternatives"),
                basic_info=str(args.get("basic_info") or ""),
                equipment=args.get("equipment"),
                remove_equipment=args.get("remove_equipment"),
            )
        elif name == "search_gear_and_deals":
            data = await search_gear_and_deals(
                identity,
                keyword=args.get("keyword"),
                category_id=args.get("category_id"),
                gw=gw,
            )
        elif name == "calc_best_deal":
            data = await calc_best_deal(
                identity,
                product_id=int(args.get("product_id") or 0),
                quantity=int(args.get("quantity") or 1),
                gw=gw,
            )
        elif name == "get_my_orders_and_coupons":
            data = await get_my_orders_and_coupons(identity, gw=gw)
        elif name == "propose_shop_action":
            data, card = await propose_shop_action(
                identity,
                action=str(args.get("action") or ""),
                product_id=args.get("product_id"),
                product_name=str(args.get("product_name") or ""),
                quantity=int(args.get("quantity") or 1),
                coupon_id=args.get("coupon_id"),
                user_coupon_id=args.get("user_coupon_id"),
                seckill_id=args.get("seckill_id"),
                order_id=args.get("order_id"),
                estimated_pay_yuan=str(args.get("estimated_pay_yuan") or ""),
                gw=gw,
                conv_id=conv_id,
                task_id=task_id,
            )
        elif name == "admin_audit_overview":
            data = await admin_audit_overview(
                identity,
                low_stock_threshold=int(args.get("low_stock_threshold") or 10),
                gw=gw,
            )
        else:
            data = {"error": f"未知工具：{name}"}
    except (GatewayError, SandboxViolation, ValueError) as exc:
        data = {"error": str(exc)}
    except Exception as exc:
        data = {"error": f"工具执行异常：{exc}"}

    status = "ok"
    hook: dict[str, Any] | None = None
    error: str | None = None
    if isinstance(data, dict):
        if data.get("blocked") is True:
            status = "blocked"
            rule = data.get("rule") or (
                "check_plan_against_health"
                if name == "update_plan"
                else ("validate_note_content" if name == "save_note" else "check_sport_record_batch")
            )
            detail = str(data.get("detail") or data.get("reason") or data.get("error") or "")[:240]
            hook = {"verdict": "block", "rule": rule, "detail": detail}
            error = detail
        elif isinstance(data.get("error"), str) and len(data) <= 2:
            status = "error"
            error = str(data["error"])[:240]

    output_json = json.dumps(data, ensure_ascii=False, default=str)[:6000]
    return ToolExecResult(
        output_json=output_json,
        notice=notice,
        action_card=card,
        exec_ms=_elapsed(),
        status=status,
        result_bytes=len(output_json.encode("utf-8")),
        rag_trace=rag_trace,
        hook=hook,
        error=error,
    )
