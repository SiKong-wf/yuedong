"""会话、消息与长期记忆接口：把原先 Agent 进程内的 REST 读写迁到 Memory Service。

在架构中的角色：多 Agent 拆分后数据库归 Memory Service 独占，Coordinator 不再直接访问
conversation/message/agent_memory/agent_archive 表，而是通过这些内部接口完成列表、新建、
改名、软删除、归档、记忆查询与 forget。行为与旧 app/main.py 的对外接口保持一致，
序列化字段也沿用前端的驼峰结构，后续 Coordinator 只需做透明代理。

被谁调用：Coordinator 的 app/memory_service_client.py（后续任务），以及 MCP 的知识检索链路。
依赖：app.db.SessionLocal、app.memory.repository（会话/消息）、
app.memory.memory_repository（长期记忆）、app.memory.job_repository（归档任务）、
app.memory.forget（forget 候选）。

删除会话与手动归档的差异：删除会投递带 purge_after_archive 的归档任务，worker 归档成功后
才清正文并硬删会话；手动归档只投递空 payload，仅归档不清库。
"""

import asyncio
from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.db import SessionLocal
from app.embeddings import FastEmbedEmbeddingFunction
from app.memory.cleanup import PURGE_AFTER_ARCHIVE_KEY
from app.memory.forget import resolve_forget_candidates
from app.memory.job_repository import JobRepository
from app.memory.memory_repository import MemoryRepository
from app.memory.models import AgentArchive
from app.memory.repository import (
    ConversationNotFound,
    ConversationRepository,
    MessageRepository,
)
from services.common.auth import require_internal_token

router = APIRouter(prefix="/internal", tags=["memory"])

# 查询向量化的模型实例：模型加载只发生一次，向量检索与聊天召回共用同一模型口径
_embedder = FastEmbedEmbeddingFunction()


class ConversationCreateRequest(BaseModel):
    """新建会话入参：title 可省略，默认“新对话”，最长 100 字。"""

    userId: int
    title: str | None = Field(default=None, max_length=100)


class ConversationRenameRequest(BaseModel):
    """重命名会话入参：与旧接口一致，标题 1~100 字。"""

    title: str = Field(min_length=1, max_length=100)


class ArchiveRequest(BaseModel):
    """手动归档入参：userId 允许放在 body 里，也兼容 query 参数。"""

    userId: int | None = None


class MemorySearchRequest(BaseModel):
    """记忆语义检索入参：query 必填，topK 控制在 1~20。"""

    userId: int
    query: str = Field(min_length=1, max_length=500)
    topK: int = Field(default=5, ge=1, le=20)


class ForgetPreviewRequest(BaseModel):
    """自然语言 forget 预览入参：只召回候选，不执行删除。"""

    userId: int
    query: str = Field(min_length=1, max_length=500)


class ForgetRequest(BaseModel):
    """确认 forget 入参：按记忆 id 软删除，删除后保留历史版本。"""

    userId: int
    memoryId: int


@router.get("/conversations")
async def list_conversations(
        user_id: int = Query(alias="userId"),
        limit: int = Query(default=50, ge=1, le=100),
        _: None = Depends(require_internal_token),
) -> dict:
    """列出未删除会话，按最近活跃时间倒序；返回 {"conversations": [...]}。"""
    async with SessionLocal() as session:
        conversations = await ConversationRepository.list(session, user_id, limit)
    return {"conversations": [_conversation_dict(item) for item in conversations]}


@router.post("/conversations")
async def create_conversation(
        body: ConversationCreateRequest,
        _: None = Depends(require_internal_token),
) -> dict:
    """新建空会话并立即提交，前端可先拿 id 再发消息。"""
    async with SessionLocal() as session:
        conversation = await ConversationRepository.create(
            session, body.userId, body.title or "新对话",
        )
    return _conversation_dict(conversation)


