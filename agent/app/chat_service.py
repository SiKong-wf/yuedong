"""一次对话的完整生命周期编排。

流程：prepare_chat 做前置准备（找/建会话、幂等检查、抢生成锁、构建上下文、落库用户
消息）→ chat_events 转发 LLM 事件流并落库助手消息 → finally 释放生成锁 → 投递记忆抽取/
摘要后台任务。

被谁调用：app/main.py 的 /agent/chat 与 /agent/chat/stream。
依赖：agent.stream_agent、memory.context.build_context、memory.repository、
memory.job_repository、db.SessionLocal。
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from .agent import stream_agent
from .config import settings
from .db import SessionLocal
from .memory.context import build_context
from .memory.job_repository import JobRepository
from .memory.models import Conversation, Message, utcnow
from .memory.repository import (
    ConversationBusy,
    ConversationNotFound,
    ConversationRepository,
    LeaseLost,
    MessageRepository,
)

logger = logging.getLogger(__name__)


class DuplicateRequest(Exception):
    """同一会话内 client_message_id 重复，通常来自前端重试。"""

    def __init__(self, message_id: int) -> None:
        """记录已存在的消息 id，便于调用方定位重复请求。"""
        super().__init__("重复的消息请求")
        self.message_id = message_id


@dataclass
class PreparedChat:
    """已完成前置校验、可以开始流式生成的对话上下文。"""

    conversation: Conversation
    user_message: Message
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
        user_id: 网关注入的用户 ID，所有查询都带它做归属校验。
        message: 用户本轮输入。
        conversation_id: 为空则新建会话。
        client_message_id: 幂等键，重复则抛 DuplicateRequest。

    异常：
        ConversationNotFound: 会话不存在或不属于该用户。
        ConversationBusy: 该会话已有进行中的生成。
        DuplicateRequest: 幂等键重复。
    """
    async with SessionLocal() as session:
        if conversation_id:
            conversation = await ConversationRepository.get(session, user_id, conversation_id)
            if conversation is None:
                raise ConversationNotFound(conversation_id)
        else:
            conversation = await ConversationRepository.create(
                session,
                user_id,
                title=_title_from(message),
            )

        # 先查幂等键：重复请求不应再次抢锁或写入第二条用户消息
        if client_message_id:
            existing = await MessageRepository.find_by_client_id(
                session,
                conversation.id,
                client_message_id,
            )
            if existing is not None:
                raise DuplicateRequest(existing.id)

        # 条件更新抢租约；token 标识本次生成，后续写入/释放都必须匹配
        lease_token = uuid.uuid4().hex
        acquired = await ConversationRepository.acquire_generation(
            session,
            user_id,
            conversation.id,
            lease_token,
        )
        if not acquired:
            raise ConversationBusy(conversation.id)
        conversation.status = "generating"
        conversation.generation_token = lease_token
        conversation.generating_at = utcnow()

        try:
            history = await build_context(
                session,
                user_id,
                conversation.id,
                message,
            )
            user_message = await MessageRepository.append(
                session,
                conversation,
                role="user",
                content=message,
                client_message_id=client_message_id,
                lease_token=lease_token,
            )
        except Exception:
            # 上下文构建或落库失败要把租约还回去，否则会话会一直被判定为生成中
            await ConversationRepository.release_generation(
                session,
                user_id,
                conversation.id,
                lease_token,
            )
            raise

        return PreparedChat(
            conversation=conversation,
            user_message=user_message,
            history=history,
            lease_token=lease_token,
        )


