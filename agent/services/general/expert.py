"""General Expert 的通用问答实现。

只依赖 LLM 与 Coordinator 传入的背景，不调用 MCP 业务工具、不生成正式训练计划；
发现需要业务数据或安全评估时通过 needsData/needsSafety 交给 Coordinator 补调。
"""

import json
import logging
import time

from app.config import settings
from app.llm import chat_json

logger = logging.getLogger(__name__)

GENERAL_SYSTEM_PROMPT = """你是悦动运动平台的通用健身助手。
回答寒暄、一般健身知识、平台使用说明和兜底问题；不要编造用户积分、排名、记录或商品数据。
如果必须查询业务数据才能回答，返回 needsData=true；如果问题涉及伤病、疼痛、禁忌或高风险动作，
返回 needsSafety=true，并只给保守建议。不要生成正式训练计划。
只输出 JSON：
{"answer":"不超过300字的回答","sources":[],"needsData":false,"needsSafety":false}"""


def _prompt(
        query: str,
        conversation_brief: str,
        data_result: dict | None,
        safety_result: dict | None,
) -> str:
    """拼接通用问答的用户消息，保证补调结果只作为背景出现。"""
    return (
        "会话背景：\n"
        + (conversation_brief or "").strip()[:4000]
        + "\n\n数据结果：\n"
        + json.dumps(data_result, ensure_ascii=False, default=str)
        + "\n\n安全结果：\n"
        + json.dumps(safety_result, ensure_ascii=False, default=str)
        + "\n\n用户问题：\n"
        + query
    )


async def answer_question(
        query: str,
        conversation_brief: str,
        data_result: dict | None = None,
        safety_result: dict | None = None,
) -> dict:
    """返回 GeneralResult；LLM 不可用时给通用兜底话术而不是抛错。"""
    started = time.perf_counter()
    usage: dict = {}
    try:
        data = await chat_json(
            GENERAL_SYSTEM_PROMPT,
            _prompt(query, conversation_brief, data_result, safety_result),
            max_tokens=4000,
            timeout=settings.general_timeout,
            usage_out=usage,
            json_mode=True,
        )
        answer = str(data.get("answer") or "").strip()
        if not answer:
            raise ValueError("General Expert 没有返回 answer")
        sources = data.get("sources")
        return {
            "available": True,
            "answer": answer[:1000],
            "sources": [str(item) for item in sources] if isinstance(sources, list) else [],
            "needsData": bool(data.get("needsData")),
            "needsSafety": bool(data.get("needsSafety")),
            "usage": usage,
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }
    except Exception:
        logger.exception("General Expert 回答失败")
        return {
            "available": False,
            "answer": "我暂时无法回答这个问题，请稍后再试。",
            "sources": [],
            "needsData": False,
            "needsSafety": False,
            "usage": usage,
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }
