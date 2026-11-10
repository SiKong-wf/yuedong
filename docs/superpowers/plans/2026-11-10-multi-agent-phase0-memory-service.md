# Phase 0：Memory Service 抽取实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把当前 Agent 的会话/消息/记忆/摘要/任务/归档/知识库访问抽成独立 Memory Service，Coordinator 不再直接访问 `yuedong_agent` 数据库，对外 `/agent/**` 行为保持不变。

**Architecture:** 新增 `agent/services/` 服务目录；Memory Service 复用现有 `app.memory.*`、`app.db`、`app.rag`；Coordinator 通过内部 HTTP 调用 Memory Service；MCP 的知识库调用改为代理 Memory Service。主链路仍是同步 HTTP，Phase 0 不引入 RabbitMQ。

**Tech Stack:** Python 3.11、FastAPI、httpx、SQLAlchemy async、PostgreSQL + pgvector、pytest、uv。

---

## 0. 前置约束

- 工作目录：`C:\Users\86189\Desktop\yuedong\agent`
- 现有单 Agent 仍可运行；本阶段只做“抽服务”，不拆 Data/Safety/Training/General。
- 每个内部接口必须校验 `X-Internal-Token`。
- Coordinator 不得 import `app.db.SessionLocal` 或 `app.memory.repository`。
- Phase 0 仍保留现有单 Agent 的 MCP 调用路径；Phase 1 才把工具调用拆到 Data Expert，因此 Phase 0 不满足最终“Coordinator 不直接调 MCP”的边界。
- 每个任务结束都提交一次，保持可回滚。

## 1. 文件结构

```text
agent/
  app/                         # 现有共享域代码，Phase 0 继续复用
  services/
    __init__.py
    common/
      __init__.py
      auth.py                  # 内部 token 校验
      http.py                  # 服务间 HTTP 客户端
    memory/
      __init__.py
      main.py                  # FastAPI app、startup worker、RAG ingest
      schemas.py               # Pydantic 请求/响应
      api_lease.py             # 租约
      api_context.py           # 会话上下文
      api_chat.py              # prepare/complete/release
      api_memory.py            # 会话/消息/记忆 CRUD
      api_knowledge.py         # 知识库检索
  app/memory_service_client.py # Coordinator 调 Memory Service
  tests/
    conftest.py
    test_harness.py
    services/
      test_common_auth.py
      test_memory_api.py
    test_chat_service_memory_client.py
    test_no_direct_db_in_coordinator.py
```

---

## Task 0: 测试基线

**Files:**
- Modify: `agent/pyproject.toml`
- Create: `agent/tests/conftest.py`
- Create: `agent/tests/test_harness.py`

- [ ] **Step 1: 安装测试依赖**

```bash
cd agent
uv add --dev pytest pytest-asyncio
```

- [ ] **Step 2: 配置 pytest**

在 `agent/pyproject.toml` 末尾加入：

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

- [ ] **Step 3: 写测试基线**

`agent/tests/conftest.py`：

```python
import pytest


@pytest.fixture
def test_user_id() -> int:
    return 999999
```

`agent/tests/test_harness.py`：

```python
def test_harness():
    assert True
```

- [ ] **Step 4: 运行测试**

```bash
uv run pytest -q
```

Expected: `1 passed`。

- [ ] **Step 5: 提交**

```bash
git add pyproject.toml uv.lock tests
git commit -m "test: 添加 Agent 服务测试基线"
```

---

## Task 1: 内部配置、鉴权与 HTTP 客户端

**Files:**
- Modify: `agent/app/config.py`
- Create: `agent/services/__init__.py`
- Create: `agent/services/common/__init__.py`
- Create: `agent/services/common/auth.py`
- Create: `agent/services/common/http.py`
- Create: `agent/tests/services/test_common_auth.py`

- [ ] **Step 1: 写失败测试**

`agent/tests/services/test_common_auth.py`：

```python
import pytest
from fastapi import HTTPException

from app.config import settings
from services.common.auth import require_internal_token


def test_requires_matching_token(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with pytest.raises(HTTPException) as exc:
        require_internal_token(None)
    assert exc.value.status_code == 401
    assert require_internal_token("secret") is None
```

- [ ] **Step 2: 运行，确认失败**

```bash
uv run pytest tests/services/test_common_auth.py -q
```

Expected: FAIL，`ModuleNotFoundError: services` 或 `require_internal_token` 不存在。

- [ ] **Step 3: 增加配置**

在 `agent/app/config.py` 的 `Settings` 中增加：

