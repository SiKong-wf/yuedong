"""Memory Service 聊天生命周期测试：覆盖 prepare、complete、release 与后置任务投递。

被测对象：services.memory.api_chat 注册到 services.memory.main 的 /internal/chat/* 路由。
测试边界：只验证聊天三步与任务入队；记忆 CRUD、知识库与 Coordinator 代理由后续任务覆盖。
依赖：真实 PostgreSQL（会话/消息/任务读写），以及共享夹具 memory_client（关闭 worker、
提供内部 token、管理连接池生命周期）与 conftest 中哨兵用户数据的自动清理。
"""

import uuid

import pytest
from sqlalchemy import select

from app.config import settings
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


async def _list_message_roles_async(conversation_id: str) -> list[str]:
    """按 seq 返回会话内消息角色，用于断言回滚后只剩用户消息。"""
    async with SessionLocal() as session:
        rows = list(await session.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.seq),
        ))
        return [row.role for row in rows]


async def _list_jobs_async(conversation_id: str) -> list[tuple[str, dict]]:
    """返回会话关联任务的 (type, payload)，用于校验 complete 的投递结果。"""
    async with SessionLocal() as session:
        jobs = list(await session.scalars(
            select(AgentJob).where(AgentJob.conversation_id == conversation_id),
        ))
        return [(job.type, job.payload_json or {}) for job in jobs]


async def _list_message_rows_async(conversation_id: str) -> list[tuple[int, str, str | None]]:
    """按 seq 返回 (seq, role, clientMessageId)，用于校验幂等键没有跨角色串用。"""
    async with SessionLocal() as session:
        rows = list(await session.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.seq),
        ))
        return [(row.seq, row.role, row.client_message_id) for row in rows]


def _prepare(memory_client, message: str, client_message_id: str | None = None) -> dict:
    """发起 prepare 并断言成功，返回响应体（会话、用户消息与租约）。"""
    prepared = memory_client.post(
        "/internal/chat/prepare",
        json={
            "userId": USER_ID,
            "message": message,
            "conversationId": None,
            "clientMessageId": client_message_id,
        },
    )
    assert prepared.status_code == 200
    return prepared.json()


def _complete(
        memory_client,
        conversation_id: str,
        lease_token: str,
        content: str,
        client_message_id: str | None = None,
):
    """调用 complete 落库助手消息，返回响应对象供调用方断言状态码。"""
    return memory_client.post(
        "/internal/chat/complete",
        json={
            "userId": USER_ID,
            "conversationId": conversation_id,
            "content": content,
            "status": "completed",
            "steps": [],
            "leaseToken": lease_token,
            "clientMessageId": client_message_id,
        },
    )


def _release(memory_client, conversation_id: str, lease_token: str) -> None:
    """释放租约并断言成功，避免用例把会话留在 generating 状态。"""
    released = memory_client.post(
        "/internal/chat/release",
        json={"userId": USER_ID, "conversationId": conversation_id, "token": lease_token},
    )
    assert released.status_code == 200
    assert released.json() == {"ok": True}


def test_prepare_and_complete(memory_client):
    """新建会话 -> prepare 拿到租约与用户消息 -> complete 落库助手消息并投递抽取任务。"""
    body = _prepare(memory_client, "phase0 测试", "phase0-1")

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

    completed = _complete(memory_client, conversation_id, lease_token, "收到")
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

    _release(memory_client, conversation_id, lease_token)


def test_duplicate_client_message_id_returns_409(memory_client):
    """同一会话内重复的 clientMessageId 返回结构化 409，且不会写入第二条用户消息。"""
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
    # code 让 Coordinator 能区分“重复提交”，直接复用已有结果而不是报错
    assert duplicate.json()["detail"]["code"] == "DUPLICATE_MESSAGE"

    assert memory_client.portal.call(_count_messages_async, conversation_id) == 1


