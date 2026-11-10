"""Coordinator 调用 Memory Service 的单元测试。

被测对象：app.chat_service 的 prepare_chat / chat_events / _save_assistant。
测试边界：用假客户端替换 chat_service.memory_client，并 monkeypatch stream_agent，
全程不发真实网络请求、不连数据库；只断言参数透传、异常映射与事件补充字段。
"""

import asyncio

import httpx
import pytest

from app import chat_service
from app.chat_errors import (
    ConversationBusy,
    ConversationNotFound,
    DuplicateRequest,
    LeaseLost,
)


def _status_error(status_code: int, detail) -> httpx.HTTPStatusError:
    """构造带 request 的 HTTPStatusError，模拟 raise_for_status 的结果。"""
    request = httpx.Request("POST", "http://memory/internal/chat/prepare")
    response = httpx.Response(status_code, request=request, json={"detail": detail})
    return httpx.HTTPStatusError("内存服务返回错误", request=request, response=response)


def _prepared() -> chat_service.PreparedChat:
    """构造一个可直接用于事件流测试的 PreparedChat。"""
    return chat_service.PreparedChat(
        conversation={"id": "c1", "userId": 7, "title": "test"},
        user_message={"id": 1, "seq": 1, "role": "user", "content": "hi"},
        history=[],
        lease_token="lease-1",
    )


class FakeMemoryClient:
    """记录调用的假 Memory 客户端；异常字段非空时在对应方法抛出。"""

    def __init__(self) -> None:
        self.prepare_calls: list[dict] = []
        self.complete_calls: list[dict] = []
        self.release_calls: list[dict] = []
        self.renew_calls: list[dict] = []
        self.prepare_exc: Exception | None = None
        self.complete_exc: Exception | None = None
        self.renew_exc: Exception | None = None
        self.prepare_result = {
            "conversation": {"id": "c1", "userId": 7, "title": "test"},
            "userMessage": {"id": 1, "seq": 1, "role": "user", "content": "hi"},
            "history": [],
            "leaseToken": "lease-1",
        }
        self.complete_result = {
            "assistantMessage": {
                "id": 2,
                "conversationId": "c1",
                "seq": 2,
                "role": "assistant",
                "content": "你好",
                "status": "completed",
            },
        }

    async def prepare(self, **payload):
        self.prepare_calls.append(payload)
        if self.prepare_exc is not None:
            raise self.prepare_exc
        return self.prepare_result

    async def complete(self, **payload):
        self.complete_calls.append(payload)
        if self.complete_exc is not None:
            raise self.complete_exc
        return self.complete_result

    async def release(self, **payload):
        self.release_calls.append(payload)
        return {"ok": True}

    async def renew(self, **payload):
        self.renew_calls.append(payload)
        if self.renew_exc is not None:
            raise self.renew_exc
        return {"ok": True}


@pytest.fixture
def fake_client(monkeypatch) -> FakeMemoryClient:
    """把 chat_service 使用的模块级客户端替换为假实现。"""
    client = FakeMemoryClient()
    monkeypatch.setattr(chat_service, "memory_client", client)
    return client


async def test_prepare_chat_calls_memory_client(fake_client: FakeMemoryClient) -> None:
    """prepare_chat 透传参数并回填 PreparedChat 的各字段。"""
    prepared = await chat_service.prepare_chat(7, "hi", "c1", "cm1")

    assert fake_client.prepare_calls == [
        {
            "userId": 7,
            "message": "hi",
            "conversationId": "c1",
            "clientMessageId": "cm1",
        },
    ]
    assert prepared.conversation["id"] == "c1"
    assert prepared.user_message["id"] == 1
    assert prepared.history == []
    assert prepared.lease_token == "lease-1"
    assert prepared.lease_lost is False


async def test_prepare_chat_maps_404_to_not_found(fake_client: FakeMemoryClient) -> None:
    """会话不存在（404）映射为 ConversationNotFound。"""
    fake_client.prepare_exc = _status_error(404, "会话不存在")

    with pytest.raises(ConversationNotFound):
        await chat_service.prepare_chat(7, "hi", "c1")


async def test_prepare_chat_maps_duplicate_message(fake_client: FakeMemoryClient) -> None:
    """409 且 detail.code 为 DUPLICATE_MESSAGE 时映射为 DuplicateRequest。"""
    fake_client.prepare_exc = _status_error(
        409,
        {"code": "DUPLICATE_MESSAGE", "message": "重复的消息请求"},
    )

    with pytest.raises(DuplicateRequest) as info:
        await chat_service.prepare_chat(7, "hi", "c1", "cm1")

    assert info.value.message_id == 0


async def test_prepare_chat_maps_lease_busy(fake_client: FakeMemoryClient) -> None:
    """409 且 detail.code 为 LEASE_BUSY 时映射为 ConversationBusy。"""
    fake_client.prepare_exc = _status_error(
        409,
        {"code": "LEASE_BUSY", "message": "该会话正在生成"},
    )

    with pytest.raises(ConversationBusy):
        await chat_service.prepare_chat(7, "hi", "c1")


async def test_prepare_lease_lost_maps_to_lease_lost(fake_client: FakeMemoryClient) -> None:
    """409 且 detail.code 为 LEASE_LOST 时映射为 LeaseLost，而不是笼统的 ConversationBusy。"""
    fake_client.prepare_exc = _status_error(
        409,
        {"code": "LEASE_LOST", "message": "租约已失效"},
    )

    with pytest.raises(LeaseLost):
        await chat_service.prepare_chat(7, "hi", "c1")


