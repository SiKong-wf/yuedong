"""记忆模块的 LLM 兼容层。

真正的 JSON 调用已抽到 app/llm.py，供记忆、路由与 General 共用；这里保留原有
`MemoryLLMError` / `chat_json` / `parse_json` 导入，避免 extractor/summarizer 与脚本
的 import 路径发生变化。
"""

from ..llm import LLMError as MemoryLLMError, chat_json, parse_json

__all__ = ["MemoryLLMError", "chat_json", "parse_json"]
