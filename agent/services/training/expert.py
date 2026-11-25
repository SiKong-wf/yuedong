"""Training Expert 的结构化计划生成。

只接收 Data/Safety 结果并生成计划，不承接 general 问答；Safety 否决时直接拒绝，
生成后再做一次本地禁用动作检查，不能只相信 LLM 的 respectsConstraints。
"""

import asyncio
import json
import logging
import time

from app.config import settings
from app.llm import chat_json
from app.safety_guard import as_bool, find_violation
from services.common.memory_api import memory_api

logger = logging.getLogger(__name__)

TRAINING_SYSTEM_PROMPT = """你是悦动运动平台的训练计划专家。只生成结构化训练计划，
不回答闲聊，不查询业务数据。必须遵守 safetyResult 中的 constraints 与 blockedReasons；
如果 Safety 不允许，不要生成计划。只输出 JSON：
{"plan":"按天列出的低冲击训练计划","rationale":"为什么这样安排","respectsConstraints":true,"sources":[]}"""


def _str_list(value) -> list[str]:
    """把模型返回的列表规整为去空字符串的列表。"""
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _render_memory(memories: list[dict]) -> str:
    """把用户记忆渲染成提示词段落。"""
    lines = ["用户偏好/目标："]
    for item in memories or []:
        lines.append(f"- [{item.get('type')}] {item.get('value')}")
    return "\n".join(lines)


def _render_knowledge(chunks: list[dict]) -> str:
    """把知识库片段渲染成提示词段落。"""
    return "\n".join(f"- {item.get('content')}" for item in chunks or [])


def _sources(memories: list[dict], chunks: list[dict], extra: list[str]) -> list[str]:
    """拼装记忆/知识库/模型声明的来源标识，去重保序。"""
    sources: list[str] = []
    for item in memories or []:
        if item.get("key"):
            sources.append(f"memory:{item['key']}")
    for chunk in chunks or []:
        if chunk.get("source"):
            sources.append(f"knowledge:{chunk['source']}")
    sources.extend(extra)
    return list(dict.fromkeys(sources))


async def create_plan(
        query: str,
        conversation_brief: str,
        user_id: int,
        data_result: dict | None = None,
        safety_result: dict | None = None,
) -> dict:
    """生成训练计划；Safety 否决、LLM 失败或冲突时返回空计划。"""
    started = time.perf_counter()
    safety = safety_result or {}
    # Safety 明确否决时不读记忆、不调 LLM，避免生成不该出现的计划
    if safety.get("allowed") is False:
        return {
            "plan": "",
            "rationale": "安全评估未通过，暂不生成训练计划。",
            "sources": [],
            "respectsConstraints": False,
            "usage": {},
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }

    # 记忆/知识库只是补充上下文，任一失败都降级为空，不阻断计划生成
    memory_timeout = max(1.0, settings.training_timeout / 4)
    memories_result, chunks_result = await asyncio.gather(
        memory_api.search_memories(user_id, query, top_k=5, timeout=memory_timeout),
        memory_api.search_knowledge(query, top_k=4, timeout=memory_timeout),
        return_exceptions=True,
    )
    memories = [] if isinstance(memories_result, Exception) else memories_result
    chunks = [] if isinstance(chunks_result, Exception) else chunks_result

    prompt = (
        "会话背景：\n"
        + (conversation_brief or "").strip()[:3000]
        + "\n\n"
        + _render_memory(memories)
        + "\n\n知识库片段：\n"
        + _render_knowledge(chunks)
        + "\n\n数据结果：\n"
        + json.dumps(data_result, ensure_ascii=False, default=str)
        + "\n\n安全结果：\n"
        + json.dumps(safety_result, ensure_ascii=False, default=str)
        + "\n\n用户问题：\n"
        + query
    )
    usage: dict = {}
    try:
        data = await chat_json(
            TRAINING_SYSTEM_PROMPT,
            prompt,
            max_tokens=6000,
            timeout=settings.training_timeout,
            usage_out=usage,
            json_mode=True,
        )
    except Exception:
        logger.exception("Training Expert 生成失败")
        return {
            "plan": "",
            "rationale": "训练计划生成失败，请稍后再试。",
            "sources": _sources(memories, chunks, []),
            "respectsConstraints": False,
            "usage": usage,
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }

    plan = str(data.get("plan") or "").strip()
    rationale = str(data.get("rationale") or "").strip()
    # 模型自称遵守约束不足以采信：空计划或命中禁用动作都标记为不满足约束
    respects = as_bool(data.get("respectsConstraints", True)) and bool(plan)
    if not plan:
        respects = False
    if plan and find_violation(plan, safety):
        respects = False
    return {
        "plan": plan[:3000],
        "rationale": rationale[:1500],
        "sources": _sources(memories, chunks, _str_list(data.get("sources"))),
        "respectsConstraints": respects,
        "usage": usage,
        "latencyMs": int((time.perf_counter() - started) * 1000),
    }
