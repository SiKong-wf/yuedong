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

from .agent import AgentError
from .chat_service import (
    DuplicateRequest,
    chat_events,
    prepare_chat,
    run_chat,
)
from .config import settings
from .db import SessionLocal
from .memory.jobs import worker_loop
from .memory.memory_repository import MemoryRepository
from .memory.repository import (
    ConversationBusy,
    ConversationNotFound,
    ConversationRepository,
    MessageRepository,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="悦动 AI 运动教练", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    client_message_id: str | None = Field(default=None, max_length=36)


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)


_worker_task: asyncio.Task | None = None


@app.on_event("startup")
async def startup() -> None:
    global _worker_task
    logger.info("Agent 使用 MCP 工具服务：%s", settings.mcp_url)
    logger.info("Agent 会话库：%s:%s/%s", settings.postgres_host, settings.postgres_port, settings.postgres_database)
    _worker_task = asyncio.create_task(worker_loop())


@app.on_event("shutdown")
async def shutdown() -> None:
    if _worker_task is not None:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass


@app.get("/agent/health")
def health() -> dict:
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
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        conversations = await ConversationRepository.list(session, user_id, limit)
    return {"conversations": [_conversation_dict(item) for item in conversations]}


@app.post("/agent/conversations")
async def create_conversation(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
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
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        memories = await MemoryRepository.list_active(session, user_id, limit)
    return {"memories": [_memory_dict(item) for item in memories]}


@app.delete("/agent/memories/{memory_id}")
async def delete_memory(
        memory_id: int,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    user_id = _require_user(x_user_id)
    async with SessionLocal() as session:
        deleted = await MemoryRepository.delete(session, user_id, memory_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="记忆不存在")
        await session.commit()
    return {"ok": True}


@app.delete("/agent/conversations/{conversation_id}")
async def delete_conversation(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    user_id = _require_user(x_user_id)
    try:
        async with SessionLocal() as session:
            await ConversationRepository.soft_delete(session, user_id, conversation_id)
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="会话不存在") from exc
    return {"ok": True}


def _sse(event: dict) -> str:
    payload = json.dumps(event["data"], ensure_ascii=False)
    return f"event: {event['event']}\ndata: {payload}\n\n"


@app.post("/agent/chat/stream")
async def chat_stream(
        request: ChatRequest,
        authorization: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> StreamingResponse:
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

    async def events() -> AsyncIterator[str]:
        async for event in chat_events(prepared, token):
            yield _sse(event)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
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
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少登录 token")
    return authorization[7:]


def _require_user(x_user_id: str | None) -> int:
    if not x_user_id:
        raise HTTPException(status_code=401, detail="缺少用户身份，请通过网关访问")
    try:
        return int(x_user_id)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="用户身份无效") from exc


def _conversation_dict(conversation: Any) -> dict:
    return {
        "id": conversation.id,
        "title": conversation.title,
        "status": conversation.status,
        "messageCount": conversation.message_count,
        "lastMessageAt": _iso(conversation.last_message_at),
        "createdAt": _iso(conversation.created_at),
    }


def _message_dict(message: Any) -> dict:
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
    return {
        "id": memory.id,
        "type": memory.memory_type,
        "key": memory.memory_key,
        "value": memory.value,
        "confidence": float(memory.confidence),
        "validFrom": _iso(memory.valid_from),
        "sourceConversationId": memory.source_conversation_id,
    }


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
