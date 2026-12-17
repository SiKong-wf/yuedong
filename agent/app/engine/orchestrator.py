"""端到端真流式 AI 教练编排器（Token-by-Token SSE + 工具循环 + 原子落盘）。

事件协议：
- start:       开始流式生成，返回 conversation_id / title / incognito / model
- delta:       回答文本实时增量
- tool:        正在调用某个工具
- notice:      L1 轻写即时回执（签到成功、记住手记、更新课表等）
- action_card: L2 敏感操作确认卡（打卡、删记录、领券下单、修改 HEALTH.md）
- done:        结束，返回完整 answer / steps / notices / action_cards / usage
- error:       异常
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI

from ..auth import UserIdentity
from ..config import settings
from ..gateway_client import GatewayClient
from ..tools.registry import dispatch_tool, route_tools
from ..tools.router import update_task_state_from_turn
from ..workspace.conv_store import (
    append_message,
    create_conversation,
    get_conversation,
    list_messages,
    update_task_state,
)
from ..workspace.sandbox import ConversationBusyError, conversation_generation_guard
from .context_builder import build_messages

logger = logging.getLogger(__name__)


class CoachError(RuntimeError):
    """可预期的引擎配置或模型错误。"""


def _default_llm_client() -> AsyncOpenAI:
    if not settings.deepseek_api_key:
        raise CoachError("未配置 DEEPSEEK_API_KEY，请在 agent/.env 中填写")
    return AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=settings.request_timeout,
    )


async def stream_coach_chat(
    identity: UserIdentity,
    message: str,
    *,
    conversation_id: str | None = None,
    incognito: bool = False,
    client_message_id: str | None = None,
    llm_client: Any | None = None,
    gw: GatewayClient | None = None,
    routing_strategy: str = "context",
) -> AsyncIterator[dict[str, Any]]:
    """执行一次完整的真流式对话生命周期。"""
    user_id = identity.user_id

    if conversation_id:
        conv = get_conversation(user_id, conversation_id)
        if conv is None:
            raise KeyError("会话不存在")
    else:
        conv = await create_conversation(
            user_id,
            title=" ".join(message.strip().split())[:28] or "新对话",
            incognito=incognito,
        )

    conv_id = str(conv["id"])
    is_incognito = bool(conv.get("incognito"))
    # 本轮端到端计时：从落盘用户提问开始，到回答落盘为止，供前端展示「已完成 5m47s」
    started_at = time.perf_counter()

    def elapsed_ms() -> int:
        return int((time.perf_counter() - started_at) * 1000)

    async with conversation_generation_guard(user_id, conv_id):
        user_msg = await append_message(
            user_id,
            conv_id,
            role="user",
            content=message.strip(),
            client_message_id=client_message_id,
        )
        # 刷新标题等元数据
        conv = get_conversation(user_id, conv_id) or conv

        yield {
            "event": "start",
            "data": {
                "model": settings.deepseek_model,
                "conversation_id": conv_id,
                "title": conv.get("title"),
                "incognito": is_incognito,
                "user_message_id": user_msg["id"],
            },
        }

        recent_history = list_messages(
            user_id,
            conv_id,
            after_seq=max(int(conv.get("compactUntilSeq") or 0), int(conv.get("modeStartSeq") or 0)),
            limit=8,
        )
        route_decision = route_tools(
            identity,
            message.strip(),
            incognito=is_incognito,
            task_state=conv.get("taskState"),
            history=recent_history,
            current_seq=int(user_msg.get("seq") or 0),
            strategy=routing_strategy,
        )
        tools = route_decision.tools
        messages = build_messages(
            user_id,
            conv,
            message.strip(),
            extra_tail_hint=route_decision.context_hint,
        )
        client = llm_client or _default_llm_client()

        steps: list[dict[str, Any]] = []
        notices: list[dict[str, Any]] = []
        action_cards: list[dict[str, Any]] = []
        turn_sport_seconds: dict[str, int] = {}
        usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        accumulated_text: list[str] = []
        first_token_ms: int | None = None
        saved_assistant = False

        try:
            for step_idx in range(max(1, settings.agent_max_steps)):
                stream = await client.chat.completions.create(
                    model=settings.deepseek_model,
                    messages=messages,
                    tools=tools,
                    tool_choice="auto",
                    temperature=0.25,
                    stream=True,
                    stream_options={"include_usage": True},
                )

                turn_content: list[str] = []
                tool_calls: dict[int, dict[str, Any]] = {}

                async for chunk in stream:
                    usage_obj = getattr(chunk, "usage", None)
                    if usage_obj is not None:
                        for key in usage_total:
                            val = getattr(usage_obj, key, None)
                            if isinstance(val, int):
                                usage_total[key] += val
                    if not getattr(chunk, "choices", None):
                        continue
                    delta = chunk.choices[0].delta
                    if getattr(delta, "content", None):
                        if first_token_ms is None:
                            first_token_ms = elapsed_ms()
                        turn_content.append(delta.content)
                        accumulated_text.append(delta.content)
                        yield {"event": "delta", "data": {"content": delta.content}}

                    for call in getattr(delta, "tool_calls", None) or []:
                        slot = tool_calls.setdefault(
                            call.index,
                            {"id": "", "name": "", "arguments": ""},
                        )
                        if call.id:
                            slot["id"] = call.id
                        if call.function:
                            if call.function.name:
                                slot["name"] = call.function.name
                            if call.function.arguments:
                                slot["arguments"] += call.function.arguments

                if not tool_calls:
                    answer = "".join(accumulated_text).strip() or "暂时没有得到有效回答。"
                    assistant_msg = await append_message(
                        user_id,
                        conv_id,
                        role="assistant",
                        content=answer,
                        status="completed",
                        steps=steps,
                        notices=notices,
                        action_cards=action_cards,
                        elapsed_ms=elapsed_ms(),
                        usage=usage_total,
                    )
                    saved_assistant = True
                    next_task_state = update_task_state_from_turn(
                        conv.get("taskState"),
                        user_message=message.strip(),
                        steps=steps,
                        current_seq=int(assistant_msg.get("seq") or 0),
                        resolved_candidate=route_decision.resolved_candidate,
                    )
                    await update_task_state(user_id, conv_id, next_task_state)
                    yield {
                        "event": "done",
                        "data": {
                            "answer": answer,
                            "steps": steps,
                            "notices": notices,
                            "action_cards": action_cards,
                            "usage": usage_total,
                            "conversation_id": conv_id,
                            "user_message_id": user_msg["id"],
                            "assistant_message_id": assistant_msg["id"],
                            "elapsed_ms": assistant_msg.get("elapsedMs"),
                            "ttft_ms": first_token_ms,
                            "route_reason": route_decision.reason,
                            "tools_count": len(tools),
                            "shop_mounted": route_decision.shop_mounted,
                        },
                    }
                    return

                ordered = [tool_calls[i] for i in sorted(tool_calls)]
                for idx, call in enumerate(ordered):
                    if not call["id"]:
                        call["id"] = f"call_{step_idx}_{idx}"

                messages.append({
                    "role": "assistant",
                    "content": "".join(turn_content),
                    "tool_calls": [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {
                                "name": call["name"],
                                "arguments": call["arguments"] or "{}",
                            },
                        }
                        for call in ordered
                    ],
                })

                # 同一轮多个工具并发/依次执行并实时推事件
                for call in ordered:
                    tool_name = call["name"]
                    try:
                        parsed_args = json.loads(call["arguments"] or "{}")
                    except ValueError:
                        parsed_args = {}

                    yield {"event": "tool", "data": {"tool": tool_name, "arguments": parsed_args}}
                    exec_res = await dispatch_tool(
                        tool_name,
                        parsed_args,
                        identity,
                        incognito=is_incognito,
                        gw=gw,
                        user_message=message.strip(),
                        turn_sport_seconds=turn_sport_seconds,
                    )
                    steps.append({
                        "tool": tool_name,
                        "arguments": parsed_args,
                        "result": exec_res.output_json[:1200],
                    })
                    if exec_res.notice:
                        notices.append(exec_res.notice)
                        yield {"event": "notice", "data": exec_res.notice}
                    if exec_res.action_card:
                        action_cards.append(exec_res.action_card)
                        yield {"event": "action_card", "data": exec_res.action_card}

                    messages.append({
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": exec_res.output_json,
                    })

            # 达到最大步数兜底
            fallback = ("".join(accumulated_text).strip() or "本次问题步骤较多，已达到单轮工具上限，请拆小一点再试。")
            assistant_msg = await append_message(
                user_id,
                conv_id,
                role="assistant",
                content=fallback,
                status="completed",
                steps=steps,
                notices=notices,
                action_cards=action_cards,
                elapsed_ms=elapsed_ms(),
                usage=usage_total,
            )
            saved_assistant = True
            next_task_state = update_task_state_from_turn(
                conv.get("taskState"),
                user_message=message.strip(),
                steps=steps,
                current_seq=int(assistant_msg.get("seq") or 0),
                resolved_candidate=route_decision.resolved_candidate,
            )
            await update_task_state(user_id, conv_id, next_task_state)
            yield {
                "event": "done",
                "data": {
                    "answer": fallback,
                    "steps": steps,
                    "notices": notices,
                    "action_cards": action_cards,
                    "usage": usage_total,
                    "conversation_id": conv_id,
                    "user_message_id": user_msg["id"],
                    "assistant_message_id": assistant_msg["id"],
                    "elapsed_ms": assistant_msg.get("elapsedMs"),
                    "ttft_ms": first_token_ms,
                    "route_reason": route_decision.reason,
                    "tools_count": len(tools),
                    "shop_mounted": route_decision.shop_mounted,
                },
            }
        except asyncio.CancelledError:
            if not saved_assistant:
                partial = "".join(accumulated_text).strip() or "（本次回答已中断）"
                await asyncio.shield(
                    append_message(
                        user_id,
                        conv_id,
                        role="assistant",
                        content=partial,
                        status="aborted",
                        steps=steps,
                        notices=notices,
                        action_cards=action_cards,
                        elapsed_ms=elapsed_ms(),
                        usage=usage_total,
                    )
                )
            raise
        except Exception as exc:
            logger.exception("教练流式生成失败 user=%s conv=%s", user_id, conv_id)
            if not saved_assistant:
                partial = "".join(accumulated_text).strip() or f"（回答失败：{exc}）"
                await append_message(
                    user_id,
                    conv_id,
                    role="assistant",
                    content=partial,
                    status="error",
                    steps=steps,
                    notices=notices,
                    action_cards=action_cards,
                    elapsed_ms=elapsed_ms(),
                    usage=usage_total,
                )
            yield {"event": "error", "data": {"message": f"教练调用失败：{exc}"}}


async def run_coach_chat(
    identity: UserIdentity,
    message: str,
    *,
    conversation_id: str | None = None,
    incognito: bool = False,
    client_message_id: str | None = None,
    llm_client: Any | None = None,
    gw: GatewayClient | None = None,
    routing_strategy: str = "context",
) -> dict[str, Any]:
    """非流式封装（兼容 /agent/chat）。"""
    done_data: dict[str, Any] = {}
    async for event in stream_coach_chat(
        identity,
        message,
        conversation_id=conversation_id,
        incognito=incognito,
        client_message_id=client_message_id,
        llm_client=llm_client,
        gw=gw,
        routing_strategy=routing_strategy,
    ):
        if event["event"] == "done":
            done_data = event["data"]
        elif event["event"] == "error":
            raise CoachError(event["data"].get("message") or "教练调用失败")
    if not done_data:
        raise CoachError("教练未返回有效回答")
    return done_data


__all__ = ["CoachError", "ConversationBusyError", "stream_coach_chat", "run_coach_chat"]
