from typing import Any

from ..config import settings
from .models import Message


def build_history(
        messages: list[Message],
        max_chars: int | None = None,
) -> list[dict[str, Any]]:
    """把最近消息转换成 LLM 历史，按字符预算从旧到新裁剪。"""
    budget = max_chars or settings.chat_max_context_chars
    picked = [message for message in messages if message.content]
    total = sum(len(message.content) for message in picked)

    while total > budget and len(picked) > 2:
        dropped = picked.pop(0)
        total -= len(dropped.content)

    return [
        {"role": message.role, "content": message.content}
        for message in picked
        if message.role in ("user", "assistant")
    ]
