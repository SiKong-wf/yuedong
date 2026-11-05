"""记忆类 LLM 调用封装：非流式、temperature=0、只接受 JSON 输出。

在架构中的角色：后台任务专用的“小模型调用层”，与对话主链路（agent.stream_agent）
分开，互不影响超时与重试策略。

被谁调用：memory/extractor.py（记忆抽取）、memory/summarizer.py（会话摘要）。
依赖：config.settings、openai SDK。
"""

import json
import logging
import re
from typing import Any

from openai import AsyncOpenAI

from ..config import settings

logger = logging.getLogger(__name__)


class MemoryLLMError(RuntimeError):
    """未配置 key 或模型输出无法解析为 JSON。"""


def _client() -> AsyncOpenAI:
    """创建非流式客户端；未配置 key 时尽早失败。"""
    if not settings.deepseek_api_key:
        raise MemoryLLMError("未配置 DEEPSEEK_API_KEY")
    return AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=settings.request_timeout,
    )


async def chat_json(system: str, user: str, max_tokens: int = 900) -> dict[str, Any]:
    """发起一次 JSON 模式对话并解析结果。

    temperature=0 保证同类对话的抽取/摘要结果稳定；异常：MemoryLLMError。
    """
    response = await _client().chat.completions.create(
        model=settings.deepseek_model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0,
        max_tokens=max_tokens,
    )
    content = response.choices[0].message.content or ""
    return parse_json(content)


def parse_json(content: str) -> dict[str, Any]:
    """从模型输出里截取第一个 JSON 对象。

    兼容 ```json 围栏和前后说明文字；解析失败或顶层不是对象时抛 MemoryLLMError。
    """
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise MemoryLLMError(f"模型没有返回 JSON：{content[:200]}")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise MemoryLLMError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise MemoryLLMError("模型返回的 JSON 不是对象")
    return data
