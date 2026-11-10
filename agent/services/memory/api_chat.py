"""聊天生命周期接口：prepare 前置准备、complete 落库助手中断/失败、release 释放租约。

在架构中的角色：多 Agent 拆分后，会话、消息与任务队列都归 Memory Service 独占，Coordinator
只负责调用 LLM 与工具，不再直接写 conversation/message/agent_job 表。一次对话的三步是：
prepare（找/建会话、幂等检查、抢租约、构建上下文、落库用户消息）→ Coordinator 生成回答 →
complete（落库助手消息、投递记忆抽取与摘要任务；启用 RabbitMQ 时改写 outbox 事件）→
release（释放生成租约）。

被谁调用：Coordinator 的 app/memory_service_client.py。
依赖：app.db.SessionLocal、app.memory.context.build_context、
app.memory.repository（ConversationRepository/MessageRepository/LeaseLost）、
app.memory.job_repository.JobRepository、app.memory.outbox_repository.OutboxRepository。

409 统一返回结构化 detail：{"code": ..., "message": ...}，code 取 DUPLICATE_MESSAGE
（重复提交）、LEASE_BUSY（他人正在生成）、LEASE_LOST（租约已失效），调用方据此分流处理。
"""

import hashlib
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import SessionLocal
from app.memory.context import build_context
from app.memory.job_repository import JobRepository
from app.memory.models import Conversation, Message
from app.memory.outbox_repository import OutboxRepository
from app.memory.repository import (
    ConversationRepository,
    LeaseLost,
    MessageRepository,
)
from services.common.auth import require_internal_token

from .schemas import ChatCompleteRequest, ChatPrepareRequest, ChatReleaseRequest

router = APIRouter(prefix="/internal/chat", tags=["chat"])


@router.post("/prepare")
async def prepare(body: ChatPrepareRequest, _: None = Depends(require_internal_token)) -> dict:
    """对话前置准备，返回租约、用户消息与 L1 上下文。

    流程：找/建会话 → 幂等检查 → 抢租约 → build_context → 落库用户消息。任一步失败都会
    释放租约，避免会话被一直判定为“生成中”。归属校验与租约接口口径一致：会话不存在或
    不属于该用户 404，被他人持有租约 409。
    """
    async with SessionLocal() as session:
        if body.conversationId:
            conversation = await ConversationRepository.get(
                session, body.userId, body.conversationId,
            )
            if conversation is None:
                raise HTTPException(status_code=404, detail="会话不存在")
        else:
            conversation = await ConversationRepository.create(
                session,
                body.userId,
                title=_title_from(body.message),
            )

        # 先查幂等键：重复请求不应再次抢锁，也不应写入第二条用户消息
        if body.clientMessageId:
            existing = await MessageRepository.find_by_client_id(
                session, conversation.id, body.clientMessageId,
            )
            if existing is not None:
                raise HTTPException(
                    status_code=409,
                    detail={"code": "DUPLICATE_MESSAGE", "message": "重复的消息请求"},
                )

        # 服务端生成租约 token，后续 complete/release 都必须带它证明持有权
        lease_token = uuid4().hex
        acquired = await ConversationRepository.acquire_generation(
            session, body.userId, conversation.id, lease_token,
        )
        if not acquired:
            raise HTTPException(
                status_code=409,
                detail={"code": "LEASE_BUSY", "message": "该会话正在生成"},
            )

        try:
            history = await build_context(
                session, body.userId, conversation.id, body.message,
            )
            user_message = await MessageRepository.append(
                session,
                conversation,
                role="user",
                content=body.message,
                client_message_id=body.clientMessageId,
                lease_token=lease_token,
            )
        except LeaseLost as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": "LEASE_LOST", "message": "租约已失效"},
            ) from exc
        except BaseException:
            # 上下文构建或落库失败（含 CancelledError 等 BaseException）必须归还租约，
            # 否则会话最长要等 TTL 过期才能再聊
            await ConversationRepository.release_generation(
                session, body.userId, conversation.id, lease_token,
            )
            raise

        # append 可能已更新标题/计数，刷新后回显调用方真实落库状态
        await session.refresh(conversation)
        return {
            "conversation": _conversation_dict(conversation),
            "userMessage": _message_dict(user_message),
            "history": history,
            "leaseToken": lease_token,
        }


@router.post("/complete")
async def complete(body: ChatCompleteRequest, _: None = Depends(require_internal_token)) -> dict:
    """落库助手消息并投递后置任务，返回助手消息。

    先校验会话归属与租约（token 不匹配说明已被新请求接管 -> 409），再以 lease_token 写入，
    避免旧请求覆盖新会话。每条回答投递 memory_extract；每 N 条消息额外投递一次 summary。
    本接口不释放租约，由调用方在 finally 调 /internal/chat/release。
    """
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(
            session, body.userId, body.conversationId,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        if conversation.generation_token != body.leaseToken:
            raise HTTPException(
                status_code=409,
                detail={"code": "LEASE_LOST", "message": "租约已失效"},
            )

        # 助手消息的幂等键 = 用户消息 clientMessageId + ":assistant"，与用户消息命名空间
        # 隔离；超时重试时直接回放已落库的助手消息，不重复写行、不重复投递后置任务。
        # 解析时必须限定 role="assistant"：用户键 `foo:assistant` 与助手派生键字面重合，
        # 只按幂等键查会把用户行当成助手回放，静默丢掉本轮回答与 memory_extract 任务。
        assistant_client_id = None
        if body.clientMessageId:
            assistant_client_id, replayed = await _resolve_assistant_client_id(
                session, body.conversationId, body.clientMessageId,
            )
            if replayed is not None:
                return {"assistantMessage": _message_dict(replayed)}

        try:
            # commit=False：助手消息先留在当前事务里，等后置任务一并入队后再原子提交
            assistant = await MessageRepository.append(
                session,
                conversation,
                role="assistant",
                content=body.content,
                status=body.status,
                steps=body.steps or None,
                model=settings.deepseek_model,
                client_message_id=assistant_client_id,
                lease_token=body.leaseToken,
                commit=False,
            )
        except LeaseLost as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": "LEASE_LOST", "message": "租约已失效"},
            ) from exc

        # 消息与任务同事务提交：入队失败会整体回滚，重试不会产生重复助手消息
        await _enqueue_post_chat(session, conversation, assistant)
        await session.commit()
        # expire_on_commit=False，消息字段仍可读，无需 refresh
        return {"assistantMessage": _message_dict(assistant)}


