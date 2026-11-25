"""通用非流式 JSON LLM 调用：记忆抽取、摘要、路由与 General Expert 共用。

在架构中的角色：把“只接受 JSON 的小模型调用”收口到一处，统一 key 校验、超时、
围栏清理和错误类型。对话主链路仍由 app.agent 的流式工具循环负责，两者互不影响。

被谁调用：app/memory/extractor.py、app/memory/summarizer.py、app/routing.py、
services/general/expert.py。
依赖：config.settings、openai SDK。
"""

import json
import re
from typing import Any

from openai import AsyncOpenAI

from .config import settings


class LLMError(RuntimeError):
    """未配置 key、调用失败或模型输出无法解析为 JSON。"""


def client(timeout: float | None = None) -> AsyncOpenAI:
    """创建非流式客户端；未配置 key 时尽早失败。"""
    if not settings.deepseek_api_key:
        raise LLMError("未配置 DEEPSEEK_API_KEY")
    return AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=timeout if timeout is not None else settings.request_timeout,
    )


async def chat_json(
        system: str,
        user: str,
        max_tokens: int = 900,
        timeout: float | None = None,
        usage_out: dict[str, Any] | None = None,
        json_mode: bool = False,
) -> dict[str, Any]:
    """发起一次 JSON 模式对话并解析结果。

    temperature=0 保证同类请求稳定；timeout 允许路由/General 使用比全局更短的预算。
    usage_out 非空时回填模型返回的 prompt/completion/total tokens，供评测与成本统计使用。
    异常：LLMError（未配置 key、网络错误、输出非 JSON）。
    """
    kwargs: dict[str, Any] = {
        "model": settings.deepseek_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    if json_mode:
        # DeepSeek JSON mode 会约束输出为合法 JSON，降低 reasoning 后截断的概率
        kwargs["response_format"] = {"type": "json_object"}
    response = await client(timeout).chat.completions.create(**kwargs)
    if usage_out is not None and response.usage is not None:
        usage_out.update(response.usage.model_dump(exclude_none=True))
    content = response.choices[0].message.content or ""
    return parse_json(content)


def parse_json(content: str) -> dict[str, Any]:
    """从模型输出里截取第一个 JSON 对象。

    兼容 ```json 围栏和前后说明文字；解析失败或顶层不是对象时抛 LLMError。
    """
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise LLMError(f"模型没有返回 JSON：{content[:200]}")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("模型返回的 JSON 不是对象")
    return data
