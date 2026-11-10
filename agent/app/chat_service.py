"""一次对话的完整生命周期编排。

流程：prepare_chat 经 Memory Service 做前置准备（找/建会话、幂等检查、抢生成锁、构建
上下文、落库用户消息）→ chat_events 先路由，再按路由交给 Data/General 专家，未覆盖的
场景回退单 Agent；无论哪条链路都经 complete 落库助手消息 → finally 经 release 释放生成锁。
记忆抽取与摘要任务由 Memory Service 在 complete 内同事务投递，Coordinator 不再直接访问会话库。

被谁调用：app/main.py 的 /agent/chat 与 /agent/chat/stream。
依赖：agent.stream_agent、routing.route_query、expert_client 的专家客户端、
config.settings、memory_service_client、chat_errors、httpx。
"""

import asyncio
import logging

import httpx

from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

from .agent import stream_agent
from .chat_errors import (
    ConversationBusy,
    ConversationNotFound,
    DuplicateRequest,
    LeaseLost,
)
from .config import settings
from .expert_client import data_client, general_client
from .memory_service_client import memory_client
from .routing import RouteDecision, route_query

logger = logging.getLogger(__name__)


@dataclass
class PreparedChat:
    """已完成前置校验、可以开始流式生成的对话上下文。"""

    conversation: dict[str, Any]
    user_message: dict[str, Any]
    history: list[dict[str, Any]]
    lease_token: str
    lease_lost: bool = False


async def prepare_chat(
        user_id: int,
        message: str,
        conversation_id: str | None = None,
        client_message_id: str | None = None,
) -> PreparedChat:
    """对话前置准备，必须在开始流式输出前同步完成。

    参数：
        user_id: 网关注入的用户 ID，Memory Service 用它做归属校验。
        message: 用户本轮输入。
        conversation_id: 为空则新建会话。
        client_message_id: 幂等键，重复则抛 DuplicateRequest。

    异常：
        ConversationNotFound: 会话不存在或不属于该用户。
        ConversationBusy: 该会话已有进行中的生成。
        LeaseLost: 409 且 detail.code 为 LEASE_LOST，说明租约已被接管。
        DuplicateRequest: 幂等键重复。
    """
    try:
        result = await memory_client.prepare(
            userId=user_id,
            message=message,
            conversationId=conversation_id,
            clientMessageId=client_message_id,
        )
    except httpx.HTTPStatusError as exc:
        # 409 的 detail 是结构化对象 {code, message}，据此区分重复请求与并发占用；
        # 上游 500/502 可能返回非 JSON 正文，解析失败按无 detail 处理
        try:
            payload = exc.response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        detail = payload.get("detail")
        code = detail.get("code") if isinstance(detail, dict) else None
        if exc.response.status_code == 404:
            raise ConversationNotFound(conversation_id or "") from exc
        if code == "DUPLICATE_MESSAGE":
            raise DuplicateRequest(0) from exc
        if code == "LEASE_LOST":
            raise LeaseLost(conversation_id or "") from exc
        if code == "LEASE_BUSY" or exc.response.status_code == 409:
            raise ConversationBusy(conversation_id or "") from exc
        raise
    return PreparedChat(
        conversation=result["conversation"],
        user_message=result["userMessage"],
        history=result["history"],
        lease_token=result["leaseToken"],
    )


