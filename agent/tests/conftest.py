"""测试共享夹具：统一 Memory Service 的鉴权头、事件循环/连接池生命周期与测试用户清理。

用 with 持有 TestClient，保证同一测试内所有请求复用同一个事件循环；退出前在同一循环里
dispose 连接池，否则 asyncpg 连接会绑定到已关闭的循环，污染下一个测试。把这段隔离放在
共享夹具里，用例文件不再各自管理 TestClient，避免测试执行顺序影响结果。

另提供哨兵用户（999999/999998）的自动化清理：任务、摘要、审计、历史、消息、会话、记忆
全部硬删，断言失败也不会残留脏数据；outbox 与消费幂等表没有 user_id，整体清空。清理只
对使用 memory_client 的用例生效，不影响纯逻辑测试。
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.config import settings
from app.db import SessionLocal, engine
from app.memory.models import (
    AgentArchive,
    AgentJob,
    ConsumerEvent,
    Conversation,
    ConversationSummary,
    Memory,
    MemoryDecision,
    MemoryHistory,
    Message,
    OutboxEvent,
)
from services.memory.main import app as memory_app

# 只清理这两个哨兵用户，避免误删本地真实数据
CLEANUP_USER_IDS = (999999, 999998)


@pytest.fixture
def test_user_id() -> int:
    return 999999


@pytest.fixture
def memory_client(monkeypatch):
    """带内部 token 的 Memory Service 测试客户端，退出时释放共享连接池。

    同时关闭进程内记忆 worker 与知识库启动预热：否则 TestClient 进入 lifespan 后会真的
    调用 LLM 跑抽取任务、或后台跑 ONNX 向量化，既慢又污染测试结论。
    """
    monkeypatch.setattr(settings, "internal_token", "secret")
    monkeypatch.setattr(settings, "memory_worker_enabled", False)
    monkeypatch.setattr(settings, "knowledge_ingest_on_startup", False)
    with TestClient(memory_app, headers={"X-Internal-Token": "secret"}) as client:
        yield client
        client.portal.call(engine.dispose)


async def _cleanup_test_users_async() -> None:
    """按外键安全顺序硬删哨兵用户的全部测试数据。

    顺序：任务 -> 归档 -> 摘要 -> 抽取审计 -> 记忆历史 -> 消息 -> 会话 -> 记忆。记忆历史与
    审计依赖记忆/消息 id，故放在记忆本体之前；归档与会话之间没有外键，先删归档再删会话，
    避免归档清单指向已删会话；会话被消息引用，故放在消息之后。
    """
    async with SessionLocal() as session:
        # outbox 与消费幂等表没有 user_id，无法按用户过滤，测试库中整体清空
        await session.execute(delete(ConsumerEvent))
        await session.execute(delete(OutboxEvent))
        for model in (
                AgentJob,
                AgentArchive,
                ConversationSummary,
                MemoryDecision,
                MemoryHistory,
                Message,
                Conversation,
                Memory,
        ):
            await session.execute(
                delete(model).where(model.user_id.in_(CLEANUP_USER_IDS)),
            )
        await session.commit()


@pytest.fixture(autouse=True)
def cleanup_memory_test_users(request):
    """使用 memory_client 的用例结束后清理哨兵用户数据。

    通过 fixturenames 判断而不是强制依赖 memory_client，避免纯逻辑测试（如 test_harness）
    被拖去连数据库；清理发生在 memory_client 的 dispose 之前，复用同一个事件循环。
    """
    if "memory_client" not in request.fixturenames:
        yield
        return
    client = request.getfixturevalue("memory_client")
    yield
    client.portal.call(_cleanup_test_users_async)
