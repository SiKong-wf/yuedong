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
from ..observability.trace import TraceCollector, export_trace, mask_payload, mask_text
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
from .compactor import compact_conversation, should_auto_compact
from .context_builder import build_messages

logger = logging.getLogger(__name__)

# 同轮可安全并发执行的纯只读 L0 工具集合（含写操作时强制串行以防状态竞争）
CONCURRENT_READ_ONLY_TOOLS = frozenset({
    "get_coach_snapshot",
    "get_leaderboard_gap",
    "search_knowledge",
    "read_note",
    "search_notes",
    "search_gear_and_deals",
    "calc_best_deal",
    "get_my_orders_and_coupons",
    "admin_audit_overview",
})

_shared_llm_client: AsyncOpenAI | None = None
_shared_llm_key: tuple[str, str, float] | None = None


class CoachError(RuntimeError):
    """可预期的引擎配置或模型错误。"""


def _default_llm_client() -> AsyncOpenAI:
    """进程级复用 AsyncOpenAI 客户端与底层连接池，降低重复 TLS 握手与 TTFT。"""
    global _shared_llm_client, _shared_llm_key
    if not settings.deepseek_api_key:
        raise CoachError("未配置 DEEPSEEK_API_KEY，请在 agent/.env 中填写")
    key = (settings.deepseek_api_key, settings.deepseek_base_url, float(settings.request_timeout))
    if _shared_llm_client is not None and _shared_llm_key == key:
        return _shared_llm_client
    _shared_llm_client = AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=settings.request_timeout,
    )
    _shared_llm_key = key
    return _shared_llm_client