def test_complete_with_stale_lease_returns_409(memory_client):
    """租约 token 不匹配（已被接管或已释放）时 complete 返回结构化 409，且不写助手消息。"""
    body = _prepare(memory_client, "phase0 过期租约")
    conversation_id = body["conversation"]["id"]

    stale = _complete(
        memory_client, conversation_id, uuid.uuid4().hex, "旧请求的回答",
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "LEASE_LOST"

    # 只有 prepare 写入的那条用户消息，助手消息没有落库
    assert memory_client.portal.call(_count_messages_async, conversation_id) == 1


def test_complete_enqueues_summary_job(memory_client, monkeypatch):
    """助手消息序号每满 N 条投递一次 summary；这里把 N 调成 2 让第 2 条即触发。"""
    monkeypatch.setattr(settings, "summary_every_messages", 2)
    body = _prepare(memory_client, "phase0 摘要任务")
    conversation_id = body["conversation"]["id"]

    # 用户消息 seq=1，助手消息 seq=2，正好达到 every=2 的摘要触发点
    completed = _complete(memory_client, conversation_id, body["leaseToken"], "摘要测试回答")
    assert completed.status_code == 200
    assert completed.json()["assistantMessage"]["seq"] == 2

    jobs = memory_client.portal.call(_list_jobs_async, conversation_id)
    job_types = [job_type for job_type, _ in jobs]
    assert "memory_extract" in job_types
    assert "summary" in job_types


def test_complete_rolls_back_message_when_enqueue_fails(memory_client, monkeypatch):
    """入队失败时助手消息必须一起回滚：同事务保证重试不会产生重复助手消息。"""
    body = _prepare(memory_client, "phase0 入队失败")
    conversation_id = body["conversation"]["id"]
    lease_token = body["leaseToken"]

    async def _boom(*args, **kwargs):
        raise RuntimeError("任务入队失败")

    monkeypatch.setattr("services.memory.api_chat.JobRepository.enqueue", _boom)

    # TestClient 默认把服务端异常按原样抛出，方便断言事务未提交
    with pytest.raises(RuntimeError):
        _complete(memory_client, conversation_id, lease_token, "不会落库的回答")

    # 只有 prepare 提交的用户消息，助手消息与任务都随事务回滚
    assert memory_client.portal.call(_list_message_roles_async, conversation_id) == ["user"]
    assert memory_client.portal.call(_list_jobs_async, conversation_id) == []

    # complete 不释放租约，用例结束前手动归还，避免影响后续用例
    _release(memory_client, conversation_id, lease_token)


def test_complete_isolates_assistant_key_from_user_key(memory_client):
    """用户消息占用 `<id>:assistant` 键时，complete 仍要落库助手回答并投递抽取任务。"""
    # 用户键正好等于 complete 会派生的助手键：prepare 用 "collide:assistant" 落用户消息，
    # 随后 complete 用 "collide" 派生同一个键，旧实现会把用户行当助手回放
    body = _prepare(memory_client, "phase0 角色隔离", "collide:assistant")
    conversation_id = body["conversation"]["id"]
    lease_token = body["leaseToken"]
    assert body["userMessage"]["clientMessageId"] == "collide:assistant"
    assert body["userMessage"]["role"] == "user"

    completed = _complete(memory_client, conversation_id, lease_token, "角色隔离回答", "collide")

    assert completed.status_code == 200
    assistant = completed.json()["assistantMessage"]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == "角色隔离回答"

    rows = memory_client.portal.call(_list_message_rows_async, conversation_id)
    # 用户消息仍在且仍是 user 角色，助手消息另起一行
    assert [role for _, role, _ in rows] == ["user", "assistant"]
    assert rows[0][1] == "user"
    assert len([role for _, role, _ in rows if role == "assistant"]) == 1
    # 助手键不能复用用户行占用的键，且必须落在 varchar(36) 内
    assert rows[1][2] != "collide:assistant"
    assert len(rows[1][2]) <= 36

    extract_jobs = [
        job for job in memory_client.portal.call(_list_jobs_async, conversation_id)
        if job[0] == "memory_extract"
    ]
    assert len(extract_jobs) == 1
    assert extract_jobs[0][1] == {"assistant_message_id": assistant["id"]}

    _release(memory_client, conversation_id, lease_token)


def test_complete_is_idempotent_with_client_message_id(memory_client):
    """同一条用户消息重复 complete（超时重试）只落库一条助手消息、只投递一次抽取任务。"""
    body = _prepare(memory_client, "phase0 幂等完成", "dup-1")
    conversation_id = body["conversation"]["id"]
    lease_token = body["leaseToken"]

    first = _complete(memory_client, conversation_id, lease_token, "唯一回答", "dup-1")
    second = _complete(memory_client, conversation_id, lease_token, "唯一回答", "dup-1")

    # 重试也返回 200，且回放的是同一条助手消息（以 `:assistant` 命名空间去重）
    assert first.status_code == 200
    assert second.status_code == 200
    assistant = first.json()["assistantMessage"]
    assert second.json()["assistantMessage"]["id"] == assistant["id"]
    assert assistant["clientMessageId"] == "dup-1:assistant"

    # 用户消息 + 一条助手消息，没有重复行
    assert memory_client.portal.call(_list_message_roles_async, conversation_id) == [
        "user", "assistant",
    ]
    jobs = memory_client.portal.call(_list_jobs_async, conversation_id)
    extract_jobs = [job for job in jobs if job[0] == "memory_extract"]
    assert len(extract_jobs) == 1
    assert extract_jobs[0][1] == {"assistant_message_id": assistant["id"]}

    _release(memory_client, conversation_id, lease_token)


def test_complete_idempotent_with_uuid_client_message_id(memory_client):
    """36 位 UUID 幂等键派生助手键后会超出 varchar(36)，必须仍能落库且只写一条。"""
    client_id = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
    body = _prepare(memory_client, "phase0 uuid 幂等", client_id)
    conversation_id = body["conversation"]["id"]
    lease_token = body["leaseToken"]
    # prepare 回显幂等键，Coordinator 才能把它透传给 complete
    assert body["userMessage"]["clientMessageId"] == client_id

    first = _complete(memory_client, conversation_id, lease_token, "长键回答", client_id)
    second = _complete(memory_client, conversation_id, lease_token, "长键回答", client_id)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["assistantMessage"]["id"] == first.json()["assistantMessage"]["id"]
    assert len(first.json()["assistantMessage"]["clientMessageId"]) <= 36
    assert memory_client.portal.call(_count_messages_async, conversation_id) == 2
    jobs = memory_client.portal.call(_list_jobs_async, conversation_id)
    assert len([job for job in jobs if job[0] == "memory_extract"]) == 1

    _release(memory_client, conversation_id, lease_token)


def test_complete_writes_outbox_when_rabbit_enabled(memory_client, monkeypatch):
    """启用 RabbitMQ 时，complete 写 outbox，不再投递 memory_extract/summary job。"""
    from app.config import settings
    from app.memory.models import OutboxEvent
    from sqlalchemy import select

    monkeypatch.setattr(settings, "rabbitmq_enabled", True)
    conversation = memory_client.post(
        "/internal/conversations",
        json={"userId": 999999, "title": "outbox"},
    ).json()
    prepared = memory_client.post(
        "/internal/chat/prepare",
        json={"userId": 999999, "message": "你好", "conversationId": conversation["id"]},
    ).json()
    memory_client.post(
        "/internal/chat/complete",
        json={
            "userId": 999999,
            "conversationId": conversation["id"],
            "content": "你好",
            "status": "completed",
            "steps": [],
            "leaseToken": prepared["leaseToken"],
        },
    )

    async def _check():
        from app.db import SessionLocal
        async with SessionLocal() as session:
            rows = list(await session.scalars(
                select(OutboxEvent).where(OutboxEvent.aggregate_id == conversation["id"])
            ))
            return rows

    rows = memory_client.portal.call(_check)
    assert len(rows) == 1
    assert rows[0].event_type == "conversation.completed"
    assert rows[0].payload_json["userId"] == 999999


def test_release_frees_conversation_for_next_round(memory_client):
    """release 后租约真正释放：同一会话可以立刻开始下一轮 prepare。"""
    body = _prepare(memory_client, "phase0 释放租约")
    conversation_id = body["conversation"]["id"]
    lease_token = body["leaseToken"]

    assert _complete(memory_client, conversation_id, lease_token, "第一轮回答").status_code == 200
    _release(memory_client, conversation_id, lease_token)

    second = memory_client.post(
        "/internal/chat/prepare",
        json={
            "userId": USER_ID,
            "message": "第二轮提问",
            "conversationId": conversation_id,
            "clientMessageId": "phase0-release-2",
        },
    )
    assert second.status_code == 200
    # 上一轮已提交 2 条消息，第二轮用户消息序号顺延到 3
    assert second.json()["userMessage"]["seq"] == 3
    assert second.json()["leaseToken"] != lease_token

    _release(memory_client, conversation_id, second.json()["leaseToken"])
