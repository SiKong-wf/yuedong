"""悦动只读工具 MCP Server。

独立进程运行在 8091，通过 Streamable HTTP 暴露工具；
用户身份从请求头 Authorization 透传，不把 token 暴露给 LLM。

在架构中的角色：Agent 之外的一层工具边界。Agent 只能看到工具名/描述/入参 schema，
看不到 token；每个请求按 Authorization 头构造 ToolContext，由 tools.execute_tool 去
调用业务网关的只读接口。

被谁调用：由 `python -m app.mcp_server` 启动，客户端是 app/mcp_client.py。
依赖：tools（工具实现与错误包装）、rag（知识库检索）、db.engine、config.settings。
"""

import asyncio
import logging
import os

from mcp.server.mcpserver import Context, MCPServer

from .config import settings
from .db import engine
from .rag import rag_service
from .tools import ToolContext, execute_tool

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

mcp = MCPServer(
    "yuedong-tools",
    instructions="悦动运动打卡平台的只读数据工具，包括积分、排名、运动记录、规则、商品和知识库。",
)


def _token(ctx: Context) -> str:
    """从请求头取 Bearer token；本地 stdio 调试时回退到环境变量。"""
    headers = ctx.headers or {}
    authorization = headers.get("authorization") or headers.get("Authorization") or ""
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    # stdio / 本地调试场景允许从环境变量读取
    return os.getenv("YUEDONG_TOKEN", "")


async def _run(name: str, arguments: dict, ctx: Context) -> str:
    """统一入口：先确认有 token，再交给 execute_tool 执行对应工具。

    缺少 token 时返回 JSON 错误字符串而不是抛异常——错误会作为工具结果回灌给模型，
    由模型向用户解释，而不是让整个对话失败。
    """
    token = _token(ctx)
    if not token:
        return '{"error": "缺少用户登录 token，请在 Authorization: Bearer 请求头中传入"}'
    return await execute_tool(name, arguments, ToolContext(token=token))


@mcp.tool()
async def get_today_points(ctx: Context) -> str:
    """查询当前登录用户今天的积分统计，包括运动积分和签到积分。"""
    return await _run("get_today_points", {}, ctx)


@mcp.tool()
async def get_my_rank(ctx: Context, season_id: int | None = None) -> str:
    """查询当前登录用户在指定赛季或当前赛季的排名和总积分。"""
    return await _run("get_my_rank", {"season_id": season_id}, ctx)


@mcp.tool()
async def list_sport_records(ctx: Context, days: int = 7) -> str:
    """查询当前登录用户最近若干天的运动记录。days 默认 7，最大 90。"""
    return await _run("list_sport_records", {"days": days}, ctx)


@mcp.tool()
async def get_leaderboard(ctx: Context, top_n: int = 10) -> str:
    """查询当前赛季总榜前 N 名以及自己的排名。top_n 默认 10，最大 20。"""
    return await _run("get_leaderboard", {"top_n": top_n}, ctx)


@mcp.tool()
async def get_sport_rules(ctx: Context) -> str:
    """查询平台当前的运动积分规则，例如每种运动如何计分、每日上限。"""
    return await _run("get_sport_rules", {}, ctx)


@mcp.tool()
async def search_products(
        ctx: Context,
        keyword: str | None = None,
        category_id: int | None = None,
) -> str:
    """搜索运动产品，例如跑鞋、头盔、瑜伽垫。"""
    return await _run(
        "search_products",
        {"keyword": keyword, "category_id": category_id},
        ctx,
    )


@mcp.tool()
async def search_knowledge(ctx: Context, query: str, top_k: int = 4) -> str:
    """检索运动训练、积分规则和平台使用知识库，回答需要引用来源。"""
    return await _run("search_knowledge", {"query": query, "top_k": top_k}, ctx)


async def _warmup_knowledge() -> int:
    """启动时预热知识库向量，返回切块数量。"""
    try:
        return await rag_service.ingest()
    finally:
        # asyncio.run 会关闭本次 warmup 的事件循环，必须丢弃旧的 asyncpg 连接池
        await engine.dispose()


def main() -> None:
    """启动入口：先预热 RAG，再以 Streamable HTTP 方式监听 /mcp。"""
    try:
        count = asyncio.run(_warmup_knowledge())
        logger.info("RAG knowledge chunks: %s", count)
    except Exception as exc:
        # 知识库不可用时仍启动服务，只是 search_knowledge 会返回空结果
        logger.exception("RAG 初始化失败：%s", exc)
    logger.info("MCP server: http://%s:%s/mcp", settings.mcp_host, settings.mcp_port)
    mcp.run(
        transport="streamable-http",
        host=settings.mcp_host,
        port=settings.mcp_port,
        streamable_http_path="/mcp",
    )


if __name__ == "__main__":
    main()
