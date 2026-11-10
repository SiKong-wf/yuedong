"""AI 教练 HTTP 入口（FastAPI 应用，Coordinator 薄层）。

在架构中的角色：唯一对外暴露的 Agent 服务，只做参数校验、身份校验、请求代理与 SSE 编码。
会话、消息、长期记忆与归档全部由 Memory Service 独占读写，本模块通过
memory_service_client 调用其内部接口，不再直接访问数据库、也不再托管记忆任务 worker；
真正的 LLM 与工具编排在 chat_service。

身份信任边界：登录 token 由调用方以 `Authorization: Bearer` 传入并透传给 MCP 工具；
用户身份取自网关鉴权后注入的 `X-User-Id` 请求头，Agent 不自行解析 JWT，未经过网关的
请求必须被 401 拒绝。

被谁调用：前端经网关访问 /agent/**；模块级 app 由 uvicorn 加载。
依赖：chat_service、memory_service_client、config.settings、httpx。
"""

import json
import logging
from collections.abc import AsyncIterator

import httpx
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from services.common.observability import install_observability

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
from .memory_service_client import memory_client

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


async def _deps_ready() -> None:
    """Coordinator 就绪探针：Memory Service 的内部健康检查通过才算就绪。

    用 2 秒短超时，避免依赖方卡住时 /ready 被全局超时拖住；失败时抛出异常，
    由 /ready 返回 5xx，与只表示进程存活的 /health 区分开。
    """
    await memory_client.get("/internal/health", timeout=2.0)


# 统一挂载 /health、/ready、/internal/metrics 与请求追踪、请求计数中间件
install_observability(app, "coordinator", _deps_ready)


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


async def _proxy(call, *args, **kwargs):
    """把一次 Memory Service 调用翻译成对外响应。

    Memory Service 的 4xx/5xx 不再由本进程解释：状态码原样透传，detail 优先取上游 JSON
    里的 detail（会话不存在、记忆不存在等中文提示），解析失败或缺失时回退为通用文案，
    避免代理层把业务错误统一压成 500。

    传输层异常（连接拒绝、超时等）统一返回 503：这类失败说明依赖服务不可用，
    与业务错误区分开，调用方可以重试；排查时应先看 Memory Service 是否在线。
    """
    try:
        return await call(*args, **kwargs)
    except httpx.HTTPStatusError as exc:
        detail = None
        try:
            payload = exc.response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            detail = payload.get("detail")
        if detail is None:
            detail = "Memory Service 请求失败"
        raise HTTPException(status_code=exc.response.status_code, detail=detail) from exc
    except httpx.RequestError as exc:
        logger.warning("Memory Service 不可用：%s", exc)
        raise HTTPException(status_code=503, detail="Memory Service 不可用") from exc


@app.get("/agent/health")
async def health() -> dict:
    """健康检查：探测 Memory Service，返回模型、LLM 配置与记忆服务连通性。

    Memory Service 不可用时自身仍算存活，但整体标记为 DEGRADED，便于网关/监控区分
    “进程挂了”和“依赖挂了”。探测用 2 秒短超时，避免对端卡住时健康检查被全局超时拖住；
    失败原因写 warning 日志，避免只剩一个 DOWN 无从排查。
    """
    memory = "DOWN"
    try:
        await memory_client.get("/internal/health", timeout=2.0)
        memory = "UP"
    except Exception as exc:
        logger.warning("Memory Service 健康检查失败：%s", exc)
    return {
        "status": "UP" if memory == "UP" else "DEGRADED",
        "model": settings.deepseek_model,
        "llm_configured": bool(settings.deepseek_api_key),
        "memory": memory,
    }


@app.get("/agent/conversations")
async def list_conversations(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    """GET /agent/conversations：按最近活跃时间倒序列出当前用户未删除的会话。

    鉴权：X-User-Id（由网关注入）。返回 {"conversations": [...]}，字段由 Memory Service
    按前端驼峰结构序列化，本层不再二次加工。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.get,
        "/internal/conversations",
        params={"userId": user_id, "limit": limit},
    )


@app.post("/agent/conversations")
async def create_conversation(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """POST /agent/conversations：新建空会话，返回会话对象。

    鉴权：X-User-Id。创建即提交，前端可先拿 id 再发消息。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.post,
        "/internal/conversations",
        payload={"userId": user_id},
    )