```python
    internal_token: str = ""
    memory_service_url: str = "http://127.0.0.1:8092"
    data_service_url: str = "http://127.0.0.1:8093"
    safety_service_url: str = "http://127.0.0.1:8094"
    training_service_url: str = "http://127.0.0.1:8095"
    general_service_url: str = "http://127.0.0.1:8096"
    service_name: str = "coordinator"
```

- [ ] **Step 4: 实现鉴权与 HTTP 客户端**

`agent/services/__init__.py` 和 `agent/services/common/__init__.py` 为空文件。

`agent/services/common/auth.py`：

```python
from fastapi import Header, HTTPException

from app.config import settings


def require_internal_token(
        x_internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
) -> None:
    if not settings.internal_token:
        raise HTTPException(status_code=500, detail="INTERNAL_TOKEN 未配置")
    if x_internal_token != settings.internal_token:
        raise HTTPException(status_code=401, detail="内部服务 token 无效")
```

`agent/services/common/http.py`：

```python
import uuid
from typing import Any

import httpx

from app.config import settings


def request_id(value: str | None = None) -> str:
    return value or uuid.uuid4().hex


class ServiceClient:
    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def headers(self, request_id_value: str | None = None) -> dict[str, str]:
        return {
            "X-Internal-Token": settings.internal_token,
            "X-Request-Id": request_id(request_id_value),
        }

    async def request(
            self,
            method: str,
            path: str,
            *,
            json: Any | None = None,
            params: dict[str, Any] | None = None,
            headers: dict[str, str] | None = None,
            request_id_value: str | None = None,
    ) -> httpx.Response:
        merged = self.headers(request_id_value)
        if headers:
            merged.update(headers)
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as client:
            return await client.request(method, path, json=json, params=params, headers=merged)
```

- [ ] **Step 5: 跑通测试**

```bash
uv run pytest tests/services/test_common_auth.py -q
```

Expected: PASS。

- [ ] **Step 6: 提交**

```bash
git add app/config.py services tests/services/test_common_auth.py
git commit -m "feat: 增加 Agent 服务内部鉴权与 HTTP 客户端"
```

---

## Task 2: Memory Service 骨架与健康检查

**Files:**
- Create: `agent/services/memory/__init__.py`
- Create: `agent/services/memory/main.py`
- Create: `agent/tests/services/test_memory_health.py`

- [ ] **Step 1: 写失败测试**

`agent/tests/services/test_memory_health.py`：

```python
from fastapi.testclient import TestClient

from app.config import settings
from services.memory.main import app


def test_health(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    client = TestClient(app)
    response = client.get(
        "/internal/health",
        headers={"X-Internal-Token": "secret"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "UP"
```

- [ ] **Step 2: 运行，确认失败**

```bash
uv run pytest tests/services/test_memory_health.py -q
```

Expected: FAIL，模块不存在。

- [ ] **Step 3: 实现骨架**

`agent/services/memory/__init__.py` 为空文件。

`agent/services/memory/main.py`：

```python
import logging

from fastapi import Depends, FastAPI
from sqlalchemy import text

from app.db import SessionLocal
from services.common.auth import require_internal_token

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="yuedong-memory-service", version="0.1.0")


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "UP", "service": "memory"}
```

- [ ] **Step 4: 跑通测试**

```bash
uv run pytest tests/services/test_memory_health.py -q
```

Expected: PASS。

- [ ] **Step 5: 手动启动确认**

```bash
uv run uvicorn services.memory.main:app --host 127.0.0.1 --port 8092
```

另开终端：

```bash
curl -H "X-Internal-Token: <INTERNAL_TOKEN>" http://127.0.0.1:8092/internal/health
```

Expected: `{"status":"UP","service":"memory"}`。

- [ ] **Step 6: 提交**

```bash
git add services/memory tests/services/test_memory_health.py
git commit -m "feat: 增加 Memory Service 骨架与健康检查"
```

---

## Task 3: Memory Service 租约与上下文接口

**Files:**
- Create: `agent/services/memory/schemas.py`
- Create: `agent/services/memory/api_lease.py`
- Create: `agent/services/memory/api_context.py`
- Modify: `agent/services/memory/main.py`
- Create: `agent/tests/services/test_memory_api.py`

- [ ] **Step 1: 写失败测试**

`agent/tests/services/test_memory_api.py`：