@router.get("/conversations/{conversation_id}/messages")
async def list_messages(
        conversation_id: str,
        user_id: int = Query(alias="userId"),
        before_seq: int | None = Query(default=None, ge=1),
        limit: int = Query(default=50, ge=1, le=200),
        _: None = Depends(require_internal_token),
) -> dict:
    """按 seq 向前翻页拉取消息，返回会话信息与按 seq 升序的消息列表。

    会话不存在、已软删除或不属于该用户统一 404，不暴露他人会话是否存在。
    """
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(
            session, user_id, conversation_id,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        messages = await MessageRepository.page(
            session, user_id, conversation_id, before_seq, limit,
        )
    return {
        "conversation": _conversation_dict(conversation),
        "messages": [_message_dict(item) for item in messages],
    }


@router.patch("/conversations/{conversation_id}")
async def rename_conversation(
        conversation_id: str,
        body: ConversationRenameRequest,
        user_id: int = Query(alias="userId"),
        _: None = Depends(require_internal_token),
) -> dict:
    """修改会话标题；会话不存在或不属于该用户时 404。"""
    try:
        async with SessionLocal() as session:
            conversation = await ConversationRepository.rename(
                session, user_id, conversation_id, body.title,
            )
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="会话不存在") from exc
    return _conversation_dict(conversation)


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
        conversation_id: str,
        user_id: int = Query(alias="userId"),
        _: None = Depends(require_internal_token),
) -> dict:
    """软删除会话，并投递“归档成功后清理”的任务。

    接口先写 deleted_at 并释放生成锁，让会话立刻从列表消失；归档任务带
    purge_after_archive=true，worker 只有在归档成功后才删除消息、摘要、任务与会话主记录，
    归档文件和长期记忆保留。
    """
    try:
        async with SessionLocal() as session:
            await ConversationRepository.soft_delete(
                session, user_id, conversation_id,
            )
            await JobRepository.enqueue(
                session,
                "archive_conversation",
                user_id,
                conversation_id,
                {PURGE_AFTER_ARCHIVE_KEY: True},
            )
            await session.commit()
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="会话不存在") from exc
    return {"ok": True}


