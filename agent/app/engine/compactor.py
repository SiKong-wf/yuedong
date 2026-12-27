"""会话内滚动上下文压缩器（/compact 手动触发 + 超预算自动触发）。

设计目的：
- 替代每轮 pop(0) 滑动丢弃，避免每轮改写历史前缀导致 DeepSeek Prefix KV Cache 失效；
- 保留最近 keep_recent 条原文，将更早消息合并折叠为结构化摘要并前推 compactUntilSeq；
- 严格遵守会话隔离：无痕模式不落盘压缩摘要，普通模式压缩严格过滤 incognito=0 防止混入历史无痕内容。
"""

from __future__ import annotations

import logging
from typing import Any

from ..config import settings
from ..workspace.conv_store import get_conversation, list_messages, update_compaction

logger = logging.getLogger(__name__)

COMPACT_SYSTEM = """你是悦动 AI 运动教练的会话上下文压缩员。
请将较早的对话记录与已有摘要合并成一份精炼的结构化摘要（不超过 900 字），供后续多轮对话衔接。
必须保留：
1. 用户的核心运动目标、当前约束与偏好；
2. 已经确认或讨论过的课表、商品候选（含商品名称/ID）与关键数字；
3. 尚未完成或待确认的事项。
严禁编造对话中未出现的数据（积分、排名、订单号、伤病等），直接输出简洁要点文本，不要加多余寒暄。"""

AUTO_COMPACT_RATIO = 0.85
AUTO_COMPACT_MIN_MESSAGES = 10


async def should_auto_compact(user_id: int, conv: dict[str, Any]) -> bool:
    """判断当前会话未折叠历史是否已逼近上下文预算，需要执行一次批量压缩。"""
    conv_id = str(conv.get("id") or "")
    if not conv_id or bool(conv.get("incognito")):
        return False
    after_seq = int(conv.get("compactUntilSeq") or 0)
    msgs = await list_messages(
        user_id,
        conv_id,
        after_seq=after_seq,
        limit=120,
        oldest_first=True,
        exclude_private=True,
        include_extra=False,
    )
    if len(msgs) < AUTO_COMPACT_MIN_MESSAGES:
        return False
    total_chars = sum(len(str(m.get("content") or "")) for m in msgs)
    threshold = int(settings.chat_max_context_chars * AUTO_COMPACT_RATIO)
    return total_chars >= max(2000, threshold)


def _extractive_fallback_summary(prev_summary: str, to_fold: list[dict[str, Any]]) -> str:
    """无外部 LLM 可用时的确定性抽取兜底摘要（保证离线测试与弱网环境可用）。"""
    lines: list[str] = []
    if prev_summary.strip():
        lines.append(prev_summary.strip()[:500])
    for m in to_fold[-8:]:
        role = "用户" if m.get("role") == "user" else "教练"
        text = " ".join(str(m.get("content") or "").split())
        if text:
            lines.append(f"- {role}：{text[:120]}")
    return "\n".join(lines).strip()[:1600]


async def compact_conversation(
    user_id: int,
    conv_id: str,
    *,
    llm_client: Any | None = None,
    keep_recent: int = 6,
) -> dict[str, Any]:
    """将某会话中较早的未折叠消息压缩进 compactSummary，并前推 compactUntilSeq。"""
    conv = await get_conversation(user_id, conv_id)
    if conv is None:
        raise KeyError("会话不存在")

    prev_summary = str(conv.get("compactSummary") or "").strip()
    prev_until = int(conv.get("compactUntilSeq") or 0)
    if bool(conv.get("incognito")):
        return {
            "compacted": False,
            "reason": "无痕模式不支持落盘上下文压缩摘要，关闭无痕后可对普通对话执行压缩",
            "foldedCount": 0,
            "keptCount": 0,
            "compactUntilSeq": prev_until,
            "summary": "",
        }
    msgs = await list_messages(
        user_id,
        conv_id,
        after_seq=prev_until,
        limit=200,
        oldest_first=True,
        exclude_private=True,
        include_extra=False,
    )
    kept = max(0, int(keep_recent))
    if len(msgs) <= kept:
        return {
            "compacted": False,
            "reason": f"当前未折叠消息仅 {len(msgs)} 条，暂无需压缩",
            "foldedCount": 0,
            "keptCount": len(msgs),
            "compactUntilSeq": prev_until,
            "summary": prev_summary,
        }

    to_fold = msgs[:-kept] if kept > 0 else msgs
    until_seq = int(to_fold[-1].get("seq") or prev_until)

    transcript_lines: list[str] = []
    total_len = 0
    for m in to_fold:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(m.get("content") or "").strip()
        if not content:
            continue
        line = f"[{m.get('seq')}][{role}] {content[:600]}"
        if total_len + len(line) > 10000:
            break
        transcript_lines.append(line)
        total_len += len(line)

    user_prompt_parts: list[str] = []
    if prev_summary:
        user_prompt_parts.append(f"已有较早压缩摘要：\n{prev_summary}")
    user_prompt_parts.append("本次待折叠的新增对话：\n" + "\n".join(transcript_lines))
    user_prompt = "\n\n".join(user_prompt_parts)

    summary = ""
    client = llm_client
    if client is None and settings.deepseek_api_key:
        from .orchestrator import _default_llm_client

        try:
            client = _default_llm_client()
        except Exception:  # noqa: BLE001
            client = None

    if client is not None and transcript_lines:
        try:
            resp = await client.chat.completions.create(
                model=settings.deepseek_model,
                messages=[
                    {"role": "system", "content": COMPACT_SYSTEM},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                max_tokens=800,
                stream=False,
            )
            choices = getattr(resp, "choices", None) or []
            if choices and getattr(choices[0], "message", None):
                summary = str(getattr(choices[0].message, "content", "") or "").strip()
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM 上下文压缩失败，回退确定性摘要：%s", exc)

    if not summary:
        summary = _extractive_fallback_summary(prev_summary, to_fold)

    await update_compaction(user_id, conv_id, summary, until_seq)
    return {
        "compacted": True,
        "foldedCount": len(to_fold),
        "keptCount": len(msgs) - len(to_fold),
        "compactUntilSeq": until_seq,
        "summary": summary,
    }