```python
import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.config import settings
from app.db import SessionLocal
from app.memory.models import Conversation, Message
from app.memory.repository import ConversationRepository
from services.memory.main import app

USER_ID = 999999


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    return TestClient(app, headers={"X-Internal-Token": "secret"})


def _cleanup(conversation_id: str) -> None:
    async def run():
        async with SessionLocal() as session:
            await session.execute(delete(Message).where(Message.conversation_id == conversation_id))
            await session.execute(delete(Conversation).where(Conversation.id == conversation_id))
            await session.commit()
    asyncio.run(run())


def test_lease_acquire_renew_release(client):
    async def setup():
        async with SessionLocal() as session:
            conversation = await ConversationRepository.create(session, USER_ID, "phase0")
            return conversation.id
    conversation_id = asyncio.run(setup())
    try:
        acquired = client.post(
            "/internal/lease/acquire",
            json={"userId": USER_ID, "conversationId": conversation_id, "ttlSeconds": 90},
        )
        assert acquired.status_code == 200
        token = acquired.json()["token"]
        assert token

        busy = client.post(
            "/internal/lease/acquire",
            json={"userId": USER_ID, "conversationId": conversation_id, "ttlSeconds": 90},
        )
        assert busy.status_code == 409

        renewed = client.post(
            "/internal/lease/renew",
            json={"userId": USER_ID, "conversationId": conversation_id, "token": token},
        )
        assert renewed.status_code == 200

        released = client.post(
            "/internal/lease/release",
            json={"userId": USER_ID, "conversationId": conversation_id, "token": token},
        )
        assert released.status_code == 200
    finally:
        _cleanup(conversation_id)
```

- [ ] **Step 2: 运行，确认失败**

```bash
uv run pytest tests/services/test_memory_api.py -q
```

Expected: FAIL，接口 404。

- [ ] **Step 3: 定义 schemas**

`agent/services/memory/schemas.py`：

```python
from pydantic import BaseModel, Field


class LeaseRequest(BaseModel):
    userId: int
    conversationId: str
    ttlSeconds: int = Field(default=90, ge=1, le=600)


class LeaseRenewRequest(LeaseRequest):
    token: str


class ContextRequest(BaseModel):
    userId: int
    conversationId: str
    query: str = ""
    recentLimit: int = Field(default=12, ge=1, le=50)
```

- [ ] **Step 4: 实现租约接口**

`agent/services/memory/api_lease.py`：

```python
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.db import SessionLocal
from app.memory.repository import ConversationRepository
from services.common.auth import require_internal_token
from .schemas import LeaseRenewRequest, LeaseRequest

router = APIRouter(prefix="/internal/lease", tags=["lease"])


@router.post("/acquire")
async def acquire(body: LeaseRequest, _: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        token = uuid4().hex
        ok = await ConversationRepository.acquire_generation(
            session, body.userId, body.conversationId, token,
        )
        if not ok:
            raise HTTPException(status_code=409, detail="该会话正在生成")
        return {"token": token, "ttlSeconds": body.ttlSeconds}


@router.post("/renew")
async def renew(body: LeaseRenewRequest, _: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        ok = await ConversationRepository.renew_generation(
            session, body.userId, body.conversationId, body.token,
        )
        if not ok:
            raise HTTPException(status_code=409, detail="租约已失效")
        return {"ok": True}


@router.post("/release")
async def release(body: LeaseRenewRequest, _: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        await ConversationRepository.release_generation(
            session, body.userId, body.conversationId, body.token,
        )
        return {"ok": True}
```

- [ ] **Step 5: 实现上下文接口**

`agent/services/memory/api_context.py`：

```python
from fastapi import APIRouter, Depends, HTTPException

from app.db import SessionLocal
from app.memory.context import build_context
from app.memory.repository import ConversationRepository
from services.common.auth import require_internal_token
from .schemas import ContextRequest

router = APIRouter(prefix="/internal/context", tags=["context"])


@router.post("")
async def context(body: ContextRequest, _: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(
            session, body.userId, body.conversationId,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        history = await build_context(
            session, body.userId, body.conversationId, body.query,
        )
        return {"history": history}
```

- [ ] **Step 6: 注册路由**

在 `agent/services/memory/main.py` 中引入并注册：

```python
from .api_context import router as context_router
from .api_lease import router as lease_router

app.include_router(lease_router)
app.include_router(context_router)
```

- [ ] **Step 7: 跑通测试**

```bash
uv run pytest tests/services/test_memory_api.py -q
```

Expected: PASS。

- [ ] **Step 8: 提交**

```bash
git add services/memory tests/services/test_memory_api.py
git commit -m "feat: 增加 Memory Service 租约与上下文接口"
```

---

## Task 4: Memory Service 聊天准备、完成与 worker

**Files:**
- Create: `agent/services/memory/api_chat.py`
- Modify: `agent/services/memory/schemas.py`
- Modify: `agent/services/memory/main.py`
- Create: `agent/tests/services/test_memory_chat.py`