@router.post("/conversations/{conversation_id}/archive")
async def archive_conversation(
        conversation_id: str,
        body: ArchiveRequest | None = None,
        user_id: int | None = Query(default=None, alias="userId"),
        _: None = Depends(require_internal_token),
) -> dict:
    """手动触发会话归档：只入队空 payload 的归档任务，归档但不清理数据库。

    userId 优先取 body，其次取 query，两者都没有时返回 422；返回 jobId 供调用方轮询。
    """
    target_user = body.userId if body is not None and body.userId is not None else user_id
    if target_user is None:
        raise HTTPException(status_code=422, detail="缺少 userId")
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(
            session, target_user, conversation_id,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        job = await JobRepository.enqueue(
            session,
            "archive_conversation",
            target_user,
            conversation_id,
            {},
        )
        await session.commit()
    return {"ok": True, "jobId": job.id}


@router.get("/conversations/{conversation_id}/archive")
async def get_archive(
        conversation_id: str,
        user_id: int = Query(alias="userId"),
        _: None = Depends(require_internal_token),
) -> dict:
    """返回该会话最新一次归档快照的元数据；没有归档记录时 404。"""
    async with SessionLocal() as session:
        row = await session.scalar(
            select(AgentArchive)
            .where(
                AgentArchive.conversation_id == conversation_id,
                AgentArchive.user_id == user_id,
            )
            .order_by(AgentArchive.snapshot_version.desc())
            .limit(1)
        )
    if row is None:
        raise HTTPException(status_code=404, detail="归档不存在")
    return _archive_dict(row)


@router.get("/memories")
async def list_memories(
        user_id: int = Query(alias="userId"),
        limit: int = Query(default=100, ge=1, le=200),
        _: None = Depends(require_internal_token),
) -> dict:
    """列出用户 active 状态的长期记忆，最近更新的在前。"""
    async with SessionLocal() as session:
        memories = await MemoryRepository.list_active(session, user_id, limit)
    return {"memories": [_memory_dict(item) for item in memories]}


@router.delete("/memories/{memory_id}")
async def delete_memory(
        memory_id: int,
        user_id: int = Query(alias="userId"),
        _: None = Depends(require_internal_token),
) -> dict:
    """删除一条长期记忆（置为 deleted，保留历史版本）；不属于该用户或已删除时 404。"""
    async with SessionLocal() as session:
        deleted = await MemoryRepository.delete(session, user_id, memory_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="记忆不存在")
        await session.commit()
    return {"ok": True}


@router.post("/memory/search")
async def search_memory(
        body: MemorySearchRequest,
        _: None = Depends(require_internal_token),
) -> dict:
    """按自然语言检索长期记忆，返回 {"memories": [...]}，按综合得分倒序。

    track_access=False：这是候选召回而非聊天注入，不能污染访问频率排序。
    空白 query 没有语义，直接返回空列表，省掉一次向量化。
    """
    query = body.query.strip()
    if not query:
        return {"memories": []}
    # 向量化是 CPU 密集调用，放线程池执行，避免阻塞事件循环上的其他内部请求
    query_vector = (await asyncio.to_thread(
        _embedder.embed_query, [query],
    ))[0]
    async with SessionLocal() as session:
        memories = await MemoryRepository.search(
            session,
            body.userId,
            query_vector,
            top_k=body.topK,
            track_access=False,
        )
    return {"memories": [_memory_search_dict(row) for row in memories]}


@router.get("/memory/keys")
async def list_memory_keys(
        user_id: int = Query(alias="userId"),
        limit: int = Query(default=200, ge=1, le=500),
        _: None = Depends(require_internal_token),
) -> dict:
    """返回紧凑的 active 记忆身份列表，供抽取提示词展示已有 key。"""
    async with SessionLocal() as session:
        keys = await MemoryRepository.list_keys(session, user_id, limit)
    return {"keys": [
        {
            "canonicalKey": item["canonical_key"],
            "key": item["memory_key"],
            "type": item["memory_type"],
        }
        for item in keys
    ]}


@router.post("/memory/forget-preview")
async def forget_preview(
        body: ForgetPreviewRequest,
        _: None = Depends(require_internal_token),
) -> dict:
    """根据自然语言描述召回待忘记忆候选，只返回候选与策略，不执行删除。"""
    async with SessionLocal() as session:
        resolution = await resolve_forget_candidates(
            session, body.userId, body.query,
        )
    return resolution.to_dict()


@router.post("/memory/forget")
async def forget(
        body: ForgetRequest,
        _: None = Depends(require_internal_token),
) -> dict:
    """确认遗忘：按记忆 id 软删除，保留历史版本供审计。"""
    async with SessionLocal() as session:
        deleted = await MemoryRepository.delete(session, body.userId, body.memoryId)
        if not deleted:
            raise HTTPException(status_code=404, detail="记忆不存在")
        await session.commit()
    return {"ok": True}


def _conversation_dict(conversation: Any) -> dict:
    """会话 ORM 对象转前端使用的驼峰字段（与旧 app/main.py 一致）。"""
    return {
        "id": conversation.id,
        "title": conversation.title,
        "status": conversation.status,
        "messageCount": conversation.message_count,
        "lastMessageAt": _iso(conversation.last_message_at),
        "createdAt": _iso(conversation.created_at),
    }


def _message_dict(message: Any) -> dict:
    """消息 ORM 对象转前端结构，工具步骤原样返回。"""
    return {
        "id": message.id,
        "seq": message.seq,
        "role": message.role,
        "content": message.content,
        "status": message.status,
        "steps": message.steps_json or [],
        "createdAt": _iso(message.created_at),
    }


def _memory_dict(memory: Any) -> dict:
    """长期记忆 ORM 对象转前端结构（含召回统计字段）。"""
    return {
        "id": memory.id,
        "type": memory.memory_type,
        "key": memory.memory_key,
        "canonicalKey": memory.canonical_key or memory.memory_key,
        "canonicalSource": memory.canonical_source,
        "value": memory.value,
        "confidence": float(memory.confidence),
        "validFrom": _iso(memory.valid_from),
        "expiresAt": _iso(memory.expires_at),
        "lastAccessedAt": _iso(memory.last_accessed_at),
        "accessCount": memory.access_count or 0,
        "sourceConversationId": memory.source_conversation_id,
    }


def _memory_search_dict(row: dict[str, Any]) -> dict:
    """检索结果转前端驼峰结构；不含访问统计，因为召回不更新访问频率。"""
    return {
        "id": row["id"],
        "type": row["memory_type"],
        "key": row["memory_key"],
        "canonicalKey": row.get("canonical_key") or row["memory_key"],
        "value": row["value"],
        "confidence": row["confidence"],
        "validFrom": row["valid_from"],
        "expiresAt": row.get("expires_at"),
        "distance": row.get("distance"),
        "score": row.get("score"),
    }


def _archive_dict(row: AgentArchive) -> dict:
    """归档记录 ORM 对象转前端结构，只暴露清单字段。"""
    return {
        "id": row.id,
        "conversationId": row.conversation_id,
        "snapshotVersion": row.snapshot_version,
        "objectKey": row.object_key,
        "manifestKey": row.manifest_key,
        "format": row.format,
        "schemaVersion": row.schema_version,
        "messageFromSeq": row.message_from_seq,
        "messageToSeq": row.message_to_seq,
        "messageCount": row.message_count,
        "sizeBytes": row.size_bytes,
        "checksumSha256": row.checksum_sha256,
        "status": row.status,
        "archivedAt": _iso(row.archived_at),
        "expiresAt": _iso(row.expires_at),
    }


def _iso(value: Any) -> str | None:
    """时间统一输出为 UTC ISO8601（Z 结尾）；库里是 naive 时间时按 UTC 解释。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
