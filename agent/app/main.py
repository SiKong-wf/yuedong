"""AI 教练 HTTP 入口（FastAPI 应用）。

在架构中的角色：唯一对外暴露的 Agent 服务，负责会话/消息/长期记忆/归档等 REST 接口，
以及 `/agent/chat` 与 `/agent/chat/stream` 两个对话入口。本模块只做参数校验、身份校验、
响应序列化和后台任务投递，真正的 LLM 编排在 chat_service，存储访问在 memory 包下的
repository。

身份信任边界：登录 token 由调用方以 `Authorization: Bearer` 传入并透传给 MCP 工具；
用户身份取自网关鉴权后注入的 `X-User-Id` 请求头，Agent 不自行解析 JWT，未经过网关的
请求必须被 401 拒绝。

被谁调用：前端经网关访问 /agent/**；模块级 app 由 uvicorn 加载。
依赖：chat_service、memory.repository、memory.memory_repository、memory.job_repository、
memory.jobs、db.SessionLocal。
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import timezone
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from .agent import AgentError
from .chat_errors import (
    ConversationBusy,
    ConversationNotFound,
    DuplicateRequest,
    LeaseLost,
)
from .chat_service import (
    chat_events,
    prepare_chat,
    run_chat,
)
from .config import settings
from .db import SessionLocal
from .memory.cleanup import PURGE_AFTER_ARCHIVE_KEY
from .memory.forget import resolve_forget_candidates
from .memory.job_repository import JobRepository
from .memory.jobs import worker_loop
from .memory.memory_repository import MemoryRepository
from .memory.models import AgentArchive
from .memory.repository import (
    ConversationRepository,
    MessageRepository,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="悦动 AI 运动教练", version="0.2.0")
# 仅放行本地前端开发端口；生产应通过网关同源代理，不依赖 CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    """对话请求体：message 必填，conversation_id 为空时新建会话。"""

    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    # 客户端生成的幂等键，同一会话内重复提交会返回 409
    client_message_id: str | None = Field(default=None, max_length=36)


class RenameRequest(BaseModel):
    """重命名会话的请求体。"""

    title: str = Field(min_length=1, max_length=100)


class ForgetPreviewRequest(BaseModel):
    """自然语言 forget 预览请求体。"""

    query: str = Field(min_length=1, max_length=500)


# 进程内唯一的记忆任务 worker，跟应用生命周期绑定，避免多实例重复消费
_worker_task: asyncio.Task | None = None


@app.on_event("startup")
async def startup() -> None:
    """启动后台记忆任务 worker；数据库连接按需创建，不在这里预热。"""
    global _worker_task
    logger.info("Agent 使用 MCP 工具服务：%s", settings.mcp_url)
    logger.info("Agent 会话库：%s:%s/%s", settings.postgres_host, settings.postgres_port, settings.postgres_database)
    _worker_task = asyncio.create_task(worker_loop())


@app.on_event("shutdown")
async def shutdown() -> None:
    """停止 worker 并等待其退出，保证关闭时不遗留半完成的任务。"""
    if _worker_task is not None:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass


@app.get("/agent/health")
def health() -> dict:
    """健康检查：返回模型、LLM 是否已配置、MCP 工具地址和数据库名。"""
    return {
        "status": "UP",
        "model": settings.deepseek_model,
        "llm_configured": bool(settings.deepseek_api_key),
        "tools_source": settings.mcp_url,
        "database": f"postgresql/{settings.postgres_database}",
    }


@app.get("/agent/conversations")
async def list_conversations(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    """GET /agent/conversations：按最近活跃时间倒序列出当前用户未删除的会话。

    鉴权：X-User-Id（由网关注入）。返回 {"conversations": [...]}。
    """
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        conversations = await ConversationRepository.list(session, user_id, limit)
    return {"conversations": [_conversation_dict(item) for item in conversations]}


@app.post("/agent/conversations")
async def create_conversation(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """POST /agent/conversations：新建空会话，返回会话对象。

    鉴权：X-User-Id。创建即提交，前端可先拿 id 再发消息。
    """
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        conversation = await ConversationRepository.create(session, user_id)
    return _conversation_dict(conversation)


@app.get("/agent/conversations/{conversation_id}/messages")
async def list_messages(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        before_seq: int | None = Query(default=None, ge=1),
        limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """GET /agent/conversations/{id}/messages：按 seq 向前翻页拉取历史消息。

    鉴权：X-User-Id，且会话必须属于该用户，否则 404。返回会话信息与消息列表。
    """
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(session, user_id, conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        messages = await MessageRepository.page(
            session,
            user_id,
            conversation_id,
            before_seq,
            limit,
        )
    return {
        "conversation": _conversation_dict(conversation),
        "messages": [_message_dict(item) for item in messages],
    }


@app.patch("/agent/conversations/{conversation_id}")
async def rename_conversation(
        conversation_id: str,
        request: RenameRequest,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """PATCH /agent/conversations/{id}：修改会话标题。

    鉴权：X-User-Id；会话不存在或不属于该用户时 404。
    """
    user_id = _require_user(x_user_id)
    try:
        async with SessionLocal() as session:
            conversation = await ConversationRepository.rename(
                session,
                user_id,
                conversation_id,
                request.title,
            )
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="会话不存在") from exc
    return _conversation_dict(conversation)


@app.get("/agent/memories")
async def list_memories(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    """GET /agent/memories：列出当前用户的长期记忆（仅 active 状态）。

    鉴权：X-User-Id。返回 {"memories": [...]}，按更新时间倒序。
    """
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        memories = await MemoryRepository.list_active(session, user_id, limit)
    return {"memories": [_memory_dict(item) for item in memories]}


@app.post("/agent/memories/forget-preview")
async def forget_preview(
        request: ForgetPreviewRequest,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """POST /agent/memories/forget-preview：根据自然语言描述召回待忘记忆候选。

    鉴权：X-User-Id。只返回候选和匹配策略，不执行删除；用户确认后再调用
    DELETE /agent/memories/{id}。
    """
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        resolution = await resolve_forget_candidates(session, user_id, request.query)
    return resolution.to_dict()


@app.delete("/agent/memories/{memory_id}")
async def delete_memory(
        memory_id: int,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """DELETE /agent/memories/{id}：删除一条长期记忆（置为 deleted，保留历史版本）。

    鉴权：X-User-Id；记忆不属于该用户或已删除时 404。
    """
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        deleted = await MemoryRepository.delete(session, user_id, memory_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="记忆不存在")
        await session.commit()
    return {"ok": True}


@app.post("/agent/conversations/{conversation_id}/archive")
async def archive_conversation(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """POST /agent/conversations/{id}/archive：手动触发会话归档。

    鉴权：X-User-Id；只投递 archive_conversation 任务，实际打包由 worker 异步完成，
    返回 jobId 供前端轮询。
    """
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(session, user_id, conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        job = await JobRepository.enqueue(
            session,
            "archive_conversation",
            user_id,
            conversation_id,
            {},
        )
        await session.commit()
    return {"ok": True, "jobId": job.id}


@app.get("/agent/conversations/{conversation_id}/archive")
async def get_archive(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """GET /agent/conversations/{id}/archive：返回最新一次归档快照的元数据。

    鉴权：X-User-Id；没有归档记录时 404。只返回清单信息，不返回归档文件内容。
    """
    user_id = _require_user(x_user_id)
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


@app.delete("/agent/conversations/{conversation_id}")
async def delete_conversation(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """DELETE /agent/conversations/{id}：软删除会话，归档成功后清理正文。

    鉴权：X-User-Id。接口先写 deleted_at 并释放生成锁，让会话立刻从列表消失；
    随后投递带 `purge_after_archive=true` 的归档任务。worker 只有在归档成功后才删除
    消息、摘要、会话内任务、抽取审计和会话主记录；归档文件和长期记忆保留。

    空闲归档、手动归档不会带这个标记，因此只归档、不清理数据库。
    """
    user_id = _require_user(x_user_id)
    try:
        async with SessionLocal() as session:
            await ConversationRepository.soft_delete(session, user_id, conversation_id)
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


def _sse(event: dict) -> str:
    """把内部事件字典编码为 SSE 帧（event + 单行 JSON data）。"""
    payload = json.dumps(event["data"], ensure_ascii=False)
    return f"event: {event['event']}\ndata: {payload}\n\n"


@app.post("/agent/chat/stream")
async def chat_stream(
        request: ChatRequest,
        authorization: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> StreamingResponse:
    """POST /agent/chat/stream：SSE 流式对话。

    鉴权：Bearer token（透传给 MCP 工具）+ 网关 X-User-Id（确定记忆归属）。
    前置校验（会话归属、并发锁、幂等）在 prepare_chat 里同步完成，冲突直接返回
    404/409；成功后才开始流式输出，事件顺序为 start -> delta/tool* -> done|error。
    """
    token = _require_token(authorization)
    user_id = _require_user(x_user_id)
    try:
        prepared = await prepare_chat(
            user_id,
            request.message,
            request.conversation_id,
            request.client_message_id,
        )
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="会话不存在") from exc
    except ConversationBusy as exc:
        raise HTTPException(status_code=409, detail="该会话正在生成回复，请稍后再试") from exc
    except DuplicateRequest as exc:
        raise HTTPException(status_code=409, detail="重复的消息请求") from exc
    except LeaseLost as exc:
        raise HTTPException(status_code=409, detail="会话生成租约已失效，请重试") from exc

    async def events() -> AsyncIterator[str]:
        """把 chat_events 产生的事件逐个编码为 SSE 帧。"""
        async for event in chat_events(prepared, token):
            yield _sse(event)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # 关掉反向代理缓冲，保证前端能立刻看到增量 token
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/agent/chat")
async def chat(
        request: ChatRequest,
        authorization: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """POST /agent/chat：非流式对话，内部等待流结束并返回完整回答与工具步骤。

    鉴权同流式接口；并发/幂等冲突返回 409，LLM 或 MCP 不可用返回 503。
    """
    token = _require_token(authorization)
    user_id = _require_user(x_user_id)
    try:
        return await run_chat(
            user_id,
            request.message,
            token,
            request.conversation_id,
            request.client_message_id,
        )
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="会话不存在") from exc
    except (ConversationBusy, DuplicateRequest) as exc:
        raise HTTPException(status_code=409, detail=str(exc) or "请求冲突") from exc
    except AgentError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Agent 调用失败")
        raise HTTPException(status_code=500, detail=f"Agent 调用失败：{exc}") from exc


def _require_token(authorization: str | None) -> str:
    """校验 Authorization 头并取出 Bearer token，缺失或格式错误时 401。"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少登录 token")
    return authorization[7:]


def _require_user(x_user_id: str | None) -> int:
    """取出网关注入的用户 ID。

    这里直接信任 X-User-Id 头：该头只能由网关在校验 JWT 后写入，Agent 服务不应被
    公网直连；缺少该头说明请求绕过了网关，按未认证处理（401）。
    """
    if not x_user_id:
        raise HTTPException(status_code=401, detail="缺少用户身份，请通过网关访问")
    try:
        return int(x_user_id)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="用户身份无效") from exc


def _conversation_dict(conversation: Any) -> dict:
    """会话 ORM 对象转前端使用的驼峰字段。"""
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