- [ ] **Step 1: 写失败测试**

`agent/tests/services/test_memory_chat.py`：

```python
import asyncio

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from services.memory.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    return TestClient(app, headers={"X-Internal-Token": "secret"})


def test_prepare_and_complete(client):
    prepared = client.post(
        "/internal/chat/prepare",
        json={
            "userId": 999999,
            "message": "phase0 测试",
            "conversationId": None,
            "clientMessageId": "phase0-1",
        },
    )
    assert prepared.status_code == 200
    body = prepared.json()
    assert body["leaseToken"]
    assert body["conversation"]["id"]
    assert body["userMessage"]["content"] == "phase0 测试"

    completed = client.post(
        "/internal/chat/complete",
        json={
            "userId": 999999,
            "conversationId": body["conversation"]["id"],
            "content": "收到",
            "status": "completed",
            "steps": [],
            "leaseToken": body["leaseToken"],
            "clientMessageId": None,
        },
    )
    assert completed.status_code == 200
    assert completed.json()["assistantMessage"]["content"] == "收到"

    deleted = client.delete(
        f"/internal/conversations/{body['conversation']['id']}",
        params={"userId": 999999},
    )
    assert deleted.status_code == 200
```

- [ ] **Step 2: 运行，确认失败**

```bash
uv run pytest tests/services/test_memory_chat.py -q
```

Expected: FAIL，接口 404。

- [ ] **Step 3: 定义请求模型**

在 `agent/services/memory/schemas.py` 增加：

```python
class PrepareRequest(BaseModel):
    userId: int
    message: str = Field(min_length=1, max_length=2000)
    conversationId: str | None = None
    clientMessageId: str | None = None


class CompleteRequest(BaseModel):
    userId: int
    conversationId: str
    content: str
    status: str = "completed"
    steps: list[dict] | None = None
    leaseToken: str
    clientMessageId: str | None = None
```

- [ ] **Step 4: 实现 prepare/complete**

`agent/services/memory/api_chat.py`：

```python
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.config import settings
from app.db import SessionLocal
from app.memory.context import build_context
from app.memory.job_repository import JobRepository
from app.memory.models import Conversation, Message
from app.memory.repository import (
    ConversationBusy,
    ConversationNotFound,
    ConversationRepository,
    MessageRepository,
)
from services.common.auth import require_internal_token
from .schemas import CompleteRequest, PrepareRequest

router = APIRouter(prefix="/internal/chat", tags=["chat"])


def _title(content: str) -> str:
    return " ".join(content.strip().split())[:30] or "新对话"


def _conversation_dict(conversation: Conversation) -> dict:
    return {"id": conversation.id, "userId": conversation.user_id, "title": conversation.title}


def _message_dict(message: Message) -> dict:
    return {
        "id": message.id,
        "conversationId": message.conversation_id,
        "seq": message.seq,
        "role": message.role,
        "content": message.content,
        "status": message.status,
    }


@router.post("/prepare")
async def prepare(body: PrepareRequest, _: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        if body.conversationId:
            conversation = await ConversationRepository.get(
                session, body.userId, body.conversationId,
            )
            if conversation is None:
                raise HTTPException(status_code=404, detail="会话不存在")
        else:
            conversation = await ConversationRepository.create(
                session, body.userId, _title(body.message),
            )

        if body.clientMessageId:
            existing = await MessageRepository.find_by_client_id(
                session, conversation.id, body.clientMessageId,
            )
            if existing is not None:
                raise HTTPException(status_code=409, detail="重复的消息请求")

        lease_token = uuid4().hex
        acquired = await ConversationRepository.acquire_generation(
            session, body.userId, conversation.id, lease_token,
        )
        if not acquired:
            raise HTTPException(status_code=409, detail="该会话正在生成")

        try:
            history = await build_context(session, body.userId, conversation.id, body.message)
            user_message = await MessageRepository.append(
                session,
                conversation,
                role="user",
                content=body.message,
                client_message_id=body.clientMessageId,
                lease_token=lease_token,
            )
        except Exception:
            await ConversationRepository.release_generation(
                session, body.userId, conversation.id, lease_token,
            )
            raise

        return {
            "conversation": _conversation_dict(conversation),
            "userMessage": _message_dict(user_message),
            "history": history,
            "leaseToken": lease_token,
        }


@router.post("/complete")
async def complete(body: CompleteRequest, _: None = Depends(require_internal_token)) -> dict:
    async with SessionLocal() as session:
        conversation = await ConversationRepository.get(
            session, body.userId, body.conversationId,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        if conversation.generation_token != body.leaseToken:
            raise HTTPException(status_code=409, detail="租约已失效")
        assistant = await MessageRepository.append(
            session,
            conversation,
            role="assistant",
            content=body.content,
            status=body.status,
            steps=body.steps,
            model=settings.deepseek_model,
            client_message_id=body.clientMessageId,
        )
        await JobRepository.enqueue(
            session,
            "memory_extract",
            body.userId,
            body.conversationId,
            {"assistant_message_id": assistant.id},
        )
        every = max(2, settings.summary_every_messages)
        if assistant.seq >= every and assistant.seq % every == 0:
            await JobRepository.enqueue(
                session, "summary", body.userId, body.conversationId, {},
            )
        await session.commit()
        return {"assistantMessage": _message_dict(assistant)}
```

