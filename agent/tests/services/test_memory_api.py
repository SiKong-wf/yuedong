"""Memory Service 租约与上下文接口测试：覆盖生成租约抢占/续租/释放，以及 L1 上下文读取。

被测对象：services.memory.api_lease、services.memory.api_context 注册到 services.memory.main 的路由。
测试边界：只验证租约与上下文两个域；聊天 prepare/complete、记忆 CRUD 由后续任务覆盖。
依赖：真实 PostgreSQL（会话与消息读写），以及共享夹具 memory_client 提供的内部 token 与
连接池生命周期管理。
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

import app.memory.context as context_module
from app.config import settings
from app.db import SessionLocal
from app.memory.models import Conversation, Message
from app.memory.repository import ConversationRepository, MessageRepository

USER_ID = 999999
OTHER_USER_ID = 999998


async def _create_conversation_async(
        user_id: int,
        messages: list[tuple[str, str]] | None = None,
) -> str:
    """建一个测试会话，按给定顺序追加消息，返回会话 id。"""
    async with SessionLocal() as session:
        conversation = await ConversationRepository.create(session, user_id, "phase0")
        for role, content in messages or []:
            await MessageRepository.append(session, conversation, role, content)
        return conversation.id


def _create_conversation(
        client: TestClient,
        user_id: int = USER_ID,
        messages: list[tuple[str, str]] | None = None,
) -> str:
    """在 TestClient 的事件循环里建会话，避免跨事件循环复用数据库连接。"""
    return client.portal.call(_create_conversation_async, user_id, messages)


async def _cleanup_user_async(user_id: int) -> None:
    """硬删该用户的全部消息与会话（先删消息再删会话）。"""
    async with SessionLocal() as session:
        await session.execute(delete(Message).where(Message.user_id == user_id))
        await session.execute(delete(Conversation).where(Conversation.user_id == user_id))
        await session.commit()


@pytest.fixture(autouse=True)
def cleanup_test_users(memory_client):
    """每个用例结束后清理测试用户的会话与消息，断言失败也不残留。"""
    yield
    for user_id in (USER_ID, OTHER_USER_ID):
        memory_client.portal.call(_cleanup_user_async, user_id)


def test_lease_acquire_renew_release(memory_client):
    """第二次抢占返回 409；回显服务端生效 TTL 与请求 TTL；持有 token 可续租、可释放。"""
    conversation_id = _create_conversation(memory_client)
    # 故意用小于生效 TTL 的 30，保证“回显请求值”与“返回生效值”可区分
    payload = {"userId": USER_ID, "conversationId": conversation_id, "ttlSeconds": 30}

    acquired = memory_client.post("/internal/lease/acquire", json=payload)
    assert acquired.status_code == 200
    body = acquired.json()
    token = body["token"]
    assert token
    # 服务端实际按 generation_lease_seconds 判定僵尸，响应必须回显生效值
    assert body["ttlSeconds"] == settings.generation_lease_seconds
    assert body["requestedTtlSeconds"] == 30

    busy = memory_client.post("/internal/lease/acquire", json=payload)
    assert busy.status_code == 409

    renewed = memory_client.post(
        "/internal/lease/renew",
        json={"userId": USER_ID, "conversationId": conversation_id, "token": token},
    )
    assert renewed.status_code == 200

    released = memory_client.post(
        "/internal/lease/release",
        json={"userId": USER_ID, "conversationId": conversation_id, "token": token},
    )
    assert released.status_code == 200


def test_lease_renew_with_wrong_token_returns_409(memory_client):
    """token 不匹配说明租约已被接管，续租返回 409。"""
    conversation_id = _create_conversation(memory_client)
    acquired = memory_client.post(
        "/internal/lease/acquire",
        json={"userId": USER_ID, "conversationId": conversation_id, "ttlSeconds": 90},
    )
    assert acquired.status_code == 200

    renewed = memory_client.post(
        "/internal/lease/renew",
        json={
            "userId": USER_ID,
            "conversationId": conversation_id,
            "token": uuid.uuid4().hex,
        },
    )
    assert renewed.status_code == 409


def test_lease_release_then_reacquire(memory_client):
    """释放后可以重新抢占；新拿到的 token 可以再次释放。"""
    conversation_id = _create_conversation(memory_client)
    payload = {"userId": USER_ID, "conversationId": conversation_id, "ttlSeconds": 90}

    first = memory_client.post("/internal/lease/acquire", json=payload)
    assert first.status_code == 200
    first_token = first.json()["token"]

    released = memory_client.post(
        "/internal/lease/release",
        json={"userId": USER_ID, "conversationId": conversation_id, "token": first_token},
    )
    assert released.status_code == 200

    second = memory_client.post("/internal/lease/acquire", json=payload)
    assert second.status_code == 200
    second_token = second.json()["token"]

    released_again = memory_client.post(
        "/internal/lease/release",
        json={"userId": USER_ID, "conversationId": conversation_id, "token": second_token},
    )
    assert released_again.status_code == 200


def test_lease_release_is_idempotent_and_ignores_stale_token(memory_client):
    """旧 token 被接管后既不能续租也不能清掉新锁；重复释放同一 token 仍幂等返回 200。"""
    conversation_id = _create_conversation(memory_client)

    def acquire() -> str:
        response = memory_client.post(
            "/internal/lease/acquire",
            json={"userId": USER_ID, "conversationId": conversation_id, "ttlSeconds": 30},
        )
        assert response.status_code == 200
        return response.json()["token"]

    def renew(token: str):
        return memory_client.post(
            "/internal/lease/renew",
            json={"userId": USER_ID, "conversationId": conversation_id, "token": token},
        )

    def release(token: str):
        return memory_client.post(
            "/internal/lease/release",
            json={"userId": USER_ID, "conversationId": conversation_id, "token": token},
        )

    token_a = acquire()
    assert release(token_a).status_code == 200

    token_b = acquire()
    # A 已被 B 接管：旧 token 续租 409，释放虽返回 200 但不会清掉 B 的锁
    assert renew(token_a).status_code == 409
    assert release(token_a).status_code == 200
    assert renew(token_b).status_code == 200

    # 同一 token 重复释放（含租约已 idle 后）仍然幂等返回 200
    assert release(token_b).status_code == 200
    assert release(token_b).status_code == 200


def test_lease_acquire_missing_conversation_returns_404(memory_client):
    """会话不存在（或不属于该用户）时返回 404，与并发占用 409 区分。"""
    response = memory_client.post(
        "/internal/lease/acquire",
        json={"userId": USER_ID, "conversationId": uuid.uuid4().hex, "ttlSeconds": 90},
    )
    assert response.status_code == 404


def test_context_returns_message_history(memory_client):
    """已写入的用户消息应出现在 history 中，且内容原样返回。"""
    content = "phase0 上下文测试消息"
    conversation_id = _create_conversation(memory_client, messages=[("user", content)])
    response = memory_client.post(
        "/internal/context",
        json={"userId": USER_ID, "conversationId": conversation_id, "query": "上下文"},
    )
    assert response.status_code == 200
    history = response.json()["history"]
    assert isinstance(history, list)
    assert any(item["content"] == content for item in history)


def test_context_recent_limit_caps_history(memory_client):
    """recentLimit=1 时只取最后一条消息，记忆块最多再占一条 system。"""
    first = "phase0 第一条消息"
    second = "phase0 第二条消息"
    conversation_id = _create_conversation(
        memory_client,
        messages=[("user", first), ("assistant", second)],
    )
    response = memory_client.post(
        "/internal/context",
        json={
            "userId": USER_ID,
            "conversationId": conversation_id,
            "query": "任意",
            "recentLimit": 1,
        },
    )
    assert response.status_code == 200
    history = response.json()["history"]
    recent = [item for item in history if item["role"] in ("user", "assistant")]
    # 只允许一条最近消息，且必须是最后一条；不会包含更早的消息
    assert len(recent) == 1
    assert recent[0]["content"] == second
    # 可能带一条长期记忆 system 块，因此总长度不超过 2
    assert len(history) <= 2


def test_context_missing_conversation_returns_404(memory_client):
    """随机会话 id 返回 404，不区分“不存在”与“不属于该用户”。"""
    response = memory_client.post(
        "/internal/context",
        json={"userId": USER_ID, "conversationId": uuid.uuid4().hex, "query": "任意"},
    )
    assert response.status_code == 404


def test_context_cross_user_returns_404(memory_client):
    """用他人 user_id 读取会话上下文返回 404，避免越权。"""
    conversation_id = _create_conversation(memory_client, messages=[("user", "私有消息")])
    response = memory_client.post(
        "/internal/context",
        json={"userId": OTHER_USER_ID, "conversationId": conversation_id, "query": "任意"},
    )
    assert response.status_code == 404


async def _memory_block_async(user_id: int, query: str) -> str | None:
    """在 TestClient 的事件循环里直接调用 _memory_block，复用同一连接池。"""
    async with SessionLocal() as session:
        return await context_module._memory_block(session, user_id, query)


def test_context_blank_query_skips_embedding_and_search(memory_client, monkeypatch):
    """空白 query 没有召回语义：直接返回 None，不触发 embedding 与向量检索。"""
    calls: list[str] = []

    def fail_embed(*args, **kwargs):
        calls.append("embed")
        raise AssertionError("空白查询不应调用 embed_query")

    async def fail_search(*args, **kwargs):
        calls.append("search")
        raise AssertionError("空白查询不应调用 MemoryRepository.search")

    monkeypatch.setattr(context_module._embedder, "embed_query", fail_embed)
    monkeypatch.setattr(context_module.MemoryRepository, "search", fail_search)

    result = memory_client.portal.call(_memory_block_async, USER_ID, "   ")
    assert result is None
    assert calls == []
