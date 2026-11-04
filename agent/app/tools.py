import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from .config import settings
from .rag import rag_service


class ToolError(RuntimeError):
    pass


@dataclass
class ToolContext:
    token: str


async def _get(path: str, token: str, params: dict[str, Any] | None = None) -> Any:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(
        base_url=settings.gateway_base_url,
        timeout=settings.request_timeout,
    ) as client:
        response = await client.get(path, params=params, headers=headers)
    if response.status_code >= 400:
        raise ToolError(f"悦动接口 HTTP {response.status_code}: {response.text[:300]}")
    body = response.json()
    if body.get("code") != 200:
        raise ToolError(body.get("msg") or "悦动接口返回失败")
    return body.get("data")


async def get_today_points(ctx: ToolContext) -> Any:
    return await _get("/api/points/today", ctx.token)


async def get_my_rank(ctx: ToolContext, season_id: int | None = None) -> Any:
    params = {"seasonId": season_id} if season_id else None
    return await _get("/api/boards/total/my-rank", ctx.token, params)


async def list_sport_records(ctx: ToolContext, days: int = 7) -> Any:
    days = max(1, min(days, 90))
    begin = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
    return await _get(
        "/api/sport/records/page",
        ctx.token,
        {"pageNo": 1, "pageSize": 30, "beginTime": begin},
    )


async def get_leaderboard(ctx: ToolContext, top_n: int = 10) -> Any:
    top_n = max(1, min(top_n, 20))
    return await _get("/api/boards/total", ctx.token, {"pageNo": 1, "pageSize": top_n})


async def get_sport_rules(ctx: ToolContext) -> Any:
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
    params: dict[str, Any] = {"pageNo": 1, "pageSize": 10}
    if keyword:
        params["keyword"] = keyword
    if category_id:
        params["categoryId"] = category_id
    return await _get("/api/products/page", ctx.token, params)


async def search_knowledge(ctx: ToolContext, query: str, top_k: int = 4) -> Any:
    return rag_service.search(query, top_k=top_k)


async def execute_tool(name: str, arguments: dict[str, Any], ctx: ToolContext) -> str:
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


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_today_points",
            "description": "查询当前登录用户今天的积分统计，包括运动积分和签到积分。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_rank",
            "description": "查询当前登录用户在指定赛季或当前赛季的排名和总积分。",
            "parameters": {
                "type": "object",
                "properties": {
                    "season_id": {"type": "integer", "description": "赛季 id，不传则查当前赛季"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_sport_records",
            "description": "查询当前登录用户最近若干天的运动记录。",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "查询最近多少天，默认 7，最大 90",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_leaderboard",
            "description": "查询当前赛季总榜前 N 名以及自己的排名，用于判断与榜首的差距。",
            "parameters": {
                "type": "object",
                "properties": {
                    "top_n": {"type": "integer", "description": "返回前多少名，默认 10，最大 20"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sport_rules",
            "description": "查询平台当前的运动积分规则，例如每种运动如何计分、每日上限。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_products",
            "description": "搜索运动产品，例如跑鞋、头盔、瑜伽垫。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "商品关键词"},
                    "category_id": {"type": "integer", "description": "商品分类 id"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "检索运动训练、积分规则和平台使用知识库，回答需要引用来源。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索问题"},
                    "top_k": {"type": "integer", "description": "返回条数，默认 4"},
                },
                "required": ["query"],
            },
        },
    },
]