- [ ] **Step 5: 注册路由并启动 worker**

在 `agent/services/memory/main.py` 增加：

```python
import asyncio
from .api_chat import router as chat_router

_worker_task: asyncio.Task | None = None

app.include_router(chat_router)


@app.on_event("startup")
async def startup() -> None:
    global _worker_task
    from app.memory.jobs import worker_loop
    _worker_task = asyncio.create_task(worker_loop())


@app.on_event("shutdown")
async def shutdown() -> None:
    if _worker_task is not None:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
```

- [ ] **Step 6: 跑通测试**

```bash
uv run pytest tests/services/test_memory_chat.py -q
```

Expected: PASS。

- [ ] **Step 7: 提交**

```bash
git add services/memory tests/services/test_memory_chat.py
git commit -m "feat: Memory Service 承接聊天准备、完成与记忆任务"
```

---

## Task 5: Memory Service 会话/记忆/知识库接口

**Files:**
- Create: `agent/services/memory/api_memory.py`
- Create: `agent/services/memory/api_knowledge.py`
- Modify: `agent/services/memory/main.py`
- Modify: `agent/app/tools.py`
- Modify: `agent/app/mcp_server.py`
- Create: `agent/tests/services/test_memory_crud.py`

- [ ] **Step 1: 写失败测试**

`agent/tests/services/test_memory_crud.py`：

```python
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from services.memory.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    return TestClient(app, headers={"X-Internal-Token": "secret"})


def test_conversation_crud(client):
    created = client.post("/internal/conversations", json={"userId": 999999, "title": "crud"})
    assert created.status_code == 200
    conversation_id = created.json()["id"]

    listed = client.get("/internal/conversations", params={"userId": 999999, "limit": 10})
    assert listed.status_code == 200
    assert any(item["id"] == conversation_id for item in listed.json()["conversations"])

    deleted = client.delete(f"/internal/conversations/{conversation_id}", params={"userId": 999999})
    assert deleted.status_code == 200


def test_memory_search(client):
    searched = client.post(
        "/internal/memory/search",
        json={"userId": 999999, "query": "膝盖受伤", "topK": 5},
    )
    assert searched.status_code == 200
    assert "memories" in searched.json()
```

- [ ] **Step 2: 运行，确认失败**

```bash
uv run pytest tests/services/test_memory_crud.py -q
```

Expected: FAIL，接口 404。

- [ ] **Step 3: 实现会话/记忆接口**

`agent/services/memory/api_memory.py` 实现以下端点；每个端点只做参数校验、调用 Repository、序列化：

```text
GET    /internal/conversations?userId=&limit=
POST   /internal/conversations
GET    /internal/conversations/{id}/messages
PATCH  /internal/conversations/{id}
DELETE /internal/conversations/{id}
POST   /internal/conversations/{id}/archive
GET    /internal/conversations/{id}/archive
GET    /internal/memories
DELETE /internal/memories/{id}
POST   /internal/memory/search
GET    /internal/memory/keys
POST   /internal/memory/forget-preview
POST   /internal/memory/forget
```

数据访问统一调用：

- `ConversationRepository`
- `MessageRepository`
- `MemoryRepository`
- `AgentArchive` / `_archive_dict` 逻辑
- `FastEmbedEmbeddingFunction` + `MemoryRepository.search`

`/internal/memory/search` 请求：

```json
{"userId": 7, "query": "膝盖受伤", "topK": 5}
```

实现：

```python
embedder = FastEmbedEmbeddingFunction()
vector = (await asyncio.to_thread(embedder.embed_query, [body.query]))[0]
rows = await MemoryRepository.search(
    session, body.userId, vector, top_k=body.topK, track_access=False,
)
return {"memories": rows}
```

- [ ] **Step 4: 实现知识库接口**

`agent/services/memory/api_knowledge.py`：