async def test_chat_events_completes_and_releases(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """事件流正常结束时补充会话/消息 id、落库助手消息并释放租约。"""
    async def fake_stream_agent(message, token, history=None):
        assert message == "hi"
        assert token == "tok"
        assert history == []
        yield {"event": "start", "data": {"model": "m", "tools": 0}}
        yield {"event": "delta", "data": {"content": "你"}}
        yield {"event": "delta", "data": {"content": "好"}}
        yield {"event": "done", "data": {"answer": "你好", "steps": [{"tool": "x"}]}}

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    assert [event["event"] for event in events] == ["start", "delta", "delta", "done"]
    assert events[0]["data"]["conversation_id"] == "c1"
    assert events[0]["data"]["title"] == "test"
    assert events[0]["data"]["user_message_id"] == 1

    done = events[-1]["data"]
    assert done["assistant_message_id"] == 2
    assert done["conversation_id"] == "c1"
    assert done["user_message_id"] == 1

    assert fake_client.complete_calls == [
        {
            "userId": 7,
            "conversationId": "c1",
            "content": "你好",
            "status": "completed",
            "steps": [{"tool": "x"}],
            "leaseToken": "lease-1",
        },
    ]
    assert fake_client.release_calls == [
        {"userId": 7, "conversationId": "c1", "token": "lease-1"},
    ]


async def test_save_assistant_maps_409_to_lease_lost(fake_client: FakeMemoryClient) -> None:
    """complete 返回 409 时说明租约已被接管，映射为 LeaseLost。"""
    fake_client.complete_exc = _status_error(
        409,
        {"code": "LEASE_LOST", "message": "租约已失效"},
    )

    with pytest.raises(LeaseLost):
        await chat_service._save_assistant(
            _prepared(),
            "你好",
            steps=[],
            status="completed",
        )


async def test_chat_events_releases_on_error(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Agent 流中途抛异常：按 error 状态落库半截回答、补发 error 事件、finally 仍释放租约。"""
    async def fake_stream_agent(message, token, history=None):
        yield {"event": "start", "data": {}}
        raise RuntimeError("agent boom")

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    # 异常被吞成 error 事件，不会向上冒泡打断 SSE 连接
    assert [event["event"] for event in events] == ["start", "error"]
    assert "agent boom" in events[-1]["data"]["message"]

    assert len(fake_client.complete_calls) == 1
    assert fake_client.complete_calls[0]["status"] == "error"
    assert fake_client.complete_calls[0]["steps"] == []
    assert fake_client.complete_calls[0]["leaseToken"] == "lease-1"
    assert fake_client.release_calls == [
        {"userId": 7, "conversationId": "c1", "token": "lease-1"},
    ]


async def test_chat_events_releases_on_cancel(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """前端断连取消任务：按 aborted 状态保存已生成内容，并释放租约。"""
    streaming = asyncio.Event()

    async def fake_stream_agent(message, token, history=None):
        yield {"event": "delta", "data": {"content": "半"}}
        streaming.set()
        await asyncio.sleep(3600)
        yield {"event": "done", "data": {}}

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    async def consume() -> None:
        async for _ in chat_service.chat_events(_prepared(), "tok"):
            pass

    task = asyncio.create_task(consume())
    await streaming.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert [call["status"] for call in fake_client.complete_calls] == ["aborted"]
    assert fake_client.complete_calls[0]["content"] == "半"
    assert fake_client.release_calls == [
        {"userId": 7, "conversationId": "c1", "token": "lease-1"},
    ]


async def test_heartbeat_lease_lost(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """续租返回 409 说明租约已被接管：置 lease_lost 并退出心跳，不再续租。"""
    monkeypatch.setattr(chat_service.settings, "generation_heartbeat_seconds", 0.01)
    fake_client.renew_exc = _status_error(
        409,
        {"code": "LEASE_LOST", "message": "租约已失效"},
    )
    prepared = _prepared()

    # _heartbeat 对间隔做了 max(1, ...) 兜底，首次续租在 1s 后，故上限留 2s 防止挂死
    await asyncio.wait_for(chat_service._heartbeat(prepared), timeout=2.0)

    assert prepared.lease_lost is True
    assert fake_client.renew_calls == [
        {"userId": 7, "conversationId": "c1", "token": "lease-1"},
    ]
    # 心跳本身不落库、不释放租约，释放只由 chat_events 的 finally 负责
    assert fake_client.complete_calls == []
    assert fake_client.release_calls == []


async def test_run_chat_maps_lease_lost_event_to_exception(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """非流式对话收到 LEASE_LOST 错误事件时必须抛 LeaseLost，由 API 层映射为 409。"""
    prepared = _prepared()
    # 心跳已发现租约被接管：事件流下一次迭代就会进入 LeaseLost 分支
    prepared.lease_lost = True

    async def fake_stream_agent(message, token, history=None):
        yield {"event": "start", "data": {}}

    async def fake_prepare(*args, **kwargs):
        return prepared

    monkeypatch.setattr(chat_service, "prepare_chat", fake_prepare)
    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    with pytest.raises(LeaseLost):
        await chat_service.run_chat(7, "hi", "tok")

    # 即使租约已失效，finally 仍要尝试释放（由 Memory Service 幂等处理）
    assert fake_client.release_calls == [
        {"userId": 7, "conversationId": "c1", "token": "lease-1"},
    ]
