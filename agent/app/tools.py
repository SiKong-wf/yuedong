"""只读业务工具实现：以用户 token 调用悦动网关接口，并检索本地知识库。

在架构中的角色：MCP Server 背后的实际执行层。这里只做只读查询，不做任何写操作；
所有请求都带调用者 token，从而把数据权限限制在网关侧校验过的用户范围内。
知识库检索不再直连数据库，改为经 Memory Service 的内部接口代理，数据库只由
Memory Service 独占访问。

被谁调用：app/mcp_server.py 的 _run（每个 MCP 工具对应一个函数）。
依赖：config.settings.gateway_base_url、config.settings.memory_service_url、
services.common.http.ServiceClient、httpx。
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from services.common.http import ServiceClient
from .config import settings

# 知识库检索统一走 Memory Service 内部接口，模块级单例只保存 base_url 与超时
memory_client = ServiceClient(settings.memory_service_url)


class ToolError(RuntimeError):
    """工具执行失败（网关非 200、业务码失败、未知工具名等）。"""


@dataclass
class ToolContext:
    """单次工具调用的上下文，目前只承载用户 token。"""

    token: str


async def _get(path: str, token: str, params: dict[str, Any] | None = None) -> Any:
    """GET 网关接口并解包统一响应体。

    网关约定外层为 {code, msg, data}：HTTP >= 400 或 code != 200 都视为失败并抛
    ToolError，成功时只返回 data 部分。
    """
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(
        base_url=settings.gateway_base_url,
        timeout=settings.request_timeout,
    ) as client:
        response = await client.get(path, params=params, headers=headers)
    if response.status_code >= 400:
        # 截断响应体，避免把整页 HTML 错误塞进模型上下文
        raise ToolError(f"悦动接口 HTTP {response.status_code}: {response.text[:300]}")
    body = response.json()
    if body.get("code") != 200:
        raise ToolError(body.get("msg") or "悦动接口返回失败")
    return body.get("data")


async def get_today_points(ctx: ToolContext) -> Any:
    """今日积分统计。"""
    return await _get("/api/points/today", ctx.token)


async def get_my_rank(ctx: ToolContext, season_id: int | None = None) -> Any:
    """我的赛季排名；不传 season_id 时由后端取当前赛季。"""
    params = {"seasonId": season_id} if season_id else None
    return await _get("/api/boards/total/my-rank", ctx.token, params)


async def list_sport_records(ctx: ToolContext, days: int = 7) -> Any:
    """最近 days 天的运动记录，最多返回一页 30 条；days 夹在 1~90。"""
    days = max(1, min(days, 90))
    begin = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
    return await _get(
        "/api/sport/records/page",
        ctx.token,
        {"pageNo": 1, "pageSize": 30, "beginTime": begin},
    )


async def get_leaderboard(ctx: ToolContext, top_n: int = 10) -> Any:
    """总榜前 top_n 名，top_n 夹在 1~20 以控制上下文体积。"""
    top_n = max(1, min(top_n, 20))
    return await _get("/api/boards/total", ctx.token, {"pageNo": 1, "pageSize": top_n})


async def get_sport_rules(ctx: ToolContext) -> Any:
    """运动积分规则；额外把 sportType 翻译成中文名方便模型直接引用。"""
    rules = await _get("/api/sport/rules", ctx.token)
    types = await _get("/api/sport/types", ctx.token)
    type_names = {item.get("id"): item.get("name") for item in (types or [])}
    for rule in rules or []:
        rule["sportTypeName"] = type_names.get(rule.get("sportType"))
    return rules


async def search_products(
        ctx: ToolContext,
        keyword: str | None = None,
        category_id: int | None = None,
) -> Any:
    """商品搜索，固定取第一页 10 条。"""
    params: dict[str, Any] = {"pageNo": 1, "pageSize": 10}
    if keyword:
        params["keyword"] = keyword
    if category_id:
        params["categoryId"] = category_id
    return await _get("/api/products/page", ctx.token, params)


async def search_knowledge(ctx: ToolContext, query: str, top_k: int = 4) -> Any:
    """知识库语义检索：代理到 Memory Service，返回 {chunks: [...]}。

    MCP 进程不再持有数据库连接与向量化模型；非 2xx 由 raise_for_status 抛异常，
    最终由 execute_tool 包装成 {"error": ...} 回灌给模型。
    """
    response = await memory_client.request(
        "POST",
        "/internal/knowledge/search",
        json={"query": query, "topK": top_k},
    )
    response.raise_for_status()
    return response.json()


async def execute_tool(name: str, arguments: dict[str, Any], ctx: ToolContext) -> str:
    """按工具名分发执行，返回 JSON 字符串。

    任何异常都包装成 {"error": ...} 返回而不是抛出，让模型能读到失败原因；结果截断到
    5000 字符，防止大列表挤占上下文预算。
    """
    try:
        if name == "get_today_points":
            data = await get_today_points(ctx)
        elif name == "get_my_rank":
            data = await get_my_rank(ctx, arguments.get("season_id"))
        elif name == "list_sport_records":
            data = await list_sport_records(ctx, int(arguments.get("days", 7)))
        elif name == "get_leaderboard":
            data = await get_leaderboard(ctx, int(arguments.get("top_n", 10)))
        elif name == "get_sport_rules":
            data = await get_sport_rules(ctx)
        elif name == "search_products":
            data = await search_products(
                ctx,
                arguments.get("keyword"),
                arguments.get("category_id"),
            )
        elif name == "search_knowledge":
            data = await search_knowledge(
                ctx,
                arguments["query"],
                int(arguments.get("top_k", 4)),
            )
        else:
            raise ToolError(f"未知工具：{name}")
        return json.dumps(data, ensure_ascii=False, default=str)[:5000]
    except Exception as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