```python
from fastapi import APIRouter, Depends

from app.rag import rag_service
from services.common.auth import require_internal_token

router = APIRouter(prefix="/internal/knowledge", tags=["knowledge"])


@router.post("/search")
async def search(body: dict, _: None = Depends(require_internal_token)) -> dict:
    chunks = await rag_service.search(body["query"], top_k=int(body.get("topK", 4)))
    return {"chunks": chunks}
```

- [ ] **Step 5: 注册路由并接管知识库 ingest**

在 `services/memory/main.py` 中：

```python
from .api_knowledge import router as knowledge_router
from .api_memory import router as memory_router
from app.rag import rag_service

app.include_router(memory_router)
app.include_router(knowledge_router)
```

在已有 `startup()` 中增加知识库预热：

```python
    try:
        count = await rag_service.ingest()
        logger.info("RAG knowledge chunks: %s", count)
    except Exception:
        logger.exception("RAG 初始化失败")
```

- [ ] **Step 6: MCP 知识库改代理**

修改 `agent/app/tools.py`：

- 删除 `from .rag import rag_service`
- 在文件顶部增加：

```python
import httpx
from uuid import uuid4
from .config import settings
```

- `search_knowledge` 改为调用 Memory Service：

```python
async def search_knowledge(ctx: ToolContext, query: str, top_k: int = 4) -> Any:
    return await _get_memory(
        "/internal/knowledge/search",
        {"query": query, "topK": top_k},
    )
```

新增：

```python
async def _get_memory(path: str, payload: dict[str, Any]) -> Any:
    headers = {
        "X-Internal-Token": settings.internal_token,
        "X-Request-Id": __import__("uuid").uuid4().hex,
    }
    async with httpx.AsyncClient(base_url=settings.memory_service_url, timeout=settings.request_timeout) as client:
        response = await client.post(path, json=payload, headers=headers)
    response.raise_for_status()
    return response.json()
```

修改 `agent/app/mcp_server.py`：

- 删除 `from .rag import rag_service`、`from .db import engine`
- 删除 `_warmup_knowledge` 和启动预热；知识库 ingest 改由 Memory Service startup 负责。

- [ ] **Step 7: 跑通测试**

```bash
uv run pytest tests/services/test_memory_crud.py -q
```

Expected: PASS。

- [ ] **Step 8: 提交**

```bash
git add services/memory app/tools.py app/mcp_server.py tests/services/test_memory_crud.py
git commit -m "feat: Memory Service 承接会话、记忆与知识库访问"
```

---

## Task 6: Coordinator 调用 Memory Service

**Files:**
- Create: `agent/app/memory_service_client.py`
- Modify: `agent/app/chat_service.py`
- Create: `agent/tests/test_chat_service_memory_client.py`

- [ ] **Step 1: 写失败测试**

`agent/tests/test_chat_service_memory_client.py`：

```python
import pytest

from app import chat_service


class FakeClient:
    async def prepare(self, **kwargs):
        return {
            "conversation": {"id": "c1", "userId": 7, "title": "test"},
            "userMessage": {"id": 1, "seq": 1, "role": "user", "content": "hi"},
            "history": [],
            "leaseToken": "lease-1",
        }

    async def release(self, **kwargs):
        return {"ok": True}


def test_prepare_chat_uses_memory_client(monkeypatch):
    async def fake_prepare(**kwargs):
        return await FakeClient().prepare(**kwargs)

    monkeypatch.setattr(chat_service.memory_client, "prepare", fake_prepare)

    import asyncio
    prepared = asyncio.run(chat_service.prepare_chat(7, "hi"))
    assert prepared.conversation["id"] == "c1"
    assert prepared.lease_token == "lease-1"
```

- [ ] **Step 2: 运行，确认失败**

```bash
uv run pytest tests/test_chat_service_memory_client.py -q
```

Expected: FAIL，`memory_client` 不存在。

- [ ] **Step 3: 实现客户端**

`agent/app/memory_service_client.py`：

```python
from typing import Any

from services.common.http import ServiceClient
from app.config import settings


class MemoryServiceClient(ServiceClient):
    def __init__(self) -> None:
        super().__init__(settings.memory_service_url)

    async def prepare(self, **payload: Any) -> dict:
        response = await self.request("POST", "/internal/chat/prepare", json=payload)
        response.raise_for_status()
        return response.json()

    async def complete(self, **payload: Any) -> dict:
        response = await self.request("POST", "/internal/chat/complete", json=payload)
        response.raise_for_status()
        return response.json()

    async def release(self, **payload: Any) -> dict:
        response = await self.request("POST", "/internal/lease/release", json=payload)
        response.raise_for_status()
        return response.json()

    async def renew(self, **payload: Any) -> dict:
        response = await self.request("POST", "/internal/lease/renew", json=payload)
        response.raise_for_status()
        return response.json()


memory_client = MemoryServiceClient()
```

