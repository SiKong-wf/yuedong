"""Memory Service 租约与上下文接口测试：覆盖生成租约抢占/续租/释放，以及 L1 上下文读取。

被测对象：services.memory.api_lease、services.memory.api_context 注册到 services.memory.main 的路由。
测试边界：只验证租约与上下文两个域；聊天 prepare/complete、记忆 CRUD 由后续任务覆盖。
依赖：真实 PostgreSQL（会话与消息读写），以及可 monkeypatch 的 settings.internal_token。
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.config import settings
from app.db import SessionLocal, engine
from app.memory.models import Conversation, Message
from app.memory.repository import ConversationRepository, MessageRepository
from services.memory.main import app

USER_ID = 999999


@pytest.fixture
def client(monkeypatch):
    """构造带内部 token 的测试客户端。

    用 with 持有 TestClient，保证同一测试内所有请求复用同一个事件循环；退出前在同一
    循环里 dispose 连接池，否则 asyncpg 连接会绑定到已关闭的循环，污染下一个测试。
    """
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as test_client:
        try:
            yield test_client
        finally:
            test_client.portal.call(engine.dispose)


async def _create_conversation_async(with_message: str | None) -> str:
    """建一个测试会话，可选追加一条用户消息，返回会话 id。"""
    async with SessionLocal() as session:
        conversation = await ConversationRepository.create(session, USER_ID, "phase0")
        if with_message is not None:
            await MessageRepository.append(session, conversation, "user", with_message)
        return conversation.id


def _create_conversation(client: TestClient, with_message: str | None = None) -> str:
    """在 TestClient 的事件循环里建会话，避免跨事件循环复用数据库连接。"""
    return client.portal.call(_create_conversation_async, with_message)


async def _cleanup_async(conversation_id: str) -> None:
    """硬删测试会话及其消息（先删消息再删会话）。"""
    async with SessionLocal() as session:
        await session.execute(delete(Message).where(Message.conversation_id == conversation_id))
        await session.execute(delete(Conversation).where(Conversation.id == conversation_id))
        await session.commit()


def _cleanup(client: TestClient, conversation_id: str) -> None:
    """保证用户 999999 不残留测试数据，即使断言失败也会执行。"""
    client.portal.call(_cleanup_async, conversation_id)


def test_lease_acquire_renew_release(client):
    """同一会话第二次抢占返回 409；持有 token 可续租、可释放。"""
    conversation_id = _create_conversation(client)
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
        _cleanup(client, conversation_id)


def test_context_returns_message_history(client):
    """已写入的用户消息应出现在 history 中，且内容原样返回。"""
    content = "phase0 上下文测试消息"
    conversation_id = _create_conversation(client, with_message=content)
    try:
        response = client.post(
            "/internal/context",
            json={"userId": USER_ID, "conversationId": conversation_id, "query": "上下文"},
        )
        assert response.status_code == 200
        history = response.json()["history"]
        assert isinstance(history, list)
        assert any(item["content"] == content for item in history)
    finally:
        _cleanup(client, conversation_id)


def test_context_missing_conversation_returns_404(client):
    """随机会话 id 返回 404，不区分“不存在”与“不属于该用户”。"""
    response = client.post(
        "/internal/context",
        json={"userId": USER_ID, "conversationId": uuid.uuid4().hex, "query": "任意"},
    )
    assert response.status_code == 404
