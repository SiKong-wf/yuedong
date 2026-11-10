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
from app.routing import RouteDecision
from app.safety_guard import conservative_safety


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
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("legacy"))

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    assert [event["event"] for event in events] == [
        "start", "route", "agent_status", "delta", "delta", "agent_status", "done",
    ]
    assert events[0]["data"]["conversation_id"] == "c1"
    assert events[0]["data"]["title"] == "test"
    assert events[0]["data"]["user_message_id"] == 1
    assert events[1]["data"]["route"] == "legacy"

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
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("legacy"))

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    # 异常被吞成 error 事件，不会向上冒泡打断 SSE 连接
    assert [event["event"] for event in events] == [
        "start", "route", "agent_status", "error",
    ]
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
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("legacy"))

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
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("legacy"))

    with pytest.raises(LeaseLost):
        await chat_service.run_chat(7, "hi", "tok")

    # 即使租约已失效，finally 仍要尝试释放（由 Memory Service 幂等处理）
    assert fake_client.release_calls == [
        {"userId": 7, "conversationId": "c1", "token": "lease-1"},
    ]


class FakeDataClient:
    """记录调用并可预置结果/异常的 Data 专家替身。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result = {
            "available": True,
            "summary": "今日运动积分 20，签到积分 5。",
            "facts": [],
            "toolCalls": [{"tool": "get_today_points", "status": "ok"}],
            "latencyMs": 5,
        }
        self.error: Exception | None = None

    async def query(self, **payload):
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.result


class FakeGeneralClient:
    """按顺序回放结果或异常的 General 专家替身。"""

    def __init__(self, results: list[dict | Exception]) -> None:
        self.results = list(results)
        self.calls: list[dict] = []

    async def answer(self, **payload):
        self.calls.append(payload)
        item = self.results.pop(0) if self.results else {"answer": "默认回答"}
        if isinstance(item, Exception):
            raise item
        return item


class FakeSafetyClient:
    """记录调用并可预置 SafetyResult 的替身。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result = {
            "allowed": True,
            "riskLevel": "medium",
            "constraints": ["避免跑步"],
            "blockedReasons": [],
            "safeAlternatives": ["游泳"],
            "sources": [],
        }
        self.error: Exception | None = None

    async def review(self, **payload):
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.result


class FakeTrainingClient:
    """记录调用并可预置 TrainingResult 的替身。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result = {
            "plan": "周一游泳 30 分钟，周三骑行 40 分钟。",
            "rationale": "低冲击，符合膝盖限制。",
            "sources": ["memory:constraint.knee"],
            "respectsConstraints": True,
            "latencyMs": 20,
        }
        self.error: Exception | None = None

    async def plan(self, **payload):
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.result


async def _route(route: str) -> RouteDecision:
    return RouteDecision(route, route == "training", route in ("safety", "training"), "测试", "rule")


async def test_data_route_calls_expert_and_saves(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """data 路由：调用 Data Expert、输出 route/agent_status/delta/done 并落库。"""
    fake_data = FakeDataClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("data"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    names = [event["event"] for event in events]
    assert names == ["start", "route", "agent_status", "agent_status", "delta", "done"]
    assert events[1]["data"]["route"] == "data"
    assert events[4]["data"]["content"].startswith("今日运动积分")
    done = events[-1]["data"]
    assert done["route"] == "data"
    assert done["assistant_message_id"] == 2
    assert done["expert_statuses"][0]["agent"] == "data"

    assert fake_data.calls == [
        {
            "user_id": 7,
            "query": "hi",
            "conversation_brief": "",
            "token": "tok",
        },
    ]
    assert fake_client.complete_calls[0]["content"].startswith("今日运动积分")


async def test_data_route_falls_back_to_legacy_on_transport_error(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Data 客户端异常时回退单 Agent，保证用户仍能得到回答。"""
    fake_data = FakeDataClient()
    fake_data.error = httpx.ConnectError("data down")
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("data"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)

    async def fake_stream_agent(message, token, history=None, **kwargs):
        yield {"event": "start", "data": {"model": "m", "tools": 1}}
        yield {"event": "delta", "data": {"content": "兜底回答"}}
        yield {"event": "done", "data": {"answer": "兜底回答", "steps": []}}

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"] == "兜底回答"
    assert done["route"] == "data"
    assert any(item["agent"] == "legacy" for item in done["expert_statuses"])
    assert fake_client.complete_calls[0]["content"] == "兜底回答"


async def test_general_route_supplements_data_once(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """General 返回 needsData 时补调 Data 一次，再把结果交回 General。"""
    fake_data = FakeDataClient()
    fake_general = FakeGeneralClient([
        {"answer": "需要先查积分", "needsData": True, "needsSafety": False, "sources": []},
        {"answer": "你的今日积分是 25。", "needsData": False, "needsSafety": False, "sources": []},
    ])
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "general_client", fake_general)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"] == "你的今日积分是 25。"
    assert len(fake_general.calls) == 2
    assert fake_general.calls[1]["data_result"] == fake_data.result
    assert len(fake_data.calls) == 1


async def test_general_route_stops_after_one_supplement(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """第二次仍 needsData 时不再第三次调用，直接使用第二次回答。"""
    fake_general = FakeGeneralClient([
        {"answer": "需要数据", "needsData": True},
        {"answer": "还是没有数据，但先给你一般建议。", "needsData": True},
    ])
    fake_data = FakeDataClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "general_client", fake_general)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    assert len(fake_general.calls) == 2
    assert events[-1]["data"]["answer"] == "还是没有数据，但先给你一般建议。"


