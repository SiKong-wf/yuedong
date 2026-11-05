import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from .agent import stream_agent
from .config import settings
from .db import SessionLocal
from .memory.context import build_context
from .memory.job_repository import JobRepository
from .memory.models import Conversation, Message
from .memory.repository import (
    ConversationBusy,
    ConversationNotFound,
    ConversationRepository,
    MessageRepository,
)

logger = logging.getLogger(__name__)


class DuplicateRequest(Exception):
    def __init__(self, message_id: int) -> None:
        super().__init__("重复的消息请求")
        self.message_id = message_id


@dataclass
class PreparedChat:
    conversation: Conversation
    user_message: Message
    history: list[dict[str, Any]]


async def prepare_chat(
        user_id: int,
        message: str,
        conversation_id: str | None = None,
        client_message_id: str | None = None,
) -> PreparedChat:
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

        if client_message_id:
            existing = await MessageRepository.find_by_client_id(
                session,
                conversation.id,
                client_message_id,
            )
            if existing is not None:
                raise DuplicateRequest(existing.id)

        acquired = await ConversationRepository.acquire_generation(
            session,
            user_id,
            conversation.id,
        )
        if not acquired:
            raise ConversationBusy(conversation.id)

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
            )
        except Exception:
            await ConversationRepository.release_generation(session, user_id, conversation.id)
            raise

        return PreparedChat(
            conversation=conversation,
            user_message=user_message,
            history=history,
        )


async def chat_events(prepared: PreparedChat, token: str) -> AsyncIterator[dict[str, Any]]:
    conversation = prepared.conversation
    partial = ""

    try:
        async for event in stream_agent(
                prepared.user_message.content,
                token,
                history=prepared.history,
        ):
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
                data.update({
                    "conversation_id": conversation.id,
                    "user_message_id": prepared.user_message.id,
                    "assistant_message_id": assistant.id,
                })
                try:
                    await _enqueue_post_chat(prepared, assistant.id, assistant.seq)
                except Exception:
                    logger.exception("投递记忆任务失败")
            yield event
    except asyncio.CancelledError:
        await _save_assistant(
            prepared,
            partial or "（本次回答被中断）",
            steps=None,
            status="aborted",
        )
        raise
    except Exception as exc:
        logger.exception("Agent 流式调用失败")
        await _save_assistant(
            prepared,
            partial or "（本次回答失败）",
            steps=None,
            status="error",
        )
        yield {"event": "error", "data": {"message": f"Agent 调用失败：{exc}"}}
    finally:
        async with SessionLocal() as session:
            await ConversationRepository.release_generation(
                session,
                conversation.user_id,
                conversation.id,
            )


async def run_chat(
        user_id: int,
        message: str,
        token: str,
        conversation_id: str | None = None,
        client_message_id: str | None = None,
) -> dict[str, Any]:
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


async def _save_assistant(
        prepared: PreparedChat,
        content: str,
        steps: list[dict[str, Any]] | None,
        status: str,
) -> Message:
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
        )


async def _enqueue_post_chat(prepared: PreparedChat, assistant_message_id: int, assistant_seq: int) -> None:
    async with SessionLocal() as session:
        await JobRepository.enqueue(
            session,
            "memory_extract",
            prepared.conversation.user_id,
            prepared.conversation.id,
            {"assistant_message_id": assistant_message_id},
        )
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
    text = " ".join(content.strip().split())
    return text[:limit] or "新对话"