async def chat_events(prepared: PreparedChat, token: str) -> AsyncIterator[dict[str, Any]]:
    """路由后把请求交给 Data/General/单 Agent，并统一落库与释放租约。

    事件顺序：start -> route -> agent_status -> delta/tool* -> done|error。
    Data/General 失败、safety/training 路由、General 判定需要安全评估时回退 legacy
    单 Agent，保证 Phase 1 在专家服务未覆盖的场景不回归。
    """
    conversation = prepared.conversation
    conversation_id = conversation["id"]
    user_id = conversation["userId"]
    # 累积增量文本：流被取消或报错时用它落库半截回答
    partial = ""
    # 助手消息是否已经落库；专家路径在 done 前后被取消时避免再写一条 aborted/error
    saved = [False]
    heartbeat = asyncio.create_task(_heartbeat(prepared))

    try:
        yield {
            "event": "start",
            "data": {
                "model": settings.deepseek_model,
                "conversation_id": conversation_id,
                "title": conversation.get("title"),
                "user_message_id": prepared.user_message["id"],
            },
        }
        decision = await route_query(prepared.user_message["content"])
        yield {"event": "route", "data": decision.event_data()}
        brief = _conversation_brief(prepared.history)

        if decision.route == "data":
            yield _agent_status("data", "running")
            answer, steps, status, _ = await _run_data(prepared, token, brief)
            if answer is None:
                async for event in _legacy_events(prepared, token, decision.route, [status], saved):
                    if event["event"] == "delta":
                        partial += event["data"].get("content", "")
                    yield event
            else:
                yield _agent_status("data", status["status"], latencyMs=status.get("latencyMs"))
                partial = answer
                yield {"event": "delta", "data": {"content": answer}}
                payload = await _done_payload(prepared, answer, steps, decision.route, [status])
                saved[0] = True
                yield {"event": "done", "data": payload}
        elif decision.route == "general":
            yield _agent_status("general", "running")
            answer, steps, statuses = await _run_general(prepared, token, brief)
            if answer is None:
                async for event in _legacy_events(prepared, token, decision.route, statuses, saved):
                    if event["event"] == "delta":
                        partial += event["data"].get("content", "")
                    yield event
            else:
                last_status = statuses[-1]["status"] if statuses else "ok"
                yield _agent_status("general", last_status)
                partial = answer
                yield {"event": "delta", "data": {"content": answer}}
                payload = await _done_payload(prepared, answer, steps, decision.route, statuses)
                saved[0] = True
                yield {"event": "done", "data": payload}
        else:
            # Phase 1 尚未上线 Safety/Training：直接回退单 Agent
            async for event in _legacy_events(prepared, token, decision.route, [], saved):
                if event["event"] == "delta":
                    partial += event["data"].get("content", "")
                yield event
    except asyncio.CancelledError:
        # 前端断开会取消任务：把已生成内容按 aborted 状态保存，便于续聊；
        # shield 保证第二次取消不会打断落库，已生成的半截回答仍能保存。
        # 若 done 已经落库，取消只发生在收尾事件阶段，不能再写 aborted。
        if not saved[0]:
            try:
                await asyncio.shield(_save_assistant(
                    prepared,
                    partial or "（本次回答被中断）",
                    steps=None,
                    status="aborted",
                ))
            except LeaseLost:
                logger.warning("租约已丢失，放弃保存中断回答 conversation=%s", conversation_id)
        raise
    except LeaseLost:
        logger.warning("生成租约已失效 conversation=%s", conversation_id)
        # 流式响应头已发出，只能用 error 事件告知客户端；code 供非流式链路还原为 409
        yield {
            "event": "error",
            "data": {"message": "该会话已由新的请求接管，请重试", "code": "LEASE_LOST"},
        }
    except Exception as exc:
        logger.exception("多 Agent 编排失败")
        # 同理：失败回答也要落库，shield 防止取消/超时打断写入；已落库则跳过
        if not saved[0]:
            try:
                await asyncio.shield(_save_assistant(
                    prepared,
                    partial or "（本次回答失败）",
                    steps=None,
                    status="error",
                ))
            except LeaseLost:
                logger.warning("租约已丢失，放弃保存失败回答 conversation=%s", conversation_id)
        yield {"event": "error", "data": {"message": f"Agent 调用失败：{exc}"}}
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
        # 只释放自己持有的租约，旧请求不能清掉新请求的锁；释放失败不影响本轮结果。
        # shield 保证 finally 里再被取消时 release 仍能跑完，否则会话会一直卡在 generating
        try:
            await asyncio.shield(memory_client.release(
                userId=user_id,
                conversationId=conversation_id,
                token=prepared.lease_token,
            ))
        except asyncio.CancelledError:
            logger.warning("释放租约时被取消 conversation=%s", conversation_id)
            raise
        except Exception:
            logger.exception("释放生成租约失败 conversation=%s", conversation_id)


