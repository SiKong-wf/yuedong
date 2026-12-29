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
from collections.abc import AsyncIterator, Callable
from typing import Any

from openai import AsyncOpenAI

from ..auth import UserIdentity
from ..config import settings
from ..gateway_client import GatewayClient
from ..observability.trace import TraceCollector, export_trace, mask_payload, mask_text
from ..tools.registry import dispatch_tool, resolve_tools_for_turn
from ..workspace.conv_store import (
    append_message,
    create_conversation,
    get_conversation,
    list_messages,
)
from ..workspace.sandbox import ConversationBusyError, conversation_generation_guard
from ..workspace.tool_result_store import save_turn_tool_results
from .compactor import compact_conversation, should_auto_compact
from .context_builder import build_messages, build_workspace_block, estimate_fixed_prefix_chars

logger = logging.getLogger(__name__)

# 同轮可安全并发执行的纯只读 L0 工具集合（含写操作时强制串行以防状态竞争）
CONCURRENT_READ_ONLY_TOOLS = frozenset({
    "get_tool_doc",
    "read_tool_result",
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


def _empty_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _start_event(
    conv_id: str,
    conv: dict[str, Any],
    is_incognito: bool,
    user_message_id: Any,
) -> dict[str, Any]:
    return {
        "event": "start",
        "data": {
            "model": settings.deepseek_model,
            "conversation_id": conv_id,
            "title": conv.get("title"),
            "incognito": is_incognito,
            "user_message_id": user_message_id,
        },
    }


async def _resolve_conversation(
    user_id: int,
    conversation_id: str | None,
    user_text: str,
    incognito: bool,
) -> dict[str, Any]:
    if conversation_id:
        conv = await get_conversation(user_id, conversation_id)
        if conv is None:
            raise KeyError("会话不存在")
        return conv
    return await create_conversation(
        user_id,
        title=" ".join(user_text.split())[:28] or "新对话",
        incognito=incognito,
    )


async def _stream_manual_compact(
    user_id: int,
    conv: dict[str, Any],
    *,
    llm_client: Any | None,
    elapsed_ms: Callable[[], int],
) -> AsyncIterator[dict[str, Any]]:
    """处理手动 /compact 指令：折叠较早历史并输出标准 SSE 事件流。"""
    conv_id = str(conv["id"])
    is_incognito = bool(conv.get("incognito"))
    yield _start_event(conv_id, conv, is_incognito, None)

    comp_res = await compact_conversation(
        user_id,
        conv_id,
        llm_client=llm_client,
        keep_recent=4,
    )
    notices: list[dict[str, Any]] = []
    if comp_res.get("compacted"):
        text = (
            f"已完成上下文压缩：折叠较早 {comp_res['foldedCount']} 条消息，"
            f"保留最近 {comp_res['keptCount']} 条原文。"
        )
        notice = {"kind": "context_compacted", "text": text}
        notices.append(notice)
        yield {"event": "notice", "data": notice}
    else:
        text = str(comp_res.get("reason") or "当前会话消息较少，暂无需压缩。")

    yield {"event": "delta", "data": {"content": text}}
    yield {
        "event": "done",
        "data": {
            "answer": text,
            "steps": [],
            "notices": notices,
            "action_cards": [],
            "usage": _empty_usage(),
            "conversation_id": conv_id,
            "user_message_id": None,
            "assistant_message_id": None,
            "elapsed_ms": elapsed_ms(),
            "ttft_ms": elapsed_ms(),
            "compacted": bool(comp_res.get("compacted")),
            "folded_count": int(comp_res.get("foldedCount") or 0),
        },
    }


async def _maybe_auto_compact(
    user_id: int,
    conv: dict[str, Any],
    *,
    llm_client: Any | None,
    fixed_prefix_chars: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """逼近上下文预算或条数上限时自动折叠较早历史，保护 Prefix KV Cache；失败时降级继续。"""
    if not await should_auto_compact(user_id, conv, fixed_prefix_chars=fixed_prefix_chars):
        return conv, None
    conv_id = str(conv["id"])
    try:
        auto_comp = await compact_conversation(
            user_id,
            conv_id,
            llm_client=llm_client,
            keep_recent=6,
        )
        if not auto_comp.get("compacted"):
            return conv, None
        refreshed = await get_conversation(user_id, conv_id) or conv
        notice = {
            "kind": "context_compacted",
            "text": f"已自动折叠较早 {auto_comp['foldedCount']} 条历史以保持长对话流畅",
        }
        return refreshed, notice
    except Exception as exc:  # noqa: BLE001 - 压缩失败降级走既有裁剪，不阻断主链路
        logger.warning("自动上下文压缩失败（降级继续）：%s", exc)
        return conv, None


def _accumulate_usage(
    usage_obj: Any,
    usage_total: dict[str, int],
    step_usage: dict[str, int],
) -> None:
    if usage_obj is None:
        return
    for key in usage_total:
        val = getattr(usage_obj, key, None)
        if isinstance(val, int):
            usage_total[key] += val
            step_usage[key] += val


def _accumulate_tool_call_deltas(
    tool_calls: dict[int, dict[str, Any]],
    delta_calls: Any,
) -> None:
    for call in delta_calls or []:
        slot = tool_calls.setdefault(call.index, {"id": "", "name": "", "arguments": ""})
        if call.id:
            slot["id"] = call.id
        if call.function:
            if call.function.name:
                slot["name"] = call.function.name
            if call.function.arguments:
                slot["arguments"] += call.function.arguments


def _prepare_tool_calls(
    tool_calls: dict[int, dict[str, Any]],
    step_idx: int,
    turn_content: list[str],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], dict[str, Any]]:
    """整理本轮工具调用、补齐缺失 id、解析参数并构造 assistant tool_calls 消息。"""
    ordered = [tool_calls[i] for i in sorted(tool_calls)]
    parsed_calls: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for idx, call in enumerate(ordered):
        if not call["id"]:
            call["id"] = f"call_{step_idx}_{idx}"
        try:
            parsed_args = json.loads(call["arguments"] or "{}")
        except ValueError:
            parsed_args = {}
        parsed_calls.append((call, parsed_args))

    assistant_msg = {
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
    }
    return parsed_calls, assistant_msg


async def _execute_tool_calls(
    parsed_calls: list[tuple[dict[str, Any], dict[str, Any]]],
    identity: UserIdentity,
    *,
    is_incognito: bool,
    gw: GatewayClient | None,
    user_text: str,
    turn_sport_seconds: dict[str, int],
    conv_id: str | None = None,
    compact_until_seq: int = 0,
    mode_start_seq: int = 0,
) -> list[Any]:
    """同一轮全为只读 L0 工具时并发执行降延迟；涉及 L1/L2 写工具时严格串行防竞争。"""
    def _invoke(call: dict[str, Any], parsed_args: dict[str, Any]) -> Any:
        return dispatch_tool(
            call["name"],
            parsed_args,
            identity,
            incognito=is_incognito,
            gw=gw,
            user_message=user_text,
            turn_sport_seconds=turn_sport_seconds,
            conv_id=conv_id,
            compact_until_seq=compact_until_seq,
            mode_start_seq=mode_start_seq,
        )

    def _is_read_only_call(call: dict[str, Any], parsed_args: dict[str, Any]) -> bool:
        cname = call["name"]
        if cname in CONCURRENT_READ_ONLY_TOOLS:
            return True
        if cname == "run_tool":
            target = str(parsed_args.get("name") or "").strip()
            return target in CONCURRENT_READ_ONLY_TOOLS
        return False

    can_parallel = len(parsed_calls) >= 2 and all(
        _is_read_only_call(call, args) for call, args in parsed_calls
    )
    if can_parallel:
        return list(await asyncio.gather(*(_invoke(c, args) for c, args in parsed_calls)))
    return [await _invoke(c, args) for c, args in parsed_calls]


def _record_tool_trace(
    trace: TraceCollector,
    call_idx: int,
    tool_name: str,
    parsed_args: dict[str, Any],
    exec_res: Any,
    *,
    llm_ms: int,
    step_usage: dict[str, int],
    step_ttft_ms: int | None,
    is_incognito: bool,
) -> None:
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
    args_digest = (
        None
        if is_incognito
        else mask_text(json.dumps(mask_payload(parsed_args), ensure_ascii=False), 160)
    )
    trace.record_step(
        llm_ms=llm_ms if call_idx == 0 else 0,
        finish="tool_calls",
        usage=step_usage if call_idx == 0 else None,
        tool={
            "name": tool_name,
            "args_digest": args_digest,
            "exec_ms": exec_res.exec_ms,
            "status": exec_res.status,
            "result_bytes": exec_res.result_bytes,
            "result_preview": None if is_incognito else mask_text(exec_res.output_json),
        },
        hook=exec_res.hook,
        step_ttft_ms=step_ttft_ms if call_idx == 0 else None,
    )


def _finalize_trace(
    trace: TraceCollector,
    *,
    status: str,
    assistant_msg: dict[str, Any] | None,
    history_msgs: int,
    usage: dict[str, int],
    first_token_ms: int | None,
    elapsed_ms_val: int,
) -> None:
    trace.status = status
    trace.assistant_seq = int((assistant_msg or {}).get("seq") or 0)
    trace.ttft_ms = first_token_ms
    trace.elapsed_ms = elapsed_ms_val
    trace.set_context(
        history_msgs=history_msgs,
        prompt_tokens=usage["prompt_tokens"],
        completion_tokens=usage["completion_tokens"],
        total_tokens=usage["total_tokens"],
    )
    export_trace(trace)


async def stream_coach_chat(
    identity: UserIdentity,
    message: str,
    *,
    conversation_id: str | None = None,
    incognito: bool = False,
    client_message_id: str | None = None,
    llm_client: Any | None = None,
    gw: GatewayClient | None = None,
    routing_strategy: str = "deferred",
) -> AsyncIterator[dict[str, Any]]:
    """执行一次完整的真流式对话生命周期。"""
    user_id = identity.user_id
    user_text = message.strip()
    conv = await _resolve_conversation(user_id, conversation_id, user_text, incognito)
    conv_id = str(conv["id"])
    is_incognito = bool(conv.get("incognito"))
    # 本轮端到端计时：从落盘用户提问开始，到回答落盘为止，供前端展示「已完成 5m47s」
    started_at = time.perf_counter()

    def elapsed_ms() -> int:
        return int((time.perf_counter() - started_at) * 1000)

    async with conversation_generation_guard(user_id, conv_id):
        if user_text.lower() == "/compact":
            async for event in _stream_manual_compact(
                user_id, conv, llm_client=llm_client, elapsed_ms=elapsed_ms
            ):
                yield event
            return

        turn_timeout = max(0.05, float(settings.chat_turn_timeout_seconds))
        timeout_label_sec = int(round(turn_timeout)) if turn_timeout >= 1 else round(turn_timeout, 2)
        user_msg: dict[str, Any] | None = None
        trace: TraceCollector | None = None
        notices: list[dict[str, Any]] = []
        recent_history: list[dict[str, Any]] = []
        steps: list[dict[str, Any]] = []
        full_steps: list[dict[str, Any]] = []
        action_cards: list[dict[str, Any]] = []
        turn_sport_seconds: dict[str, int] = {}
        usage_total = _empty_usage()
        accumulated_text: list[str] = []
        first_token_ms: int | None = None
        saved_assistant = False

        async def _save_assistant(content: str, *, status: str, shield: bool = False) -> dict[str, Any]:
            save_coro = append_message(
                user_id,
                conv_id,
                role="assistant",
                content=content,
                status=status,
                steps=steps,
                notices=notices,
                action_cards=action_cards,
                elapsed_ms=elapsed_ms(),
                usage=usage_total,
                trace_id=trace.trace_id if trace is not None else None,
            )
            return await (asyncio.shield(save_coro) if shield else save_coro)

        async def _finish_turn(
            answer: str,
            *,
            trace_status: str,
            route_decision: Any,
            tools_count: int,
        ) -> dict[str, Any]:
            nonlocal saved_assistant
            assistant_msg = await _save_assistant(answer, status="completed")
            saved_assistant = True
            if trace is not None:
                _finalize_trace(
                    trace,
                    status=trace_status,
                    assistant_msg=assistant_msg,
                    history_msgs=len(recent_history),
                    usage=usage_total,
                    first_token_ms=first_token_ms,
                    elapsed_ms_val=int(assistant_msg.get("elapsedMs") or elapsed_ms()),
                )
            if full_steps and assistant_msg.get("dbId"):
                try:
                    await save_turn_tool_results(
                        user_id,
                        conv_id,
                        message_id=int(assistant_msg["dbId"]),
                        message_seq=int(assistant_msg.get("seq") or 0),
                        incognito=is_incognito,
                        full_steps=full_steps,
                    )
                except Exception as recall_exc:  # noqa: BLE001 - 工具存档落盘失败不阻断已完成的回答
                    logger.warning(
                        "外置工具结果存档失败（已忽略）user=%s conv=%s seq=%s err=%s",
                        user_id,
                        conv_id,
                        assistant_msg.get("seq"),
                        recall_exc,
                    )
            return {
                "event": "done",
                "data": {
                    "answer": answer,
                    "steps": steps,
                    "notices": notices,
                    "action_cards": action_cards,
                    "usage": usage_total,
                    "conversation_id": conv_id,
                    "user_message_id": user_msg["id"] if user_msg is not None else None,
                    "assistant_message_id": assistant_msg["id"],
                    "elapsed_ms": assistant_msg.get("elapsedMs"),
                    "ttft_ms": first_token_ms,
                    "route_reason": route_decision.reason,
                    "tools_count": tools_count,
                    "shop_mounted": route_decision.shop_mounted,
                    "trace_id": trace.trace_id if trace is not None else None,
                },
            }

        async def _persist_failure(content: str, *, status: str, shield: bool = False) -> None:
            nonlocal saved_assistant
            if saved_assistant or user_msg is None:
                return
            persist_timeout = max(0.05, float(settings.chat_persist_timeout_seconds))
            save_coro = _save_assistant(content, status=status)
            msg: dict[str, Any] | None = None
            try:
                if shield:
                    msg = await asyncio.shield(asyncio.wait_for(save_coro, timeout=persist_timeout))
                else:
                    msg = await asyncio.wait_for(save_coro, timeout=persist_timeout)
                saved_assistant = True
            except TimeoutError:
                logger.error(
                    "善后落盘超时（%.1fs），已放弃写库以保障及时释放锁 user=%s conv=%s status=%s",
                    persist_timeout,
                    user_id,
                    conv_id,
                    status,
                )
            except Exception as persist_exc:  # noqa: BLE001
                logger.error(
                    "善后落盘失败，已放弃写库以保障及时释放锁 user=%s conv=%s status=%s err=%s",
                    user_id,
                    conv_id,
                    status,
                    persist_exc,
                )
            if trace is not None:
                _finalize_trace(
                    trace,
                    status=status,
                    assistant_msg=msg,
                    history_msgs=len(recent_history),
                    usage=usage_total,
                    first_token_ms=first_token_ms,
                    elapsed_ms_val=elapsed_ms(),
                )

        try:
            async with asyncio.timeout(turn_timeout):
                user_msg = await append_message(
                    user_id,
                    conv_id,
                    role="user",
                    content=user_text,
                    client_message_id=client_message_id,
                )
                conv = await get_conversation(user_id, conv_id) or conv
                trace = TraceCollector(
                    user_id=user_id,
                    conv_id=conv_id,
                    model=settings.deepseek_model,
                    incognito=is_incognito,
                    user_seq=int(user_msg.get("seq") or 0),
                )
                yield _start_event(conv_id, conv, is_incognito, user_msg["id"])

                route_decision = await resolve_tools_for_turn(
                    identity,
                    user_text,
                    incognito=is_incognito,
                    strategy=routing_strategy,
                )
                tools = route_decision.tools
                workspace_block = "" if is_incognito else await build_workspace_block(user_id)
                fixed_prefix_chars = estimate_fixed_prefix_chars(
                    incognito=is_incognito,
                    workspace_block=workspace_block,
                    tool_catalog=route_decision.tool_catalog,
                    compact_summary=str(conv.get("compactSummary") or ""),
                    compact_until=int(conv.get("compactUntilSeq") or 0),
                )

                conv, comp_notice = await _maybe_auto_compact(
                    user_id,
                    conv,
                    llm_client=llm_client,
                    fixed_prefix_chars=fixed_prefix_chars,
                )
                if comp_notice is not None:
                    notices.append(comp_notice)
                    yield {"event": "notice", "data": comp_notice}

                recent_history = await list_messages(
                    user_id,
                    conv_id,
                    after_seq=int(conv.get("modeStartSeq") or 0) if is_incognito else int(conv.get("compactUntilSeq") or 0),
                    limit=8,
                    exclude_private=not is_incognito,
                    only_private=is_incognito,
                    include_extra=False,
                )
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
                messages = await build_messages(
                    user_id,
                    conv,
                    user_text,
                    tool_catalog=route_decision.tool_catalog,
                    workspace_block=workspace_block,
                )
                client = llm_client or _default_llm_client()

                for step_idx in range(max(1, settings.agent_max_steps)):
                    llm_started = time.perf_counter()
                    step_usage = _empty_usage()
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
                        _accumulate_usage(getattr(chunk, "usage", None), usage_total, step_usage)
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
                        _accumulate_tool_call_deltas(tool_calls, getattr(delta, "tool_calls", None))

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
                        yield await _finish_turn(
                            answer,
                            trace_status="completed",
                            route_decision=route_decision,
                            tools_count=len(tools),
                        )
                        return

                    parsed_calls, assistant_tool_msg = _prepare_tool_calls(
                        tool_calls, step_idx, turn_content
                    )
                    messages.append(assistant_tool_msg)
                    for call, parsed_args in parsed_calls:
                        if call["name"] == "run_tool" and isinstance(parsed_args.get("name"), str) and parsed_args["name"].strip():
                            raw_inner = parsed_args.get("args") if "args" in parsed_args else parsed_args.get("arguments")
                            yield {
                                "event": "tool",
                                "data": {
                                    "tool": parsed_args["name"].strip(),
                                    "arguments": raw_inner if isinstance(raw_inner, dict) else {},
                                    "via": "run_tool",
                                },
                            }
                        else:
                            yield {"event": "tool", "data": {"tool": call["name"], "arguments": parsed_args}}

                    exec_results = await _execute_tool_calls(
                        parsed_calls,
                        identity,
                        is_incognito=is_incognito,
                        gw=gw,
                        user_text=user_text,
                        turn_sport_seconds=turn_sport_seconds,
                        conv_id=conv_id,
                        compact_until_seq=int(conv.get("compactUntilSeq") or 0),
                        mode_start_seq=int(conv.get("modeStartSeq") or 0),
                    )

                    for call_idx, ((call, parsed_args), exec_res) in enumerate(zip(parsed_calls, exec_results)):
                        tool_name = exec_res.effective_tool or call["name"]
                        effective_args = (
                            exec_res.effective_args
                            if exec_res.effective_args is not None
                            else parsed_args
                        )
                        steps.append({
                            "tool": tool_name,
                            "arguments": effective_args,
                            "result": exec_res.output_json[:1200],
                        })
                        full_steps.append({
                            "tool": tool_name,
                            "arguments": effective_args,
                            "result": exec_res.output_json,
                        })
                        _record_tool_trace(
                            trace,
                            call_idx,
                            tool_name,
                            effective_args,
                            exec_res,
                            llm_ms=llm_ms,
                            step_usage=step_usage,
                            step_ttft_ms=step_ttft_ms,
                            is_incognito=is_incognito,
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

                fallback = (
                    "".join(accumulated_text).strip()
                    or "本次问题步骤较多，已达到单轮工具上限，请拆小一点再试。"
                )
                yield await _finish_turn(
                    fallback,
                    trace_status="max_steps",
                    route_decision=route_decision,
                    tools_count=len(tools),
                )
        except TimeoutError:
            logger.warning(
                "教练本轮对话超过总超时上限（%.1fs），已中止循环 user=%s conv=%s",
                turn_timeout,
                user_id,
                conv_id,
            )
            timeout_msg = f"本轮回复已超过 {timeout_label_sec} 秒超时上限，已自动中止，请稍后重试。"
            accumulated = "".join(accumulated_text).strip()
            partial = (
                f"{accumulated}\n\n（{timeout_msg}）"
                if accumulated
                else f"（{timeout_msg}）"
            )
            await _persist_failure(partial, status="timeout", shield=True)
            yield {
                "event": "error",
                "data": {
                    "message": timeout_msg,
                    "code": "TURN_TIMEOUT",
                    "timeout_seconds": timeout_label_sec,
                },
            }
        except ConversationBusyError:
            raise
        except asyncio.CancelledError:
            partial = "".join(accumulated_text).strip() or "（本次回答已中断）"
            await _persist_failure(partial, status="aborted", shield=True)
            raise
        except Exception as exc:
            logger.exception("教练流式生成失败 user=%s conv=%s", user_id, conv_id)
            partial = "".join(accumulated_text).strip() or f"（回答失败：{exc}）"
            await _persist_failure(partial, status="error")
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
    routing_strategy: str = "deferred",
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
