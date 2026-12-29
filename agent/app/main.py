"""悦动新一代 AI 运动教练 HTTP / SSE 入口（无状态 FastAPI，端口 8090，MySQL 8 + Redis 7）。

对外接口统一以 /agent 为前缀，由网关 yuedong-gateway 验签后透传 X-User-Id / X-User-Role / Bearer Token：
- GET  /agent/health                         健康检查（draining=True 或 MySQL 不可用时返 503）
- GET  /agent/pulse                          零 Token 开场脉搏（3s Redis 防连点缓存，支持 ?force=1 绕过）
- POST /agent/chat/stream                    真流式 SSE 对话
- POST /agent/chat                           非流式对话
- POST /agent/actions/{ticket_id}/confirm    确认/取消 L2 Action Ticket 卡片
- GET/POST /agent/conversations              会话列表 / 新建会话（支持 incognito 无痕模式）
- GET/PATCH/DELETE /agent/conversations/{id} 历史消息 / 重命名与切换无痕 / 删除会话
- GET/PUT /agent/workspace/health            读取与编辑健康档案（coach_health）
- POST /agent/workspace/health/proposals/{id} 接受或忽略后台检出的健康提案
- GET/PUT /agent/workspace/plan              读取（含本周对账进度）与编辑周课表（coach_plan）
- GET/PATCH/DELETE /agent/workspace/notes    管理教练手记（活跃 + 已淡出，置顶/恢复/删除）
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .actions.ticket_store import (
    confirm_or_cancel_ticket,
    hydrate_messages_action_cards,
    list_pending_tickets,
)
from .auth import UserIdentity, require_identity
from .config import settings
from .db.engine import close_db, init_db, ping_db
from .db.redis_client import close_redis, init_redis, ping_redis
from .engine.compactor import compact_conversation
from .engine.orchestrator import CoachError, close_llm_client, run_coach_chat, stream_coach_chat
from .engine.pulse import build_coach_pulse
from .gateway_client import GatewayError, gateway_client
from .rag.embedder import aclose_embedder_clients
from .rag.reranker import aclose_reranker_clients
from .runtime import runtime_state
from .tools.tool_store import (
    get_tool_entry,
    list_registered_tools,
    render_deferred_catalog,
    set_tool_enabled,
    sync_builtin_tools,
    upsert_tool_entry,
)
from .workspace.conv_store import (
    create_conversation,
    delete_conversation,
    get_conversation,
    list_conversations,
    list_messages,
    rename_conversation,
    set_incognito,
    set_message_feedback,
)
from .workspace.health_store import list_proposals, read_health, resolve_proposal, save_health
from .workspace.lifecycle import lifecycle_worker_loop
from .workspace.memory_store import (
    delete_note_permanently,
    list_notes,
    read_index,
    restore_note,
    retire_note,
    save_note,
    toggle_pin,
)
from .workspace.plan_store import fetch_plan_records, read_plan, reconcile_plan_with_records, save_plan
from .workspace.sandbox import ConversationBusyError, SandboxViolation, conversation_generation_guard

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    runtime_state.reset()
    await init_db()
    await sync_builtin_tools()
    await init_redis()
    worker_task: asyncio.Task | None = None
    if settings.memory_worker_enabled:
        worker_task = asyncio.create_task(lifecycle_worker_loop())
    try:
        yield
    finally:
        runtime_state.begin_drain()
        if worker_task is not None:
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass
        await runtime_state.wait_for_streams(settings.shutdown_stream_drain_timeout_seconds)
        await close_llm_client()
        await aclose_embedder_clients()
        await aclose_reranker_clients()
        await gateway_client.close()
        await close_redis()
        await close_db()


app = FastAPI(title="悦动 AI 运动教练 v2", version="2.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2500)
    conversation_id: str | None = None
    incognito: bool = False
    client_message_id: str | None = Field(default=None, max_length=48)


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=60)
    incognito: bool = False


class ConversationPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=60)
    incognito: bool | None = None


class ActionConfirmRequest(BaseModel):
    confirm: bool = True


class MessageFeedbackRequest(BaseModel):
    rating: str | None = Field(default=None, description="up | down，传 null 表示取消反馈")


class HealthSaveRequest(BaseModel):
    basicInfo: str = ""
    equipment: list[str] = Field(default_factory=list)
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    forbiddenActions: list[str] = Field(default_factory=list)
    safeAlternatives: list[str] = Field(default_factory=list)


class ProposalDecisionRequest(BaseModel):
    accept: bool = True


class PlanSaveRequest(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    goal: str = ""
    weekOf: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    notes: str = ""


class NotePatchRequest(BaseModel):
    pinned: bool | None = None
    action: str | None = Field(default=None, description="retire | restore")
    title: str | None = None
    body: str | None = None
    hook: str | None = None
    why: str | None = None
    howToApply: str | None = None


class ToolRegistryUpsertRequest(BaseModel):
    shortDesc: str = Field(min_length=1, max_length=160)
    fullSchema: dict[str, Any]
    category: str = Field(default="custom", max_length=32)
    mountMode: str = Field(default="deferred", description="eager | deferred")
    roleScope: str = Field(default="all", description="all | admin")
    allowIncognito: bool = True
    readOnly: bool = False
    enabled: bool = True
    sortOrder: int = 100


class ToolToggleRequest(BaseModel):
    enabled: bool


# ---------------------------------------------------------------------------
# 基础健康检查与开场脉搏
# ---------------------------------------------------------------------------


@app.get("/agent/health")
async def health() -> JSONResponse:
    if runtime_state.draining:
        return JSONResponse(
            status_code=503,
            content={
                "status": "DRAINING",
                "version": "2.1.0",
                "active_streams": runtime_state.active_streams,
                "storage": "mysql+redis",
            },
        )

    db_ok, redis_ok, gw_ok = await asyncio.gather(
        ping_db(),
        ping_redis(),
        gateway_client.ping(),
    )
    payload = {
        "status": "UP" if db_ok else "DOWN",
        "version": "2.1.0",
        "model": settings.deepseek_model,
        "llm_configured": bool(settings.deepseek_api_key),
        "mysql": "UP" if db_ok else "DOWN",
        "redis": "UP" if redis_ok else "DEGRADED",
        "gateway": "UP" if gw_ok else "DEGRADED",
        "storage": "mysql+redis",
        "active_streams": runtime_state.active_streams,
    }
    return JSONResponse(status_code=200 if db_ok else 503, content=payload)


@app.get("/agent/pulse")
async def pulse(
    force: bool = Query(default=False, description="传 1/true 绕过 3s 防连点缓存"),
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    return await build_coach_pulse(identity, force=force)


# ---------------------------------------------------------------------------
# 流式 / 非流式对话与 Action Ticket 确认
# ---------------------------------------------------------------------------


def _encode_sse(event: dict[str, Any]) -> str:
    payload = json.dumps(event["data"], ensure_ascii=False)
    return f"event: {event['event']}\ndata: {payload}\n\n"


@app.post("/agent/chat/stream")
async def chat_stream(
    request: ChatRequest,
    identity: UserIdentity = Depends(require_identity),
) -> StreamingResponse:
    if request.conversation_id:
        try:
            conv = await get_conversation(identity.user_id, request.conversation_id)
        except SandboxViolation as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")

    async def event_stream() -> AsyncIterator[str]:
        async with runtime_state.track_stream():
            try:
                async for event in stream_coach_chat(
                    identity,
                    request.message,
                    conversation_id=request.conversation_id,
                    incognito=request.incognito,
                    client_message_id=request.client_message_id,
                ):
                    yield _encode_sse(event)
            except ConversationBusyError as exc:
                yield _encode_sse({"event": "error", "data": {"message": str(exc), "code": "CONVERSATION_BUSY"}})
            except CoachError as exc:
                yield _encode_sse({"event": "error", "data": {"message": str(exc)}})

    return StreamingResponse(
        event_stream(),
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
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    async with runtime_state.track_stream():
        try:
            return await run_coach_chat(
                identity,
                request.message,
                conversation_id=request.conversation_id,
                incognito=request.incognito,
                client_message_id=request.client_message_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConversationBusyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SandboxViolation as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except CoachError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/agent/actions/{ticket_id}/confirm")
async def confirm_action(
    ticket_id: str,
    request: ActionConfirmRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    try:
        card = await confirm_or_cancel_ticket(identity, ticket_id, confirm=request.confirm)
        return {"ok": True, "card": card}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (GatewayError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/agent/actions/pending")
async def pending_actions(identity: UserIdentity = Depends(require_identity)) -> dict[str, Any]:
    return {"cards": await list_pending_tickets(identity.user_id)}


# ---------------------------------------------------------------------------
# 会话管理
# ---------------------------------------------------------------------------


@app.get("/agent/conversations")
async def api_list_conversations(
    limit: int = Query(default=50, ge=1, le=100),
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    return {"conversations": await list_conversations(identity.user_id, limit=limit)}


@app.post("/agent/conversations")
async def api_create_conversation(
    request: ConversationCreateRequest | None = None,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    req = request or ConversationCreateRequest()
    return await create_conversation(
        identity.user_id,
        title=req.title or "新对话",
        incognito=req.incognito,
    )


@app.get("/agent/conversations/{conversation_id}/messages")
async def api_list_messages(
    conversation_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    try:
        conv = await get_conversation(identity.user_id, conversation_id)
    except SandboxViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if conv is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    raw_messages = await list_messages(
        identity.user_id,
        conversation_id,
        limit=limit,
        include_extra=True,
    )
    messages = await hydrate_messages_action_cards(identity.user_id, raw_messages)
    return {
        "conversation": conv,
        "messages": messages,
    }


@app.post("/agent/conversations/{conversation_id}/messages/{seq}/feedback")
async def api_set_message_feedback(
    conversation_id: str,
    seq: int,
    request: MessageFeedbackRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    """给某条 AI 回复点赞或踩；再次点击同一按钮即取消。"""
    try:
        feedback = await set_message_feedback(
            identity.user_id,
            conversation_id,
            seq,
            request.rating,
        )
    except SandboxViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "feedback": feedback}


@app.patch("/agent/conversations/{conversation_id}")
async def api_patch_conversation(
    conversation_id: str,
    request: ConversationPatchRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    try:
        conv = await get_conversation(identity.user_id, conversation_id)
    except SandboxViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if conv is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    if request.title is not None:
        conv = await rename_conversation(identity.user_id, conversation_id, request.title) or conv
    if request.incognito is not None:
        conv = await set_incognito(identity.user_id, conversation_id, request.incognito) or conv
    return conv


@app.post("/agent/conversations/{conversation_id}/compact")
async def api_compact_conversation(
    conversation_id: str,
    keep_recent: int = Query(default=4, ge=0, le=20),
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    """手动触发会话上下文压缩（/compact HTTP 版），保护长对话 Prefix KV Cache。"""
    try:
        conv = await get_conversation(identity.user_id, conversation_id)
    except SandboxViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if conv is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    try:
        async with conversation_generation_guard(identity.user_id, conversation_id):
            result = await compact_conversation(
                identity.user_id,
                conversation_id,
                keep_recent=keep_recent,
            )
    except ConversationBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, **result}


@app.delete("/agent/conversations/{conversation_id}")
async def api_delete_conversation(
    conversation_id: str,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    try:
        deleted = await delete_conversation(identity.user_id, conversation_id)
    except SandboxViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


# ---------------------------------------------------------------------------
# 透明教练档案夹管理（健康红线 / 本周课表 / 教练手记）
# ---------------------------------------------------------------------------


@app.get("/agent/workspace/health")
async def api_get_health(identity: UserIdentity = Depends(require_identity)) -> dict[str, Any]:
    profile, proposals = await asyncio.gather(
        read_health(identity.user_id),
        list_proposals(identity.user_id, only_pending=True),
    )
    return {"health": profile.to_dict(), "proposals": proposals}


@app.put("/agent/workspace/health")
async def api_save_health(
    request: HealthSaveRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    profile = await save_health(
        identity.user_id,
        basic_info=request.basicInfo,
        equipment=request.equipment,
        conditions=request.conditions,
        forbidden_actions=request.forbiddenActions,
        safe_alternatives=request.safeAlternatives,
    )
    return {"health": profile.to_dict()}


@app.post("/agent/workspace/health/proposals/{proposal_id}")
async def api_decide_health_proposal(
    proposal_id: str,
    request: ProposalDecisionRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    row = await resolve_proposal(identity.user_id, proposal_id, accept=request.accept)
    if row is None:
        raise HTTPException(status_code=404, detail="提案不存在或已处理")
    return {"ok": True, "proposal": row, "health": (await read_health(identity.user_id)).to_dict()}


@app.get("/agent/workspace/plan")
async def api_get_plan(identity: UserIdentity = Depends(require_identity)) -> dict[str, Any]:
    plan = await read_plan(identity.user_id)
    records: list[dict[str, Any]] = []
    try:
        page = await fetch_plan_records(gateway_client, identity.token, plan, datetime.now())
        if isinstance(page, dict) and isinstance(page.get("list"), list):
            records = page["list"]
    except GatewayError:
        pass
    progress = reconcile_plan_with_records(plan, records)
    return {"plan": plan.to_dict(), "progress": progress}


@app.put("/agent/workspace/plan")
async def api_save_plan(
    request: PlanSaveRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    plan = await save_plan(
        identity.user_id,
        title=request.title,
        goal=request.goal,
        week_of=request.weekOf,
        items=request.items,
        notes=request.notes,
    )
    return {"plan": plan.to_dict()}


@app.get("/agent/workspace/notes")
async def api_list_notes(
    include_retired: bool = Query(default=True),
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    all_notes = await list_notes(identity.user_id, include_retired=include_retired)
    active = [n.to_dict() for n in all_notes if n.status == "active"]
    retired = [n.to_dict() for n in all_notes if n.status == "retired"]
    return {
        "indexMarkdown": await read_index(identity.user_id),
        "active": active,
        "retired": retired,
    }


@app.patch("/agent/workspace/notes/{slug}")
async def api_patch_note(
    slug: str,
    request: NotePatchRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    try:
        if request.action == "retire":
            ok = await retire_note(
                identity.user_id,
                slug,
                record_rejection=True,
                reason="user_undo_or_retire",
            )
            if not ok:
                raise HTTPException(status_code=404, detail="活跃手记不存在")
            return {"ok": True, "status": "retired"}
        if request.action == "restore":
            ok = await restore_note(identity.user_id, slug)
            if not ok:
                raise HTTPException(status_code=404, detail="已淡出手记不存在")
            return {"ok": True, "status": "active"}
        if request.pinned is not None:
            updated = await toggle_pin(identity.user_id, slug, request.pinned)
            if updated is None:
                raise HTTPException(status_code=404, detail="手记不存在")
            return {"ok": True, "note": updated.to_dict()}
        if request.title or request.body:
            existing = next(
                (n for n in await list_notes(identity.user_id, include_retired=False) if n.slug == slug),
                None,
            )
            if existing is None:
                raise HTTPException(status_code=404, detail="手记不存在")
            updated = await save_note(
                identity.user_id,
                note_type=existing.note_type,
                title=request.title or existing.title,
                hook=request.hook if request.hook is not None else existing.hook,
                body=request.body or existing.body,
                why=request.why if request.why is not None else existing.why,
                how_to_apply=request.howToApply if request.howToApply is not None else existing.how_to_apply,
                slug=existing.slug,
                expires=existing.expires,
                pinned=existing.pinned,
            )
            return {"ok": True, "note": updated.to_dict()}
        raise HTTPException(status_code=400, detail="未提供有效更新字段")
    except SandboxViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/agent/workspace/notes/{slug}")
async def api_delete_note(
    slug: str,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    try:
        removed = await delete_note_permanently(identity.user_id, slug)
    except SandboxViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="手记不存在")
    return {"ok": True}


# ---------------------------------------------------------------------------
# 数据库驱动的工具注册表接口（扩容/启停无需改系统提示词）
# ---------------------------------------------------------------------------


@app.get("/agent/tools")
async def api_list_tools(
    incognito: bool = Query(default=False),
    include_disabled: bool = Query(default=False),
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    only_enabled = not (include_disabled and identity.is_admin)
    entries = await list_registered_tools(
        only_enabled=only_enabled,
        is_admin=identity.is_admin,
        incognito=incognito,
        apply_visibility=not (include_disabled and identity.is_admin),
    )
    deferred = [e for e in entries if e.enabled and e.mount_mode == "deferred" and e.is_visible_to(is_admin=identity.is_admin, incognito=incognito)]
    return {
        "tools": [e.to_dict() for e in entries],
        "catalogMarkdown": render_deferred_catalog(deferred),
    }


@app.put("/agent/admin/tools/{tool_name}")
async def api_admin_upsert_tool(
    tool_name: str,
    request: ToolRegistryUpsertRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    if not identity.is_admin:
        raise HTTPException(status_code=403, detail="仅管理员可维护工具注册表")
    try:
        entry = await upsert_tool_entry(
            tool_name=tool_name,
            short_desc=request.shortDesc,
            full_schema=request.fullSchema,
            category=request.category,
            mount_mode=request.mountMode,
            role_scope=request.roleScope,
            allow_incognito=request.allowIncognito,
            read_only=request.readOnly,
            enabled=request.enabled,
            sort_order=request.sortOrder,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "tool": entry.to_dict()}


@app.patch("/agent/admin/tools/{tool_name}")
async def api_admin_toggle_tool(
    tool_name: str,
    request: ToolToggleRequest,
    identity: UserIdentity = Depends(require_identity),
) -> dict[str, Any]:
    if not identity.is_admin:
        raise HTTPException(status_code=403, detail="仅管理员可维护工具注册表")
    existing = await get_tool_entry(tool_name)
    if existing is None:
        raise HTTPException(status_code=404, detail="工具不存在")
    updated = await set_tool_enabled(tool_name, request.enabled)
    return {"ok": True, "tool": updated.to_dict() if updated else None}
