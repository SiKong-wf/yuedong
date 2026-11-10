"""Data Expert 的 LLM + MCP 只读工具循环。

在架构中的角色：Coordinator 只把数据类问题交给本模块；本模块复用单 Agent 的
run_agent，但使用数据专家提示词和业务工具白名单，不生成训练计划、不写记忆。
"""

import json
import logging
import time

from app.agent import run_agent

logger = logging.getLogger(__name__)

DATA_SYSTEM_PROMPT = """你是悦动的数据查询专家。只回答用户的积分、排名、运动记录、规则和商品问题。
必须调用工具查询真实数据，不得编造；工具失败或为空时如实说明。
不要给训练计划，不做伤病判断，不输出与数据无关的长篇建议。
"""

DATA_TOOL_WHITELIST = frozenset({
    "get_today_points",
    "get_my_rank",
    "list_sport_records",
    "get_leaderboard",
    "get_sport_rules",
    "search_products",
})


def _history(conversation_brief: str) -> list[dict]:
    """把 Coordinator 传来的文本背景包装成一条 system 消息。"""
    brief = (conversation_brief or "").strip()
    return [{"role": "system", "content": f"会话背景：\n{brief}"}] if brief else []


def _tool_status(result: str) -> str:
    """工具结果里带 error 字段时标记失败，供前端/Coordinator 展示。"""
    try:
        data = json.loads(result or "{}")
    except json.JSONDecodeError:
        return "ok"
    return "error" if isinstance(data, dict) and data.get("error") else "ok"


async def query_data(
        query: str,
        conversation_brief: str,
        token: str,
) -> dict:
    """执行数据查询并返回 DataResult；任何异常都降级为 available=false。"""
    started = time.perf_counter()
    try:
        result = await run_agent(
            query,
            token,
            history=_history(conversation_brief),
            system_prompt=DATA_SYSTEM_PROMPT,
            allowed_tools=DATA_TOOL_WHITELIST,
        )
    except Exception:
        logger.exception("Data Expert 查询失败")
        return {
            "available": False,
            "summary": "暂时无法查询你的运动数据，请稍后再试。",
            "facts": [],
            "toolCalls": [],
            "usage": {},
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }

    steps = result.get("steps") or []
    tool_calls = [
        {"tool": str(step.get("tool") or ""), "status": _tool_status(step.get("result") or "")}
        for step in steps
        if isinstance(step, dict)
    ]
    answer = str(result.get("answer") or "").strip() or "暂时没有得到有效数据。"
    return {
        "available": True,
        "summary": answer,
        "facts": [],
        "toolCalls": tool_calls,
        "usage": result.get("usage") or {},
        "latencyMs": int((time.perf_counter() - started) * 1000),
    }