@router.post("/release")
async def release(body: ChatReleaseRequest, _: None = Depends(require_internal_token)) -> dict:
    """释放生成租约；旧 token 或重复释放都幂等返回 ok，不会清掉别人的锁。"""
    async with SessionLocal() as session:
        await ConversationRepository.release_generation(
            session, body.userId, body.conversationId, body.token,
        )
        return {"ok": True}


async def _enqueue_post_chat(
        session: AsyncSession,
        conversation: Conversation,
        assistant: Message,
) -> None:
    """投递后置处理：启用 RabbitMQ 时写 outbox，否则保持 agent_job 兼容路径。

    append 以 commit=False 调用，只 flush 不 commit，因此这里的入队/写事件与助手消息处于
    同一事务，由 complete 统一提交：任一步失败整体回滚，重试不会留下孤立消息或半套任务。
    outbox 路径把“记忆抽取 + 摘要”整体委托给事件消费者，complete 不再直接投递 agent_job。
    """
    # 按助手消息序号取模定期摘要；下限 2 防止配置为 0/1 时每轮都触发或除零
    every = max(2, settings.summary_every_messages)
    should_summarize = assistant.seq >= every and assistant.seq % every == 0

    if settings.rabbitmq_enabled:
        await OutboxRepository.enqueue(
            session,
            "conversation.completed",
            conversation.id,
            {
                "userId": conversation.user_id,
                "assistantMessageId": assistant.id,
                "shouldSummarize": should_summarize,
            },
        )
        return

    await JobRepository.enqueue(
        session,
        "memory_extract",
        conversation.user_id,
        conversation.id,
        {"assistant_message_id": assistant.id},
    )
    if should_summarize:
        await JobRepository.enqueue(
            session,
            "summary",
            conversation.user_id,
            conversation.id,
            {},
        )


async def _resolve_assistant_client_id(
        session: AsyncSession,
        conversation_id: str,
        client_message_id: str,
) -> tuple[str, Message | None]:
    """派生助手幂等键，并顺带查出可回放的助手消息。

    用户消息可能先占用 `foo:assistant`（用户键与助手派生键字面重合），而 uk_conv_client 对
    同一会话内的 client_message_id 唯一：此时继续用同一键写助手消息会撞唯一约束。因此该键
    被任意角色占用且不是助手行时，退回哈希键；哈希对同一 clientMessageId 稳定，重试仍命中
    同一条助手消息，不会重复写行或重复投递任务。

    返回 (助手幂等键, 已存在的助手消息或 None)。
    """
    key = _assistant_client_id(client_message_id)
    existing = await MessageRepository.find_by_client_id(
        session, conversation_id, key, role="assistant",
    )
    if existing is not None:
        return key, existing
    # 键已被用户消息占用：换成哈希键再查一次，避免写入时违反唯一约束
    if await MessageRepository.find_by_client_id(session, conversation_id, key) is not None:
        key = _hashed_client_id(client_message_id)
        existing = await MessageRepository.find_by_client_id(
            session, conversation_id, key, role="assistant",
        )
    return key, existing


def _assistant_client_id(client_message_id: str) -> str:
    """派生助手消息幂等键：`<clientMessageId>:assistant`，并保证不超过列宽 36。

    前端用 crypto.randomUUID() 生成 36 位幂等键，直接加后缀会超出 varchar(36)，
    因此超长时改用 sha1 摘要并保留独立前缀；前缀保证不会与用户消息的幂等键碰撞。
    """
    candidate = f"{client_message_id}:assistant"
    if len(candidate) <= 36:
        return candidate
    return _hashed_client_id(client_message_id)


def _hashed_client_id(client_message_id: str) -> str:
    """把幂等键压成 36 位列宽内的独立前缀键，用于超长键或派生键被占用时。"""
    digest = hashlib.sha1(client_message_id.encode("utf-8")).hexdigest()
    return f"a:{digest[:34]}"


def _conversation_dict(conversation: Conversation) -> dict[str, Any]:
    """会话回显字段：只暴露 Coordinator 需要的标识与标题。"""
    return {
        "id": conversation.id,
        "userId": conversation.user_id,
        "title": conversation.title,
    }


def _message_dict(message: Message) -> dict[str, Any]:
    """消息回显字段：id/所属会话/序号/角色/内容/状态与幂等键。

    clientMessageId 回传给 Coordinator 便于重放同一幂等键；prepare 返回的用户消息也会
    带上它，complete 据此派生助手消息幂等键。
    """
    return {
        "id": message.id,
        "conversationId": message.conversation_id,
        "seq": message.seq,
        "role": message.role,
        "content": message.content,
        "status": message.status,
        "clientMessageId": message.client_message_id,
    }


def _title_from(content: str, limit: int = 30) -> str:
    """用首条消息前 30 个字符生成会话标题，空白输入回退为“新对话”。"""
    text = " ".join(content.strip().split())
    return text[:limit] or "新对话"
