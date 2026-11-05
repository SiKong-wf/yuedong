import json
import logging
import re
from typing import Any

from openai import AsyncOpenAI

from ..config import settings

logger = logging.getLogger(__name__)


class MemoryLLMError(RuntimeError):
    pass


def _client() -> AsyncOpenAI:
    if not settings.deepseek_api_key:
        raise MemoryLLMError("未配置 DEEPSEEK_API_KEY")
    return AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=settings.request_timeout,
    )


async def chat_json(system: str, user: str, max_tokens: int = 900) -> dict[str, Any]:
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
