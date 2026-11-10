"""Memory Service 聊天生命周期测试：覆盖 prepare、complete、release 与后置任务投递。

被测对象：services.memory.api_chat 注册到 services.memory.main 的 /internal/chat/* 路由。
测试边界：只验证聊天三步与任务入队；记忆 CRUD、知识库与 Coordinator 代理由后续任务覆盖。
依赖：真实 PostgreSQL（会话/消息/任务读写），以及共享夹具 memory_client（关闭 worker、
提供内部 token、管理连接池生命周期）与 conftest 中哨兵用户数据的自动清理。
"""

import uuid

from sqlalchemy import select

from app.db import SessionLocal
from app.memory.models import AgentJob, Message

USER_ID = 999999


async def _count_messages_async(conversation_id: str) -> int:
    """统计会话内消息条数，用于断言重复/失效请求没有写入新消息。"""
    async with SessionLocal() as session:
        rows = list(await session.scalars(
            select(Message.id).where(Message.conversation_id == conversation_id),
        ))
        return len(rows)


async def _list_jobs_async(conversation_id: str) -> list[tuple[str, dict]]:
    """返回会话关联任务的 (type, payload)，用于校验 complete 的投递结果。"""
    async with SessionLocal() as session:
        jobs = list(await session.scalars(
            select(AgentJob).where(AgentJob.conversation_id == conversation_id),
        ))
        return [(job.type, job.payload_json or {}) for job in jobs]


def test_prepare_and_complete(memory_client):
    """新建会话 -> prepare 拿到租约与用户消息 -> complete 落库助手消息并投递抽取任务。"""
    prepared = memory_client.post(
        "/internal/chat/prepare",
        json={
            "userId": USER_ID,
            "message": "phase0 测试",
            "conversationId": None,
            "clientMessageId": "phase0-1",
        },
    )
    assert prepared.status_code == 200
    body = prepared.json()

    conversation = body["conversation"]
    conversation_id = conversation["id"]
    assert conversation["userId"] == USER_ID
    # 标题来自首条消息，方便前端列表直接展示
    assert conversation["title"] == "phase0 测试"

    user_message = body["userMessage"]
    assert user_message["conversationId"] == conversation_id
    assert user_message["seq"] == 1
    assert user_message["role"] == "user"
    assert user_message["content"] == "phase0 测试"
    assert user_message["status"] == "completed"

    # 首次对话没有历史消息，history 至少是列表（可能带长期记忆 system 块）
    assert isinstance(body["history"], list)
    lease_token = body["leaseToken"]
    assert lease_token

    completed = memory_client.post(
        "/internal/chat/complete",
        json={
            "userId": USER_ID,
            "conversationId": conversation_id,
            "content": "收到",
            "status": "completed",
            "steps": [],
            "leaseToken": lease_token,
            "clientMessageId": None,
        },
    )
    assert completed.status_code == 200
    assistant = completed.json()["assistantMessage"]
    assert assistant["conversationId"] == conversation_id
    assert assistant["seq"] == 2
    assert assistant["role"] == "assistant"
    assert assistant["content"] == "收到"
    assert assistant["status"] == "completed"

    # 每条助手消息都应投递一条记忆抽取任务，payload 指向刚写入的助手消息
    jobs = memory_client.portal.call(_list_jobs_async, conversation_id)
    assert ("memory_extract", {"assistant_message_id": assistant["id"]}) in jobs

    released = memory_client.post(
        "/internal/chat/release",
        json={"userId": USER_ID, "conversationId": conversation_id, "token": lease_token},
    )
    assert released.status_code == 200
    assert released.json() == {"ok": True}


def test_duplicate_client_message_id_returns_409(memory_client):
    """同一会话内重复的 clientMessageId 返回 409，且不会写入第二条用户消息。"""
    payload = {
        "userId": USER_ID,
        "message": "phase0 重复提交",
        "conversationId": None,
        "clientMessageId": "phase0-dup",
    }
    first = memory_client.post("/internal/chat/prepare", json=payload)
    assert first.status_code == 200
    conversation_id = first.json()["conversation"]["id"]

    duplicate = memory_client.post(
        "/internal/chat/prepare",
        json={**payload, "conversationId": conversation_id},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "重复的消息请求"

    assert memory_client.portal.call(_count_messages_async, conversation_id) == 1


def test_complete_with_stale_lease_returns_409(memory_client):
    """租约 token 不匹配（已被接管或已释放）时 complete 返回 409，且不写助手消息。"""
    prepared = memory_client.post(
        "/internal/chat/prepare",
        json={"userId": USER_ID, "message": "phase0 过期租约", "conversationId": None},
    )
    assert prepared.status_code == 200
    conversation_id = prepared.json()["conversation"]["id"]

    stale = memory_client.post(
        "/internal/chat/complete",
        json={
            "userId": USER_ID,
            "conversationId": conversation_id,
            "content": "旧请求的回答",
            "status": "completed",
            "steps": [],
            "leaseToken": uuid.uuid4().hex,
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == "租约已失效"

    # 只有 prepare 写入的那条用户消息，助手消息没有落库
    assert memory_client.portal.call(_count_messages_async, conversation_id) == 1
