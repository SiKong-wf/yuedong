"""通用 JSON LLM 工具测试：只测解析与兼容导入，不发真实网络请求。"""

import pytest

from app import llm
from app.memory import llm as memory_llm


def test_parse_json_accepts_fenced_content():
    data = llm.parse_json('```json\n{"route": "data"}\n```')
    assert data == {"route": "data"}


def test_parse_json_accepts_text_around_object():
    data = llm.parse_json('结果如下：{"answer": "你好"} 谢谢')
    assert data == {"answer": "你好"}


def test_parse_json_rejects_non_object():
    with pytest.raises(llm.LLMError):
        llm.parse_json("[1, 2, 3]")


def test_memory_llm_keeps_compatible_imports():
    """记忆模块继续暴露旧名字，避免 extractor/summarizer 的导入路径变化。"""
    assert memory_llm.MemoryLLMError is llm.LLMError
    assert memory_llm.chat_json is llm.chat_json
    assert memory_llm.parse_json is llm.parse_json