- [ ] **Step 4: 重写 chat_service 的 prepare/complete/release**

`agent/app/chat_service.py`：

- 删除 `.db.SessionLocal`、`.memory.context.build_context`、`.memory.repository`、`.memory.job_repository` 导入。
- 在文件顶部增加 `import httpx`（用于捕获 Memory Service 的 404/409）。
- `PreparedChat` 改为持有 dict：

```python
@dataclass
class PreparedChat:
    conversation: dict
    user_message: dict
    history: list[dict]
    lease_token: str
    lease_lost: bool = False
```

- `prepare_chat` 改为：

```python
async def prepare_chat(
        user_id: int,
        message: str,
        conversation_id: str | None = None,
        client_message_id: str | None = None,
) -> PreparedChat:
    try:
        result = await memory_client.prepare(
            userId=user_id,
            message=message,
            conversationId=conversation_id,
            clientMessageId=client_message_id,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise ConversationNotFound(conversation_id or "") from exc
        if exc.response.status_code == 409:
            raise ConversationBusy(conversation_id or "") from exc
        raise
    return PreparedChat(
        conversation=result["conversation"],
        user_message=result["userMessage"],
        history=result["history"],
        lease_token=result["leaseToken"],
    )
```

- `_heartbeat` 改为 `memory_client.renew(...)`，失败时 `lease_lost=True`。
- `_save_assistant` 改为 `memory_client.complete(...)`。
- `_enqueue_post_chat` 删除，任务投递由 Memory Service 完成。
- `chat_events` 的 `conversation.id` 改为 `conversation["id"]`，`user_message.id` 改为 `user_message["id"]`，`conversation.user_id` 改为 `conversation["userId"]`。
- `finally` 调用 `memory_client.release(...)`。

- [ ] **Step 5: 跑通测试**

```bash
uv run pytest tests/test_chat_service_memory_client.py -q
```

Expected: PASS。

- [ ] **Step 6: 提交**

```bash
git add app/memory_service_client.py app/chat_service.py tests/test_chat_service_memory_client.py
git commit -m "refactor: Coordinator 通过 Memory Service 管理会话"
```

---

## Task 7: Coordinator 对外接口代理与 worker 移除

**Files:**
- Modify: `agent/app/main.py`
- Modify: `agent/app/memory_service_client.py`
- Create: `agent/tests/test_coordinator_no_db.py`

- [ ] **Step 1: 写失败测试**

`agent/tests/test_coordinator_no_db.py`：

```python
from pathlib import Path


def test_coordinator_has_no_direct_db_access():
    files = [Path("app/main.py"), Path("app/chat_service.py")]
    text = "\n".join(path.read_text(encoding="utf-8") for path in files)
    assert "SessionLocal" not in text
    assert "app.memory.repository" not in text
    assert "app.memory.context" not in text
    assert "app.memory.job_repository" not in text
```

- [ ] **Step 2: 运行，确认失败**

```bash
uv run pytest tests/test_coordinator_no_db.py -q
```

Expected: FAIL，仍存在直接 DB 引用。

- [ ] **Step 3: 增加客户端代理方法**

在 `MemoryServiceClient` 中增加：

```python
    async def get(self, path: str, params: dict | None = None) -> dict:
        response = await self.request("GET", path, params=params)
        response.raise_for_status()
        return response.json()

    async def post(self, path: str, payload: dict | None = None) -> dict:
        response = await self.request("POST", path, json=payload or {})
        response.raise_for_status()
        return response.json()

    async def patch(self, path: str, payload: dict | None = None) -> dict:
        response = await self.request("PATCH", path, json=payload or {})
        response.raise_for_status()
        return response.json()

    async def delete(self, path: str, params: dict | None = None) -> dict:
        response = await self.request("DELETE", path, params=params)
        response.raise_for_status()
        return response.json()
```

- [ ] **Step 4: 重写 `main.py` 的会话/记忆接口**

- 删除 `worker_loop` 导入和 startup/shutdown worker 逻辑。
- 删除 `ConversationRepository`、`MessageRepository`、`MemoryRepository`、`AgentArchive` 导入。
- 删除本文件里的 `_memory_dict`、`_archive_dict`、`_conversation_dict`、`_message_dict`，直接返回 Memory Service 的 JSON。
- 每个外部接口改为调用 `memory_client`：