async def test_data_unavailable_returns_partial_without_legacy(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Data 返回 available=false 时给部分回答，不再回退单 Agent 重复查询。"""
    fake_data = FakeDataClient()
    fake_data.result = {
        "available": False,
        "summary": "暂时无法查询你的运动数据，请稍后再试。",
        "facts": [],
        "toolCalls": [],
        "latencyMs": 3,
    }
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("data"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)

    async def fail_stream_agent(*args, **kwargs):
        raise AssertionError("available=false 时不应回退单 Agent")
        yield  # pragma: no cover

    monkeypatch.setattr(chat_service, "stream_agent", fail_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"].startswith("暂时无法查询")
    assert done["expert_statuses"][0]["status"] == "failed"
    assert fake_client.complete_calls[0]["status"] == "completed"


async def test_general_transport_error_falls_back_to_legacy(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """General 传输异常时回退单 Agent，避免用户拿不到任何回答。"""
    fake_general = FakeGeneralClient([httpx.ConnectError("general down")])
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "general_client", fake_general)

    async def fake_stream_agent(message, token, history=None, **kwargs):
        yield {"event": "start", "data": {}}
        yield {"event": "done", "data": {"answer": "legacy fallback", "steps": []}}

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"] == "legacy fallback"
    assert any(item["agent"] == "general" and item["status"] == "failed"
               for item in done["expert_statuses"])
    assert any(item["agent"] == "legacy" for item in done["expert_statuses"])


async def test_safety_route_calls_safety_and_returns_answer(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """safety 路由：只调用 Safety，返回安全文案并落库。"""
    fake_safety = FakeSafetyClient()
    fake_data = FakeDataClient()
    fake_training = FakeTrainingClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("safety"))
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "可以进行" in done["answer"]
    assert "避免跑步" in done["answer"]
    assert len(fake_safety.calls) == 1
    assert fake_data.calls == []
    assert fake_training.calls == []


async def test_safety_veto_skips_training(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Safety allowed=false 时一票否决，不再调用 Training。"""
    fake_safety = FakeSafetyClient()
    fake_safety.result = {
        "allowed": False,
        "riskLevel": "high",
        "constraints": ["避免跑步"],
        "blockedReasons": ["膝关节急性疼痛"],
        "safeAlternatives": ["游泳"],
        "sources": [],
    }
    fake_data = FakeDataClient()
    fake_training = FakeTrainingClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("training"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "暂不建议" in done["answer"]
    assert "膝关节急性疼痛" in done["answer"]
    assert fake_training.calls == []
    assert any(item["agent"] == "safety" and item["status"] == "ok"
               for item in done["expert_statuses"])


async def test_training_route_calls_data_safety_then_training(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """training 路由：Data + Safety 后调用 Training，并把两边结果传过去。"""
    fake_data = FakeDataClient()
    fake_safety = FakeSafetyClient()
    fake_training = FakeTrainingClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("training"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "周一游泳" in done["answer"]
    assert len(fake_data.calls) == 1
    assert len(fake_safety.calls) == 1
    assert len(fake_training.calls) == 1
    assert fake_training.calls[0]["data_result"] == fake_data.result
    assert fake_training.calls[0]["safety_result"] == fake_safety.result
    assert any(item["agent"] == "training" for item in done["expert_statuses"])


async def test_training_plan_violation_is_discarded(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Training 声称合规但包含禁用动作时，Coordinator 最终检查必须丢弃计划。"""
    fake_data = FakeDataClient()
    fake_safety = FakeSafetyClient()
    fake_training = FakeTrainingClient()
    fake_training.result = {
        "plan": "周一跑步 5 公里。",
        "rationale": "提升心肺",
        "sources": [],
        "respectsConstraints": True,
        "latencyMs": 20,
    }
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("training"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "周一跑步 5 公里" not in done["answer"]
    assert "暂不建议" not in done["answer"]
    assert "避免跑步" in done["answer"]
    assert any(item["agent"] == "training" and item["status"] == "failed"
               for item in done["expert_statuses"])


async def test_safety_transport_error_is_conservative(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Safety 服务不可用时返回保守拒答，而不是回退普通单 Agent。"""
    fake_safety = FakeSafetyClient()
    fake_safety.error = httpx.ConnectError("safety down")
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("safety"))
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "暂不建议" in done["answer"]
    assert "安全评估服务不可用" in done["answer"]
    # 兜底结果本身默认不允许，文案与 safety_guard 保持一致
    assert conservative_safety()["allowed"] is False
    assert any(item["agent"] == "safety" and item["status"] == "failed"
               for item in done["expert_statuses"])


async def test_general_needs_safety_calls_safety_then_general(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """General 判定 needsSafety 时补调 Safety，再带结果回答。"""
    fake_general = FakeGeneralClient([
        {"answer": "需要安全评估", "needsData": False, "needsSafety": True},
        {"answer": "可以做游泳和骑行，避免跑步。", "needsData": False, "needsSafety": False},
    ])
    fake_safety = FakeSafetyClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "general_client", fake_general)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"] == "可以做游泳和骑行，避免跑步。"
    assert len(fake_general.calls) == 2
    assert fake_general.calls[1]["safety_result"] == fake_safety.result
    assert len(fake_safety.calls) == 1


async def test_general_needs_safety_veto_returns_safety_answer(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """General 需要安全评估且 Safety 否决时，直接返回安全文案，不再调 General。"""
    fake_general = FakeGeneralClient([
        {"answer": "需要安全评估", "needsData": False, "needsSafety": True},
    ])
    fake_safety = FakeSafetyClient()
    fake_safety.result = {
        "allowed": False,
        "riskLevel": "high",
        "constraints": ["避免跑步"],
        "blockedReasons": ["急性疼痛"],
        "safeAlternatives": ["游泳"],
        "sources": [],
    }
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "general_client", fake_general)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "暂不建议" in done["answer"]
    assert len(fake_general.calls) == 1
