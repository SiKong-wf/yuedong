"""Safety Expert 的 LLM + Memory 约束评估。

只输出 allowed/risk/constraints/veto，不生成训练计划；Memory 或 LLM 失败时一律保守拒绝。
"""

import asyncio
import logging

from app.config import settings
from app.llm import chat_json
from app.safety_guard import RISK_LEVELS, as_bool, conservative_safety
from services.common.memory_api import memory_api

logger = logging.getLogger(__name__)

SAFETY_SYSTEM_PROMPT = """你是悦动运动平台的安全专家。判断用户当前问题是否存在伤病、疼痛、
禁忌或高风险动作，并给出限制。不要生成完整训练计划。
只输出 JSON：
{"allowed":true,"riskLevel":"low|medium|high|unknown","constraints":["避免跑步"],"blockedReasons":[],"safeAlternatives":["游泳"],"sources":[]}"""


def _str_list(value) -> list[str]:
    """把模型返回的列表规整为去空字符串的列表。"""
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _memory_state(memories: list[dict], chunks: list[dict]) -> tuple[list[str], list[str]]:
    """提取约束值、拼装来源标识。"""
    constraints: list[str] = []
    sources: list[str] = []
    for item in memories or []:
        value = str(item.get("value") or "").strip()
        if value and item.get("type") == "constraint":
            constraints.append(value)
        key = item.get("key")
        if key:
            sources.append(f"memory:{key}")
    for chunk in chunks or []:
        source = chunk.get("source")
        if source:
            sources.append(f"knowledge:{source}")
    # 去重但保持顺序
    return constraints, list(dict.fromkeys(sources))


def _render_context(memories: list[dict], chunks: list[dict]) -> str:
    """把记忆与知识片段渲染进提示词，并截断避免超长。"""
    lines = ["已知用户记忆："]
    for item in memories or []:
        lines.append(f"- [{item.get('type')}] {item.get('value')}")
    lines.append("知识库片段：")
    for chunk in chunks or []:
        lines.append(f"- {chunk.get('content')}")
    return "\n".join(lines)[:5000]


async def review_safety(query: str, conversation_brief: str, user_id: int) -> dict:
    """评估安全问题；Memory/LLM 异常时返回保守结果而不是抛错。"""
    # Memory 是安全评估的事实来源；给它的超时留出 LLM 预算，避免 Coordinator 先超时
    memory_timeout = max(1.0, settings.safety_timeout / 3)
    memories_result, chunks_result = await asyncio.gather(
        memory_api.search_memories(user_id, query, top_k=5, timeout=memory_timeout),
        memory_api.search_knowledge(query, top_k=4, timeout=memory_timeout),
        return_exceptions=True,
    )
    memories = [] if isinstance(memories_result, Exception) else memories_result
    chunks = [] if isinstance(chunks_result, Exception) else chunks_result
    if isinstance(memories_result, Exception) or isinstance(chunks_result, Exception):
        # 丢失长期伤病约束时不能假装评估过：宁可保守拒绝
        logger.warning(
            "Safety 记忆检索失败 memories=%s knowledge=%s",
            isinstance(memories_result, Exception),
            isinstance(chunks_result, Exception),
        )
        fallback = conservative_safety("安全评估记忆检索不可用")
        fallback["sources"] = _memory_state(memories, chunks)[1]
        return fallback
    memory_constraints, sources = _memory_state(memories, chunks)

    prompt = (
        "会话背景：\n"
        + (conversation_brief or "").strip()[:4000]
        + "\n\n"
        + _render_context(memories, chunks)
        + "\n\n用户问题：\n"
        + query
    )
    usage: dict = {}
    try:
        data = await chat_json(
            SAFETY_SYSTEM_PROMPT,
            prompt,
            max_tokens=4000,
            timeout=settings.safety_timeout,
            usage_out=usage,
            json_mode=True,
        )
        allowed = as_bool(data.get("allowed"))
        risk = str(data.get("riskLevel") or data.get("risk_level") or "unknown").lower()
        if risk not in RISK_LEVELS:
            risk = "unknown"
        constraints = _str_list(data.get("constraints"))
        for item in memory_constraints:
            if item not in constraints:
                constraints.append(item)
        llm_sources = _str_list(data.get("sources"))
        merged_sources = list(dict.fromkeys(sources + llm_sources))
        return {
            "allowed": allowed,
            "riskLevel": risk,
            "constraints": constraints,
            "blockedReasons": _str_list(data.get("blockedReasons")),
            "safeAlternatives": _str_list(data.get("safeAlternatives")),
            "sources": merged_sources,
            "usage": usage,
        }
    except Exception:
        logger.exception("Safety Expert 评估失败")
        fallback = conservative_safety()
        fallback["constraints"] = memory_constraints
        fallback["sources"] = sources
        fallback["usage"] = usage
        return fallback