async def chat_events(prepared: PreparedChat, token: str) -> AsyncIterator[dict[str, Any]]:
    """转发 Agent 事件流，并在结束/中断/异常时落库助手消息。

    事件顺序透传 stream_agent 的 start -> delta/tool* -> done|error，其中 start 与 done
    会补充会话/消息 id。无论成功与否，finally 都会释放生成锁。
    """
    conversation = prepared.conversation
    # 累积增量文本：流被取消或报错时用它落库半截回答
    partial = ""
    heartbeat = asyncio.create_task(_heartbeat(prepared))

    try:
        async for event in stream_agent(
                prepared.user_message.content,
                token,
                history=prepared.history,
        ):
            if prepared.lease_lost:
                raise LeaseLost(conversation.id)
            name = event["event"]
            if name == "start":
                event["data"].update({
                    "conversation_id": conversation.id,
                    "title": conversation.title,
                    "user_message_id": prepared.user_message.id,
                })
            elif name == "delta":
                partial += event["data"].get("content", "")
            elif name == "done":
                data = event["data"]
                answer = data.get("answer") or partial or "暂时没有得到有效回答。"
                assistant = await _save_assistant(
                    prepared,
                    answer,
                    steps=data.get("steps"),
                    status="completed",
                )
                if assistant is None:
                    raise LeaseLost(conversation.id)
                data.update({
                    "conversation_id": conversation.id,
                    "user_message_id": prepared.user_message.id,
                    "assistant_message_id": assistant.id,
                })
                # 记忆任务投递失败不影响本轮回答，只记日志
                try:
                    await _enqueue_post_chat(prepared, assistant.id, assistant.seq)
                except Exception:
                    logger.exception("投递记忆任务失败")
            yield event
    except asyncio.CancelledError:
        # 前端断开会取消任务：把已生成内容按 aborted 状态保存，便于续聊
        try:
            await _save_assistant(
                prepared,
                partial or "（本次回答被中断）",
                steps=None,
                status="aborted",
            )
        except LeaseLost:
            logger.warning("租约已丢失，放弃保存中断回答 conversation=%s", conversation.id)
        raise
    except LeaseLost:
        logger.warning("生成租约已失效 conversation=%s", conversation.id)
        yield {"event": "error", "data": {"message": "该会话已由新的请求接管，请重试"}}
    except Exception as exc:
        logger.exception("Agent 流式调用失败")
        try:
            await _save_assistant(
                prepared,
                partial or "（本次回答失败）",
                steps=None,
                status="error",
            )
        except LeaseLost:
            logger.warning("租约已丢失，放弃保存失败回答 conversation=%s", conversation.id)
        yield {"event": "error", "data": {"message": f"Agent 调用失败：{exc}"}}
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
        # 只释放自己持有的租约，旧请求不能清掉新请求的锁
        async with SessionLocal() as session:
            await ConversationRepository.release_generation(
                session,
                conversation.user_id,
                conversation.id,
                prepared.lease_token,
            )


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
    async for event in chat_events(prepared, token):
        if event["event"] == "done":
            result = event["data"]
        elif event["event"] == "error":
            raise RuntimeError(event["data"].get("message") or "Agent 调用失败")
    if not result:
        raise RuntimeError("Agent 没有返回有效回答")
    return result


async def _heartbeat(prepared: PreparedChat) -> None:
    """生成期间定期续租；续租失败说明租约已被接管，停止后续写入。"""
    interval = max(1, settings.generation_heartbeat_seconds)
    while True:
        await asyncio.sleep(interval)
        try:
            async with SessionLocal() as session:
                ok = await ConversationRepository.renew_generation(
                    session,
                    prepared.conversation.user_id,
                    prepared.conversation.id,
                    prepared.lease_token,
                )
            if not ok:
                prepared.lease_lost = True
                logger.warning("租约续期失败 conversation=%s", prepared.conversation.id)
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("租约心跳失败 conversation=%s", prepared.conversation.id)


async def _save_assistant(
        prepared: PreparedChat,
        content: str,
        steps: list[dict[str, Any]] | None,
        status: str,
) -> Message:
    """落库助手消息；重新读会话以确保 message_count/seq 是最新值。"""
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(
            session,
            prepared.conversation.user_id,
            prepared.conversation.id,
        )
        if conversation is None:
            raise ConversationNotFound(prepared.conversation.id)
        return await MessageRepository.append(
            session,
            conversation,
            role="assistant",
            content=content,
            status=status,
            steps=steps,
            model=settings.deepseek_model,
            lease_token=prepared.lease_token,
        )


async def _enqueue_post_chat(prepared: PreparedChat, assistant_message_id: int, assistant_seq: int) -> None:
    """投递后置任务：每条助手消息都做记忆抽取，每 N 条消息额外做一次摘要。"""
    async with SessionLocal() as session:
        await JobRepository.enqueue(
            session,
            "memory_extract",
            prepared.conversation.user_id,
            prepared.conversation.id,
            {"assistant_message_id": assistant_message_id},
        )
        # 按助手消息序号取模，保证长会话也能定期压缩上下文
        every = max(2, settings.summary_every_messages)
        if assistant_seq >= every and assistant_seq % every == 0:
            await JobRepository.enqueue(
                session,
                "summary",
                prepared.conversation.user_id,
                prepared.conversation.id,
                {},
            )
        await session.commit()


def _title_from(content: str, limit: int = 30) -> str:
    """用首条消息前 30 个字符生成会话标题，空白输入回退为“新对话”。"""
    text = " ".join(content.strip().split())
    return text[:limit] or "新对话"