@app.get("/agent/conversations/{conversation_id}/messages")
async def list_messages(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        before_seq: int | None = Query(default=None, ge=1),
        limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """GET /agent/conversations/{id}/messages：按 seq 向前翻页拉取历史消息。

    鉴权：X-User-Id，且会话必须属于该用户，否则由 Memory Service 返回 404。返回会话信息
    与消息列表。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.get,
        f"/internal/conversations/{conversation_id}/messages",
        params={"userId": user_id, "before_seq": before_seq, "limit": limit},
    )


@app.patch("/agent/conversations/{conversation_id}")
async def rename_conversation(
        conversation_id: str,
        request: RenameRequest,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """PATCH /agent/conversations/{id}：修改会话标题。

    鉴权：X-User-Id；会话不存在或不属于该用户时，上游 404 原样透传。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.patch,
        f"/internal/conversations/{conversation_id}",
        payload={"title": request.title},
        params={"userId": user_id},
    )


@app.get("/agent/memories")
async def list_memories(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    """GET /agent/memories：列出当前用户的长期记忆（仅 active 状态）。

    鉴权：X-User-Id。返回 {"memories": [...]}，按更新时间倒序。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.get,
        "/internal/memories",
        params={"userId": user_id, "limit": limit},
    )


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
    return await _proxy(
        memory_client.post,
        "/internal/memory/forget-preview",
        payload={"userId": user_id, "query": request.query},
    )


@app.delete("/agent/memories/{memory_id}")
async def delete_memory(
        memory_id: int,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """DELETE /agent/memories/{id}：删除一条长期记忆（置为 deleted，保留历史版本）。

    鉴权：X-User-Id；记忆不属于该用户或已删除时，上游 404 原样透传。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.delete,
        f"/internal/memories/{memory_id}",
        params={"userId": user_id},
    )


@app.post("/agent/conversations/{conversation_id}/archive")
async def archive_conversation(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """POST /agent/conversations/{id}/archive：手动触发会话归档。

    鉴权：X-User-Id；Memory Service 只投递 archive_conversation 任务，实际打包由它自己的
    worker 异步完成，返回 jobId 供前端轮询。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.post,
        f"/internal/conversations/{conversation_id}/archive",
        payload={"userId": user_id},
    )


@app.get("/agent/conversations/{conversation_id}/archive")
async def get_archive(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """GET /agent/conversations/{id}/archive：返回最新一次归档快照的元数据。

    鉴权：X-User-Id；没有归档记录时上游返回 404。只返回清单信息，不返回归档文件内容。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.get,
        f"/internal/conversations/{conversation_id}/archive",
        params={"userId": user_id},
    )


@app.delete("/agent/conversations/{conversation_id}")
async def delete_conversation(
        conversation_id: str,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> dict:
    """DELETE /agent/conversations/{id}：软删除会话，归档成功后清理正文。

    鉴权：X-User-Id。Memory Service 先写 deleted_at 并释放生成锁，让会话立刻从列表消失；
    随后投递带 `purge_after_archive=true` 的归档任务，worker 归档成功后才删除消息、摘要、
    会话内任务、抽取审计和会话主记录；归档文件和长期记忆保留。
    """
    user_id = _require_user(x_user_id)
    return await _proxy(
        memory_client.delete,
        f"/internal/conversations/{conversation_id}",
        params={"userId": user_id},
    )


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
    except httpx.RequestError as exc:
        logger.warning("Memory Service 不可用：%s", exc)
        raise HTTPException(status_code=503, detail="Memory Service 不可用") from exc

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

    鉴权同流式接口；并发/幂等/租约失效冲突返回 409，LLM 或 MCP 不可用返回 503。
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
    except LeaseLost as exc:
        raise HTTPException(status_code=409, detail="会话生成租约已失效，请重试") from exc
    except (ConversationBusy, DuplicateRequest) as exc:
        raise HTTPException(status_code=409, detail=str(exc) or "请求冲突") from exc
    except AgentError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except httpx.RequestError as exc:
        logger.warning("Memory Service 不可用：%s", exc)
        raise HTTPException(status_code=503, detail="Memory Service 不可用") from exc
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
