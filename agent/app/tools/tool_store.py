"""数据库驱动的工具注册表与延迟加载目录存储（MySQL 8 `coach_tool_registry`）。

设计要点：
1. 所有工具的元信息（名称、简短描述、完整参数 Schema、挂载模式、角色/无痕权限、只读标记、启停开关、排序权重）统一由
   `coach_tool_registry` 表维护；扩容新工具或修改描述/开关无需改动系统提示词 `COACH_POLICY`；
2. 进程启动时通过 `INSERT IGNORE` 幂等补齐内置工具种子（不覆盖运维在库内手工修改的启停状态或描述）；
3. 查询结果严格按 `(sort_order ASC, tool_name ASC)` 稳定排序，保证渲染出的目录文本字节级稳定，护住 DeepSeek Prefix KV Cache；
4. `get_tool_docs_for_user` 严格校验 `enabled` / `role_scope` / `allow_incognito`，绝不向无权或无痕会话泄露受限工具 Schema。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from ..db.engine import fmt_utc_iso, session_scope
from ..db.models import CoachToolRegistry

VALID_MOUNT_MODES = ("eager", "deferred")
VALID_ROLE_SCOPES = ("all", "admin")


@dataclass(frozen=True)
class ToolRegistryEntry:
    """工具注册表单行视图。"""

    tool_name: str
    category: str
    mount_mode: str
    short_desc: str
    full_schema: dict[str, Any]
    role_scope: str = "all"
    allow_incognito: bool = True
    read_only: bool = False
    enabled: bool = True
    sort_order: int = 100
    updated_at: str = ""

    def is_visible_to(self, *, is_admin: bool, incognito: bool) -> bool:
        if not self.enabled:
            return False
        if self.role_scope == "admin" and not is_admin:
            return False
        if incognito and not self.allow_incognito:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "toolName": self.tool_name,
            "category": self.category,
            "mountMode": self.mount_mode,
            "shortDesc": self.short_desc,
            "fullSchema": self.full_schema,
            "roleScope": self.role_scope,
            "allowIncognito": self.allow_incognito,
            "readOnly": self.read_only,
            "enabled": self.enabled,
            "sortOrder": self.sort_order,
            "updatedAt": self.updated_at,
        }


# 内置工具元信息表（与 registry.py 中各工具完整 schema 组合生成种子数据）
_BUILTIN_META: dict[str, dict[str, Any]] = {
    # 高频核心工具（默认 eager 常驻 tools 参数）
    "get_coach_snapshot": {
        "category": "core",
        "mount_mode": "eager",
        "short_desc": "并发拉取我的运动、近期打卡、今日积分、签到与本周课表对账进度",
        "role_scope": "all",
        "allow_incognito": False,
        "read_only": True,
        "sort_order": 10,
    },
    "get_leaderboard_gap": {
        "category": "core",
        "mount_mode": "eager",
        "short_desc": "查询赛季总榜并计算距离目标名次的分差与所需运动时长",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": True,
        "sort_order": 20,
    },
    "check_in_today": {
        "category": "core",
        "mount_mode": "eager",
        "short_desc": "执行今日每日签到并自动触发连签奖励",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": False,
        "sort_order": 30,
    },
    "create_my_sport": {
        "category": "core",
        "mount_mode": "eager",
        "short_desc": "为用户新增一个「我的运动」自定义运动项目",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": False,
        "sort_order": 40,
    },
    "propose_sport_record": {
        "category": "core",
        "mount_mode": "eager",
        "short_desc": "生成提交运动打卡或删除运动记录的 L2 确认卡",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": False,
        "sort_order": 50,
    },
    "search_knowledge": {
        "category": "core",
        "mount_mode": "eager",
        "short_desc": "检索平台积分规则、伤病防护、营养补水、选鞋等知识库",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": True,
        "sort_order": 60,
    },
    # 长期记忆与档案工具（默认 deferred 按需查说明书并执行；无痕模式禁用）
    "read_note": {
        "category": "memory",
        "mount_mode": "deferred",
        "short_desc": "按 MEMORY.md 目录中的 slug 精读某篇教练手记完整正文",
        "role_scope": "all",
        "allow_incognito": False,
        "read_only": True,
        "sort_order": 110,
    },
    "search_notes": {
        "category": "memory",
        "mount_mode": "deferred",
        "short_desc": "跨全部活跃和已淡出教练手记按关键词检索",
        "role_scope": "all",
        "allow_incognito": False,
        "read_only": True,
        "sort_order": 120,
    },
    "save_note": {
        "category": "memory",
        "mount_mode": "deferred",
        "short_desc": "记住用户的作息偏好、纠偏 feedback、目标或短期体感手记",
        "role_scope": "all",
        "allow_incognito": False,
        "read_only": False,
        "sort_order": 130,
    },
    "forget_note": {
        "category": "memory",
        "mount_mode": "deferred",
        "short_desc": "遗忘或淡出指定的长期教练手记",
        "role_scope": "all",
        "allow_incognito": False,
        "read_only": False,
        "sort_order": 140,
    },
    "update_plan": {
        "category": "memory",
        "mount_mode": "deferred",
        "short_desc": "保存或更新用户的本周训练课表 PLAN.md（含健康红线与运动名校验）",
        "role_scope": "all",
        "allow_incognito": False,
        "read_only": False,
        "sort_order": 150,
    },
    "propose_health_update": {
        "category": "memory",
        "mount_mode": "deferred",
        "short_desc": "提议新增/修改/解除身体条件、器械或伤病红线（生成确认卡）",
        "role_scope": "all",
        "allow_incognito": False,
        "read_only": False,
        "sort_order": 160,
    },
    # 商城装备导购工具（默认 deferred 按需查说明书并执行）
    "search_gear_and_deals": {
        "category": "shop",
        "mount_mode": "deferred",
        "short_desc": "搜索商城运动装备商品并关联限时秒杀价与库存",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": True,
        "sort_order": 210,
    },
    "calc_best_deal": {
        "category": "shop",
        "mount_mode": "deferred",
        "short_desc": "精确精算商品最低实付方案（对比日常价、秒杀价与优惠券）",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": True,
        "sort_order": 220,
    },
    "get_my_orders_and_coupons": {
        "category": "shop",
        "mount_mode": "deferred",
        "short_desc": "查看用户近期订单（含待支付）与当前未使用优惠券",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": True,
        "sort_order": 230,
    },
    "propose_shop_action": {
        "category": "shop",
        "mount_mode": "deferred",
        "short_desc": "生成领券、下单、秒杀、模拟支付或取消订单确认卡",
        "role_scope": "all",
        "allow_incognito": True,
        "read_only": False,
        "sort_order": 240,
    },
    # 管理员工具（默认 deferred，仅 ADMIN 可见与调用）
    "admin_audit_overview": {
        "category": "admin",
        "mount_mode": "deferred",
        "short_desc": "【管理员专属】巡检超长疑似刷分记录、低库存商品与优惠券概况",
        "role_scope": "admin",
        "allow_incognito": True,
        "read_only": True,
        "sort_order": 310,
    },
}


def build_builtin_tool_entries() -> list[ToolRegistryEntry]:
    """从 registry.py 中的完整工具定义与 _BUILTIN_META 组装内置工具种子列表。"""
    from .registry import ADMIN_TOOLS, CORE_TOOLS, MEMORY_TOOLS, SHOP_TOOLS

    all_schemas: list[dict[str, Any]] = [
        *CORE_TOOLS,
        *MEMORY_TOOLS,
        *SHOP_TOOLS,
        *ADMIN_TOOLS,
    ]
    entries: list[ToolRegistryEntry] = []
    for schema in all_schemas:
        fn = schema.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        meta = _BUILTIN_META.get(name) or {}
        short_desc = str(meta.get("short_desc") or fn.get("description") or "").strip()[:160]
        entries.append(
            ToolRegistryEntry(
                tool_name=name,
                category=str(meta.get("category") or "custom"),
                mount_mode=str(meta.get("mount_mode") or "deferred"),
                short_desc=short_desc,
                full_schema=schema,
                role_scope=str(meta.get("role_scope") or "all"),
                allow_incognito=bool(meta.get("allow_incognito", True)),
                read_only=bool(meta.get("read_only", False)),
                enabled=True,
                sort_order=int(meta.get("sort_order", 100)),
            )
        )
    entries.sort(key=lambda e: (e.sort_order, e.tool_name))
    return entries


def _row_to_entry(row: CoachToolRegistry) -> ToolRegistryEntry:
    return ToolRegistryEntry(
        tool_name=str(row.tool_name),
        category=str(row.category or "custom"),
        mount_mode=str(row.mount_mode or "deferred"),
        short_desc=str(row.short_desc or ""),
        full_schema=dict(row.full_schema) if isinstance(row.full_schema, dict) else {},
        role_scope=str(row.role_scope or "all"),
        allow_incognito=bool(row.allow_incognito),
        read_only=bool(row.read_only),
        enabled=bool(row.enabled),
        sort_order=int(row.sort_order or 100),
        updated_at=fmt_utc_iso(row.updated_at),
    )


async def sync_builtin_tools(*, overwrite: bool = False) -> int:
    """将内置工具幂等同步到 `coach_tool_registry`。

    默认 `overwrite=False`（INSERT IGNORE），不覆盖库中已有配置（如运维手动关闭 enabled 或修改描述）。
    """
    entries = build_builtin_tool_entries()
    if not entries:
        return 0

    inserted_or_updated = 0
    async with session_scope() as session:
        for entry in entries:
            stmt = mysql_insert(CoachToolRegistry).values(
                tool_name=entry.tool_name,
                category=entry.category,
                mount_mode=entry.mount_mode,
                short_desc=entry.short_desc,
                full_schema=entry.full_schema,
                role_scope=entry.role_scope,
                allow_incognito=1 if entry.allow_incognito else 0,
                read_only=1 if entry.read_only else 0,
                enabled=1 if entry.enabled else 0,
                sort_order=entry.sort_order,
                updated_at=func.utc_timestamp(3),
            )
            if overwrite:
                stmt = stmt.on_duplicate_key_update(
                    category=stmt.inserted.category,
                    mount_mode=stmt.inserted.mount_mode,
                    short_desc=stmt.inserted.short_desc,
                    full_schema=stmt.inserted.full_schema,
                    role_scope=stmt.inserted.role_scope,
                    allow_incognito=stmt.inserted.allow_incognito,
                    read_only=stmt.inserted.read_only,
                    enabled=stmt.inserted.enabled,
                    sort_order=stmt.inserted.sort_order,
                    updated_at=func.utc_timestamp(3),
                )
            else:
                stmt = stmt.prefix_with("IGNORE")
            res = await session.execute(stmt)
            inserted_or_updated += int(res.rowcount or 0)
    return inserted_or_updated


async def _ensure_seeded_if_empty() -> None:
    """当表为空时（例如新环境或测试清空全表后）自动补齐内置工具种子。"""
    async with session_scope() as session:
        first = (await session.execute(select(CoachToolRegistry.tool_name).limit(1))).scalar_one_or_none()
    if first is None:
        await sync_builtin_tools(overwrite=False)


async def list_registered_tools(
    *,
    only_enabled: bool = True,
    is_admin: bool = False,
    incognito: bool = False,
    mount_mode: str | None = None,
    apply_visibility: bool = True,
) -> list[ToolRegistryEntry]:
    """从 `coach_tool_registry` 读取工具清单，按 `(sort_order, tool_name)` 稳定排序。"""
    await _ensure_seeded_if_empty()
    async with session_scope() as session:
        stmt = select(CoachToolRegistry)
        if only_enabled:
            stmt = stmt.where(CoachToolRegistry.enabled == 1)
        if mount_mode in VALID_MOUNT_MODES:
            stmt = stmt.where(CoachToolRegistry.mount_mode == mount_mode)
        stmt = stmt.order_by(CoachToolRegistry.sort_order.asc(), CoachToolRegistry.tool_name.asc())
        rows = (await session.execute(stmt)).scalars().all()

    entries = [_row_to_entry(r) for r in rows]
    if apply_visibility:
        entries = [e for e in entries if e.is_visible_to(is_admin=is_admin, incognito=incognito)]
    return entries


async def get_tool_entry(tool_name: str) -> ToolRegistryEntry | None:
    """按工具名查询单条注册表记录。"""
    clean_name = (tool_name or "").strip()
    if not clean_name:
        return None
    await _ensure_seeded_if_empty()
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachToolRegistry).where(CoachToolRegistry.tool_name == clean_name)
            )
        ).scalar_one_or_none()
        return _row_to_entry(row) if row is not None else None


async def upsert_tool_entry(
    *,
    tool_name: str,
    short_desc: str,
    full_schema: dict[str, Any],
    category: str = "custom",
    mount_mode: str = "deferred",
    role_scope: str = "all",
    allow_incognito: bool = True,
    read_only: bool = False,
    enabled: bool = True,
    sort_order: int = 100,
) -> ToolRegistryEntry:
    """新增或更新一条工具元数据（扩容新工具或在线调整描述/挂载模式，无需改系统提示词）。"""
    clean_name = (tool_name or "").strip()
    if not clean_name or len(clean_name) > 64:
        raise ValueError("tool_name 长度须在 1~64 之间")
    clean_mode = (mount_mode or "deferred").strip().lower()
    if clean_mode not in VALID_MOUNT_MODES:
        raise ValueError(f"mount_mode 仅支持：{', '.join(VALID_MOUNT_MODES)}")
    clean_role = (role_scope or "all").strip().lower()
    if clean_role not in VALID_ROLE_SCOPES:
        raise ValueError(f"role_scope 仅支持：{', '.join(VALID_ROLE_SCOPES)}")
    if not isinstance(full_schema, dict):
        raise ValueError("full_schema 必须是 JSON 对象")

    await _ensure_seeded_if_empty()
    async with session_scope() as session:
        stmt = mysql_insert(CoachToolRegistry).values(
            tool_name=clean_name,
            category=(category or "custom").strip()[:32] or "custom",
            mount_mode=clean_mode,
            short_desc=(short_desc or "").strip()[:160],
            full_schema=dict(full_schema),
            role_scope=clean_role,
            allow_incognito=1 if allow_incognito else 0,
            read_only=1 if read_only else 0,
            enabled=1 if enabled else 0,
            sort_order=int(sort_order),
            updated_at=func.utc_timestamp(3),
        )
        stmt = stmt.on_duplicate_key_update(
            category=stmt.inserted.category,
            mount_mode=stmt.inserted.mount_mode,
            short_desc=stmt.inserted.short_desc,
            full_schema=stmt.inserted.full_schema,
            role_scope=stmt.inserted.role_scope,
            allow_incognito=stmt.inserted.allow_incognito,
            read_only=stmt.inserted.read_only,
            enabled=stmt.inserted.enabled,
            sort_order=stmt.inserted.sort_order,
            updated_at=func.utc_timestamp(3),
        )
        await session.execute(stmt)
        row = (
            await session.execute(
                select(CoachToolRegistry).where(CoachToolRegistry.tool_name == clean_name)
            )
        ).scalar_one()
        return _row_to_entry(row)


async def set_tool_enabled(tool_name: str, enabled: bool) -> ToolRegistryEntry | None:
    """热启停单个工具（无需改系统提示词或重启服务）。"""
    clean_name = (tool_name or "").strip()
    if not clean_name:
        return None
    await _ensure_seeded_if_empty()
    async with session_scope() as session:
        res = await session.execute(
            update(CoachToolRegistry)
            .where(CoachToolRegistry.tool_name == clean_name)
            .values(enabled=1 if enabled else 0, updated_at=func.utc_timestamp(3))
        )
        if int(res.rowcount or 0) == 0:
            return None
        row = (
            await session.execute(
                select(CoachToolRegistry).where(CoachToolRegistry.tool_name == clean_name)
            )
        ).scalar_one()
        return _row_to_entry(row)


def render_deferred_catalog(entries: list[ToolRegistryEntry]) -> str:
    """将数据库中的 deferred 工具清单渲染为极简目录（不含参数 schema，顺序稳定保 KV Cache）。"""
    if not entries:
        return ""
    lines: list[str] = [
        "【可扩展工具目录】以下工具未直接挂入默认工具栏；需要使用时，请先调 `get_tool_doc(names)` 查看完整参数说明书，再调 `run_tool(name, args)` 执行："
    ]
    for entry in entries:
        desc = entry.short_desc or entry.tool_name
        lines.append(f"- `{entry.tool_name}`: {desc}")
    return "\n".join(lines)


async def get_tool_docs_for_user(
    names: list[str],
    *,
    is_admin: bool,
    incognito: bool,
) -> dict[str, Any]:
    """按工具名列表从数据库查询完整参数说明书（严格执行权限、无痕与启停过滤）。"""
    clean_names: list[str] = []
    for raw in names or []:
        n = str(raw or "").strip()
        if n and n not in clean_names:
            clean_names.append(n)
    if not clean_names:
        return {"error": "请至少传入一个工具名（names 不能为空）", "docs": []}

    await _ensure_seeded_if_empty()
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachToolRegistry).where(CoachToolRegistry.tool_name.in_(clean_names))
            )
        ).scalars().all()

    by_name = {str(r.tool_name): _row_to_entry(r) for r in rows}
    docs: list[dict[str, Any]] = []
    not_found: list[str] = []
    denied: list[dict[str, str]] = []

    for name in clean_names[:10]:
        entry = by_name.get(name)
        if entry is None:
            not_found.append(name)
            continue
        if not entry.enabled:
            denied.append({"tool": name, "reason": "该工具当前已停用"})
            continue
        if entry.role_scope == "admin" and not is_admin:
            denied.append({"tool": name, "reason": "无管理员权限，无法查看该工具"})
            continue
        if incognito and not entry.allow_incognito:
            denied.append({"tool": name, "reason": "无痕模式禁止访问个人档案与记忆工具"})
            continue
        fn_block = entry.full_schema.get("function") if isinstance(entry.full_schema, dict) else {}
        docs.append({
            "name": entry.tool_name,
            "category": entry.category,
            "description": (fn_block or {}).get("description") or entry.short_desc,
            "parameters": (fn_block or {}).get("parameters") or {"type": "object", "properties": {}, "required": []},
            "usage": f"请调用 run_tool(name=\"{entry.tool_name}\", args={{...}}) 执行该工具",
        })

    out: dict[str, Any] = {"docs": docs}
    if not_found:
        out["notFound"] = not_found
    if denied:
        out["denied"] = denied
    return out