async def run_chat(
        user_id: int,
        message: str,
        token: str,
        conversation_id: str | None = None,
        client_message_id: str | None = None,
) -> dict[str, Any]:
    """非流式对话：消费完整事件流，只返回 done 事件的数据。

    异常：Agent 出错时把 error 事件转成 RuntimeError，由 API 层映射为状态码。
    """
    prepared = await prepare_chat(user_id, message, conversation_id, client_message_id)
    result: dict[str, Any] = {}
    # 用 aclosing 保证异常退出时也关闭异步生成器，触发 chat_events 的 finally 释放租约
    async with aclosing(chat_events(prepared, token)) as events:
        async for event in events:
            if event["event"] == "done":
                result = event["data"]
            elif event["event"] == "error":
                if event["data"].get("code") == "LEASE_LOST":
                    raise LeaseLost(prepared.conversation["id"])
                raise RuntimeError(event["data"].get("message") or "Agent 调用失败")
    if not result:
        raise RuntimeError("Agent 没有返回有效回答")
    return result


async def _heartbeat(prepared: PreparedChat) -> None:
    """生成期间定期经 Memory Service 续租；续租 409 说明租约已被接管，停止后续写入。"""
    interval = max(1, settings.generation_heartbeat_seconds)
    while True:
        await asyncio.sleep(interval)
        try:
            await memory_client.renew(
                userId=prepared.conversation["userId"],
                conversationId=prepared.conversation["id"],
                token=prepared.lease_token,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                prepared.lease_lost = True
                logger.warning("租约续期失败 conversation=%s", prepared.conversation["id"])
                return
            logger.exception("租约心跳失败 conversation=%s", prepared.conversation["id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("租约心跳失败 conversation=%s", prepared.conversation["id"])


def _conversation_brief(history: list[dict[str, Any]] | None) -> str:
    """把 L1 上下文压成专家可读的短背景，最多 4000 字。"""
    lines: list[str] = []
    for item in (history or [])[-8:]:
        content = str(item.get("content") or "").strip()
        if content:
            lines.append(f"{item.get('role', 'user')}: {content}")
    return "\n".join(lines)[:4000]


def _agent_status(agent: str, status: str, **extra: Any) -> dict[str, Any]:
    """统一的 agent_status 事件；latencyMs 为空时不写入。"""
    data = {"agent": agent, "status": status}
    data.update({key: value for key, value in extra.items() if value is not None})
    return {"event": "agent_status", "data": data}


async def _run_data(
        prepared: PreparedChat,
        token: str,
        brief: str,
) -> tuple[str | None, list[dict[str, Any]], dict[str, Any], dict[str, Any] | None]:
    """调用 Data Expert；transport/5xx 返回 None 交给 legacy 兜底。"""
    conversation = prepared.conversation
    try:
        result = await data_client.query(
            user_id=conversation["userId"],
            query=prepared.user_message["content"],
            conversation_brief=brief,
            token=token,
        )
    except Exception:
        logger.exception("Data Expert 调用失败")
        return None, [], {"agent": "data", "status": "failed"}, None

    steps = [
        {
            "tool": str(item.get("tool") or ""),
            "status": str(item.get("status") or "ok"),
        }
        for item in (result.get("toolCalls") or [])
        if isinstance(item, dict)
    ]
    summary = str(result.get("summary") or "").strip()
    status = "ok" if result.get("available") else "failed"
    if not result.get("available") or not summary:
        summary = "暂时无法查询到你的运动数据，请稍后再试。"
    return summary, steps, {
        "agent": "data",
        "status": status,
        "latencyMs": result.get("latencyMs"),
    }, result


async def _run_general(
        prepared: PreparedChat,
        token: str,
        brief: str,
) -> tuple[str | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """调用 General Expert；needsData 最多补调一轮，needsSafety 回退 legacy。"""
    statuses: list[dict[str, Any]] = []
    data_steps: list[dict[str, Any]] = []
    try:
        result = await general_client.answer(
            query=prepared.user_message["content"],
            conversation_brief=brief,
        )
    except Exception:
        logger.exception("General Expert 调用失败")
        return None, [], [{"agent": "general", "status": "failed"}]
    statuses.append({
        "agent": "general",
        "status": "ok" if result.get("available", True) else "failed",
        "latencyMs": result.get("latencyMs"),
    })

    if result.get("needsSafety"):
        return None, [], statuses

    if result.get("needsData"):
        data_answer, data_steps, data_status, raw = await _run_data(prepared, token, brief)
        statuses.append(data_status)
        if data_answer is None:
            return "暂时无法查询到你的运动数据，请稍后再试。", [], statuses
        try:
            result = await general_client.answer(
                query=prepared.user_message["content"],
                conversation_brief=brief,
                data_result=raw,
            )
            statuses.append({
                "agent": "general",
                "status": "ok" if result.get("available", True) else "failed",
                "latencyMs": result.get("latencyMs"),
            })
        except Exception:
            logger.exception("General Expert 补调后回答失败")
            return data_answer, data_steps, statuses
        if result.get("needsSafety"):
            return None, [], statuses

    answer = str(result.get("answer") or "").strip() or "暂时没有得到有效回答。"
    return answer, data_steps, statuses


async def _done_payload(
        prepared: PreparedChat,
        answer: str,
        steps: list[dict[str, Any]],
        route: str,
        statuses: list[dict[str, Any]],
) -> dict[str, Any]:
    """保存助手消息并组装 done 事件数据。"""
    assistant = await _save_assistant(prepared, answer, steps, "completed")
    return {
        "answer": answer,
        "steps": steps,
        "route": route,
        "expert_statuses": statuses,
        "conversation_id": prepared.conversation["id"],
        "user_message_id": prepared.user_message["id"],
        "assistant_message_id": assistant["id"],
    }


async def _legacy_events(
        prepared: PreparedChat,
        token: str,
        route: str,
        statuses: list[dict[str, Any]],
        saved: list[bool],
) -> AsyncIterator[dict[str, Any]]:
    """运行单 Agent 并把 done 事件补成统一结构；start 由外层统一发出。"""
    yield _agent_status("legacy", "running")
    async for event in stream_agent(
            prepared.user_message["content"],
            token,
            history=prepared.history,
    ):
        if prepared.lease_lost:
            raise LeaseLost(prepared.conversation["id"])
        if event["event"] == "start":
            continue
        if event["event"] == "done":
            data = event["data"]
            answer = data.get("answer") or "暂时没有得到有效回答。"
            payload = await _done_payload(
                prepared,
                answer,
                data.get("steps") or [],
                route,
                statuses + [{"agent": "legacy", "status": "ok"}],
            )
            saved[0] = True
            data.update(payload)
            yield _agent_status("legacy", "done")
            yield event
        else:
            yield event


async def _save_assistant(
        prepared: PreparedChat,
        content: str,
        steps: list[dict[str, Any]] | None,
        status: str,
) -> dict[str, Any]:
    """经 Memory Service 落库助手消息；404/409 表示会话或租约已失效。

    steps 为 None（中断/失败场景）时归一为空列表，避免向服务端发送 null 触发校验失败。
    clientMessageId 透传本轮用户消息的幂等键，Memory Service 以 `:assistant` 命名空间
    派生助手消息的幂等键，保证超时重试不会写出重复助手消息与重复后置任务。
    用户消息没有幂等键时不附加该字段，保持请求体与旧调用方一致。
    """
    client_message_id = prepared.user_message.get("clientMessageId")
    idempotency: dict[str, Any] = {}
    if client_message_id:
        idempotency["clientMessageId"] = client_message_id
    try:
        result = await memory_client.complete(
            userId=prepared.conversation["userId"],
            conversationId=prepared.conversation["id"],
            content=content,
            status=status,
            steps=steps or [],
            leaseToken=prepared.lease_token,
            **idempotency,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (404, 409):
            raise LeaseLost(prepared.conversation["id"]) from exc
        raise
    return result["assistantMessage"]