async def close_llm_client() -> None:
    """关闭复用的全局 AsyncOpenAI 连接池（供 FastAPI lifespan 停机调用）。"""
    global _shared_llm_client, _shared_llm_key
    client = _shared_llm_client
    _shared_llm_client = None
    _shared_llm_key = None
    if client is not None:
        try:
            await client.close()
        except Exception:  # noqa: BLE001
            pass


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
        # 手动 /compact 指令：直接折叠较早历史以释放上下文并保护 Prefix KV Cache
        if message.strip().lower() == "/compact":
            yield {
                "event": "start",
                "data": {
                    "model": settings.deepseek_model,
                    "conversation_id": conv_id,
                    "title": conv.get("title"),
                    "incognito": is_incognito,
                    "user_message_id": None,
                },
            }
            comp_res = await compact_conversation(
                user_id,
                conv_id,
                llm_client=llm_client,
                keep_recent=4,
            )
            notices_compact: list[dict[str, Any]] = []
            if comp_res.get("compacted"):
                text = (
                    f"已完成上下文压缩：折叠较早 {comp_res['foldedCount']} 条消息，"
                    f"保留最近 {comp_res['keptCount']} 条原文。"
                )
                notice = {"kind": "context_compacted", "text": text}
                notices_compact.append(notice)
                yield {"event": "notice", "data": notice}
            else:
                text = str(comp_res.get("reason") or "当前会话消息较少，暂无需压缩。")
            yield {"event": "delta", "data": {"content": text}}
            yield {
                "event": "done",
                "data": {
                    "answer": text,
                    "steps": [],
                    "notices": notices_compact,
                    "action_cards": [],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                    "conversation_id": conv_id,
                    "user_message_id": None,
                    "assistant_message_id": None,
                    "elapsed_ms": elapsed_ms(),
                    "ttft_ms": elapsed_ms(),
                    "compacted": bool(comp_res.get("compacted")),
                    "folded_count": int(comp_res.get("foldedCount") or 0),
                },
            }
            return

        user_msg = await append_message(
            user_id,
            conv_id,
            role="user",
            content=message.strip(),
            client_message_id=client_message_id,
        )
        # 刷新标题等元数据
        conv = get_conversation(user_id, conv_id) or conv
        trace = TraceCollector(
            user_id=user_id,
            conv_id=conv_id,
            model=settings.deepseek_model,
            incognito=is_incognito,
            user_seq=int(user_msg.get("seq") or 0),
        )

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

        notices: list[dict[str, Any]] = []
        # 逼近上下文预算时自动执行一次批量折叠，避免每轮 pop(0) 破坏 Prefix KV Cache
        if should_auto_compact(user_id, conv):
            try:
                auto_comp = await compact_conversation(
                    user_id,
                    conv_id,
                    llm_client=llm_client,
                    keep_recent=6,
                )
                if auto_comp.get("compacted"):
                    conv = get_conversation(user_id, conv_id) or conv
                    comp_notice = {
                        "kind": "context_compacted",
                        "text": f"已自动折叠较早 {auto_comp['foldedCount']} 条历史以保持长对话流畅",
                    }
                    notices.append(comp_notice)
                    yield {"event": "notice", "data": comp_notice}
            except Exception as exc:  # noqa: BLE001 - 压缩失败降级走既有裁剪，不阻断主链路
                logger.warning("自动上下文压缩失败（降级继续）：%s", exc)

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
        trace.set_route(
            strategy=routing_strategy,
            reason=route_decision.reason,
            tools=[
                (t.get("function") or {}).get("name") or t.get("name")
                for t in tools
                if isinstance(t, dict)
            ],
            shop_mounted=bool(route_decision.shop_mounted),
        )
        trace.set_context(history_msgs=len(recent_history))
        messages = build_messages(
            user_id,
            conv,
            message.strip(),
            extra_tail_hint=route_decision.context_hint,
        )
        client = llm_client or _default_llm_client()

        steps: list[dict[str, Any]] = []
        action_cards: list[dict[str, Any]] = []
        turn_sport_seconds: dict[str, int] = {}
        usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        accumulated_text: list[str] = []
        first_token_ms: int | None = None
        saved_assistant = False

        try:
            for step_idx in range(max(1, settings.agent_max_steps)):
                llm_started = time.perf_counter()
                step_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
                step_ttft_ms: int | None = None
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
                                step_usage[key] += val
                    if not getattr(chunk, "choices", None):
                        continue
                    delta = chunk.choices[0].delta
                    if getattr(delta, "content", None):
                        if first_token_ms is None:
                            first_token_ms = elapsed_ms()
                        if step_ttft_ms is None:
                            step_ttft_ms = int((time.perf_counter() - llm_started) * 1000)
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

                llm_ms = int((time.perf_counter() - llm_started) * 1000)

                if not tool_calls:
                    answer = "".join(accumulated_text).strip() or "暂时没有得到有效回答。"
                    trace.record_step(
                        llm_ms=llm_ms,
                        finish="stop",
                        usage=step_usage,
                        tool=None,
                        hook=None,
                        step_ttft_ms=step_ttft_ms,
                    )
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
                        trace_id=trace.trace_id,
                    )
                    saved_assistant = True
                    trace.status = "completed"
                    trace.assistant_seq = int(assistant_msg.get("seq") or 0)
                    trace.ttft_ms = first_token_ms
                    trace.elapsed_ms = int(assistant_msg.get("elapsedMs") or elapsed_ms())
                    trace.set_context(
                        history_msgs=len(recent_history),
                        prompt_tokens=usage_total["prompt_tokens"],
                        completion_tokens=usage_total["completion_tokens"],
                        total_tokens=usage_total["total_tokens"],
                    )
                    export_trace(trace)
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
                            "trace_id": trace.trace_id,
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

                # 同一轮全为只读 L0 工具时并发执行降延迟；涉及 L1/L2 写工具时严格串行防竞争
                parsed_calls: list[tuple[dict[str, Any], dict[str, Any]]] = []
                for call in ordered:
                    try:
                        parsed_args = json.loads(call["arguments"] or "{}")
                    except ValueError:
                        parsed_args = {}
                    parsed_calls.append((call, parsed_args))
                    yield {"event": "tool", "data": {"tool": call["name"], "arguments": parsed_args}}

                can_parallel = len(parsed_calls) >= 2 and all(
                    c["name"] in CONCURRENT_READ_ONLY_TOOLS for c, _ in parsed_calls
                )
                if can_parallel:
                    exec_results = list(
                        await asyncio.gather(
                            *(
                                dispatch_tool(
                                    c["name"],
                                    p_args,
                                    identity,
                                    incognito=is_incognito,
                                    gw=gw,
                                    user_message=message.strip(),
                                    turn_sport_seconds=turn_sport_seconds,
                                )
                                for c, p_args in parsed_calls
                            )
                        )
                    )
                else:
                    exec_results = []
                    for c, p_args in parsed_calls:
                        exec_results.append(
                            await dispatch_tool(
                                c["name"],
                                p_args,
                                identity,
                                incognito=is_incognito,
                                gw=gw,
                                user_message=message.strip(),
                                turn_sport_seconds=turn_sport_seconds,
                            )
                        )

                for call_idx, ((call, parsed_args), exec_res) in enumerate(zip(parsed_calls, exec_results)):
                    tool_name = call["name"]
                    steps.append({
                        "tool": tool_name,
                        "arguments": parsed_args,
                        "result": exec_res.output_json[:1200],
                    })
                    if exec_res.rag_trace:
                        rag_payload = exec_res.rag_trace
                        trace.record_rag(
                            str(parsed_args.get("query") or ""),
                            rag_payload,
                            latency_ms=rag_payload.get("_latency_ms"),
                        )
                    if exec_res.action_card and exec_res.action_card.get("ticketId"):
                        trace.record_ticket(
                            str(exec_res.action_card.get("ticketId")),
                            str(
                                exec_res.action_card.get("action")
                                or exec_res.action_card.get("actionType")
                                or tool_name
                            ),
                        )
                    trace.record_step(
                        llm_ms=llm_ms if call_idx == 0 else 0,
                        finish="tool_calls",
                        usage=step_usage if call_idx == 0 else None,
                        tool={
                            "name": tool_name,
                            "args_digest": None
                            if is_incognito
                            else mask_text(
                                json.dumps(mask_payload(parsed_args), ensure_ascii=False), 160
                            ),
                            "exec_ms": exec_res.exec_ms,
                            "status": exec_res.status,
                            "result_bytes": exec_res.result_bytes,
                            "result_preview": None
                            if is_incognito
                            else mask_text(exec_res.output_json),
                        },
                        hook=exec_res.hook,
                        step_ttft_ms=step_ttft_ms if call_idx == 0 else None,
                    )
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
                trace_id=trace.trace_id,
            )
            saved_assistant = True
            trace.status = "max_steps"
            trace.assistant_seq = int(assistant_msg.get("seq") or 0)
            trace.ttft_ms = first_token_ms
            trace.elapsed_ms = int(assistant_msg.get("elapsedMs") or elapsed_ms())
            trace.set_context(
                history_msgs=len(recent_history),
                prompt_tokens=usage_total["prompt_tokens"],
                completion_tokens=usage_total["completion_tokens"],
                total_tokens=usage_total["total_tokens"],
            )
            export_trace(trace)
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
                    "trace_id": trace.trace_id,
                },
            }
        except asyncio.CancelledError:
            if not saved_assistant:
                partial = "".join(accumulated_text).strip() or "（本次回答已中断）"
                cancelled_msg = await asyncio.shield(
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
                        trace_id=trace.trace_id,
                    )
                )
                trace.status = "aborted"
                trace.assistant_seq = int((cancelled_msg or {}).get("seq") or 0)
                trace.ttft_ms = first_token_ms
                trace.elapsed_ms = elapsed_ms()
                trace.set_context(
                    history_msgs=len(recent_history),
                    prompt_tokens=usage_total["prompt_tokens"],
                    completion_tokens=usage_total["completion_tokens"],
                    total_tokens=usage_total["total_tokens"],
                )
                export_trace(trace)
            raise
        except Exception as exc:
            logger.exception("教练流式生成失败 user=%s conv=%s", user_id, conv_id)
            if not saved_assistant:
                partial = "".join(accumulated_text).strip() or f"（回答失败：{exc}）"
                error_msg = await append_message(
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
                    trace_id=trace.trace_id,
                )
                trace.status = "error"
                trace.assistant_seq = int((error_msg or {}).get("seq") or 0)
                trace.ttft_ms = first_token_ms
                trace.elapsed_ms = elapsed_ms()
                trace.set_context(
                    history_msgs=len(recent_history),
                    prompt_tokens=usage_total["prompt_tokens"],
                    completion_tokens=usage_total["completion_tokens"],
                    total_tokens=usage_total["total_tokens"],
                )
                export_trace(trace)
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


__all__ = [
    "CoachError",
    "ConversationBusyError",
    "close_llm_client",
    "stream_coach_chat",
    "run_coach_chat",
]