```python
@app.get("/agent/conversations")
async def list_conversations(
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    user_id = _require_user(x_user_id)
    return await memory_client.get(
        "/internal/conversations",
        params={"userId": user_id, "limit": limit},
    )
```

同样代理：

```text
POST   /agent/conversations
GET    /agent/conversations/{id}/messages
PATCH  /agent/conversations/{id}
DELETE /agent/conversations/{id}
POST   /agent/conversations/{id}/archive
GET    /agent/conversations/{id}/archive
GET    /agent/memories
POST   /agent/memories/forget-preview
DELETE /agent/memories/{id}
```

- `/agent/health` 增加 Memory Service 健康检查：

```python
@app.get("/agent/health")
async def health() -> dict:
    memory = "DOWN"
    try:
        await memory_client.get("/internal/health")
        memory = "UP"
    except Exception:
        pass
    return {
        "status": "UP" if memory == "UP" else "DEGRADED",
        "model": settings.deepseek_model,
        "llm_configured": bool(settings.deepseek_api_key),
        "memory": memory,
    }
```

- [ ] **Step 5: 跑通测试**

```bash
uv run pytest tests/test_coordinator_no_db.py -q
```

Expected: PASS。

- [ ] **Step 6: 提交**

```bash
git add app/main.py app/memory_service_client.py tests/test_coordinator_no_db.py
git commit -m "refactor: Coordinator 代理会话与记忆接口，移除本地 worker"
```

---

## Task 8: 端到端验证与文档

**Files:**
- Modify: `agent/start-agent.bat`
- Modify: `agent/.env.example`
- Modify: `README.md`
- Create: `agent/scripts/phase0_smoke.py`

- [ ] **Step 1: 更新环境变量**

在 `agent/.env.example` 增加：

```text
# 内部服务鉴权与服务地址
INTERNAL_TOKEN=dev-internal-token
MEMORY_SERVICE_URL=http://127.0.0.1:8092
SERVICE_NAME=coordinator
```

- [ ] **Step 2: 更新启动脚本**

`agent/start-agent.bat` 同时启动：

```text
1. Memory Service :8092
2. MCP :8091
3. Coordinator :8090
```

- [ ] **Step 3: 写 Phase 0 smoke 脚本**

`agent/scripts/phase0_smoke.py`：

```python
import httpx

BASE = "http://127.0.0.1:8090"
HEADERS = {"X-User-Id": "999999"}

conversations = httpx.get(f"{BASE}/agent/conversations", headers=HEADERS, timeout=10)
print("conversations", conversations.status_code)
created = httpx.post(f"{BASE}/agent/conversations", headers=HEADERS, timeout=10)
print("create", created.status_code)
conversation_id = created.json()["id"]
deleted = httpx.delete(f"{BASE}/agent/conversations/{conversation_id}", headers=HEADERS, timeout=10)
print("delete", deleted.status_code)
health = httpx.get(f"{BASE}/agent/health", timeout=10)
print("health", health.status_code, health.json())
```

- [ ] **Step 4: 启动并验证**

```bash
uv run alembic upgrade head
uv run uvicorn services.memory.main:app --host 127.0.0.1 --port 8092
uv run python -m app.mcp_server
uv run uvicorn app.main:app --host 127.0.0.1 --port 8090
uv run python scripts/phase0_smoke.py
```

Expected:

```text
conversations 200
create 200
delete 200
health 200 {'status': 'UP', ..., 'memory': 'UP'}
```

- [ ] **Step 5: 回归现有 smoke**

```bash
uv run pytest -q
bash ../scripts/smoke-test.sh
```

Expected: 全部通过。

- [ ] **Step 6: 更新 README**

在 AI 教练启动部分增加：

```text
Memory Service :8092
Coordinator :8090
MCP :8091
```

说明 Memory Service 是唯一访问 `yuedong_agent` 的服务。

- [ ] **Step 7: 提交**

```bash
git add start-agent.bat .env.example scripts/phase0_smoke.py ../README.md
git commit -m "docs: 更新 Phase 0 启动方式与冒烟验证"
```

---

## Phase 0 完成标准

- [ ] `uv run pytest -q` 全部通过
- [ ] `uv run python scripts/phase0_smoke.py` 全部 200
- [ ] `grep -R "SessionLocal" app/main.py app/chat_service.py` 无输出
- [ ] Memory Service 是唯一访问 `yuedong_agent` 的业务进程
- [ ] Coordinator 对外 `/agent/**` 行为不变
- [ ] 现有会话/记忆接口、删除归档、forget preview 仍可用
- [ ] `start-agent.bat` 能同时启动 Memory、MCP、Coordinator
