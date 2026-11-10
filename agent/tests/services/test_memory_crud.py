"""Memory Service 会话/记忆/知识库接口测试：覆盖 CRUD、软删除、归档投递、记忆检索与知识检索。

被测对象：services.memory.api_memory 与 services.memory.api_knowledge 注册到
services.memory.main 的 /internal/* 路由。
测试边界：只验证接口契约与数据落库结果；归档 worker 在测试中关闭，因此归档只断言任务入队，
归档元数据读取由用例直接插入 agent_archive 行来验证；知识库检索允许返回空列表
（lifespan 的启动预热在测试中已关闭，取决于本地 knowledge_chunk 是否已入库）。
依赖：真实 PostgreSQL、本地 fastembed 模型缓存（记忆语义检索用例会真实向量化），
以及共享夹具 memory_client（内部 token、关闭 worker 与启动预热、连接池生命周期）
与 conftest 中哨兵用户数据的自动清理。
"""

import asyncio
from uuid import uuid4

from sqlalchemy import select

from app.db import SessionLocal
from app.embeddings import FastEmbedEmbeddingFunction
from app.memory.cleanup import PURGE_AFTER_ARCHIVE_KEY
from app.memory.memory_repository import MemoryRepository
from app.memory.models import AgentArchive, AgentJob, Memory, utcnow

USER_ID = 999999
OTHER_USER_ID = 999998


async def _archive_job_payloads_async(conversation_id: str) -> list[dict]:
    """返回会话关联的归档任务 payload，用于断言“删除清理”与“手动归档”的差异。"""
    async with SessionLocal() as session:
        jobs = list(await session.scalars(
            select(AgentJob).where(
                AgentJob.conversation_id == conversation_id,
                AgentJob.type == "archive_conversation",
            ),
        ))
        return [job.payload_json or {} for job in jobs]


async def _create_memory_async(user_id: int, memory_key: str, value: str) -> int:
    """直接经仓储写入一条长期记忆（不走向量化），返回记忆 id。"""
    async with SessionLocal() as session:
        memory = await MemoryRepository.upsert(
            session, user_id, memory_key, "preference", value,
        )
        await session.commit()
        return memory.id


async def _create_memory_with_embedding_async(
        user_id: int,
        memory_key: str,
        memory_type: str,
        value: str,
        canonical_key: str,
) -> int:
    """真实向量化后写入记忆，供语义检索用例使用；返回记忆 id。

    ONNX 推理放在线程里执行，与生产代码的调用方式保持一致。
    """
    embedder = FastEmbedEmbeddingFunction()
    vector = (await asyncio.to_thread(embedder, [value]))[0]
    async with SessionLocal() as session:
        memory = await MemoryRepository.upsert(
            session,
            user_id,
            memory_key,
            memory_type,
            value,
            embedding=vector,
            canonical_key=canonical_key,
        )
        await session.commit()
        return memory.id


async def _access_count_async(memory_id: int) -> int:
    """读取记忆的 access_count，用于断言候选召回不污染访问统计。"""
    async with SessionLocal() as session:
        memory = await session.get(Memory, memory_id)
        return memory.access_count or 0


async def _insert_archive_async(conversation_id: str, user_id: int) -> int:
    """直接插入一条 ready 归档清单行，返回归档 id（不发真实归档文件）。"""
    now = utcnow()
    async with SessionLocal() as session:
        archive = AgentArchive(
            conversation_id=conversation_id,
            user_id=user_id,
            snapshot_version=1,
            object_key="tenant=0/user=999999/conv/v1/messages.jsonl.gz",
            format="jsonl.gz",
            schema_version=1,
            message_count=1,
            status="ready",
            archived_at=now,
            created_at=now,
        )
        session.add(archive)
        await session.commit()
        return archive.id


def _create_conversation(memory_client, title: str = "phase0 会话") -> dict:
    """新建会话并断言成功，返回接口回显的会话对象。"""
    created = memory_client.post(
        "/internal/conversations",
        json={"userId": USER_ID, "title": title},
    )
    assert created.status_code == 200
    return created.json()


def test_conversation_create_list_rename_delete(memory_client):
    """会话：创建后出现在列表，可改名、可翻页，删除后从列表消失并投递清理型归档任务。"""
    conversation = _create_conversation(memory_client)
    conversation_id = conversation["id"]
    assert conversation["title"] == "phase0 会话"
    assert conversation["messageCount"] == 0

    listed = memory_client.get(
        "/internal/conversations",
        params={"userId": USER_ID, "limit": 50},
    )
    assert listed.status_code == 200
    assert conversation_id in [item["id"] for item in listed.json()["conversations"]]

    renamed = memory_client.patch(
        f"/internal/conversations/{conversation_id}",
        params={"userId": USER_ID},
        json={"title": "改名后的会话"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "改名后的会话"

    # 他人 user_id 改名必须 404，不暴露会话归属
    cross_user = memory_client.patch(
        f"/internal/conversations/{conversation_id}",
        params={"userId": OTHER_USER_ID},
        json={"title": "越权改名"},
    )
    assert cross_user.status_code == 404

    messages = memory_client.get(
        f"/internal/conversations/{conversation_id}/messages",
        params={"userId": USER_ID},
    )
    assert messages.status_code == 200
    assert messages.json()["conversation"]["id"] == conversation_id
    assert messages.json()["messages"] == []

    deleted = memory_client.delete(
        f"/internal/conversations/{conversation_id}",
        params={"userId": USER_ID},
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}

    after_delete = memory_client.get(
        "/internal/conversations",
        params={"userId": USER_ID},
    )
    assert conversation_id not in [item["id"] for item in after_delete.json()["conversations"]]

    # 删除必须投递带 purge_after_archive 的归档任务：归档成功后才清理数据库
    payloads = memory_client.portal.call(_archive_job_payloads_async, conversation_id)
    assert payloads == [{PURGE_AFTER_ARCHIVE_KEY: True}]

    # 重复删除（已软删除）按 404 处理，与旧接口口径一致
    again = memory_client.delete(
        f"/internal/conversations/{conversation_id}",
        params={"userId": USER_ID},
    )
    assert again.status_code == 404


def test_manual_archive_enqueues_job_without_purge(memory_client):
    """手动归档：未归档时查询 404；归档只入队空 payload 任务，接口回显 jobId。"""
    conversation_id = _create_conversation(memory_client, title="phase0 归档")["id"]

    missing = memory_client.get(
        f"/internal/conversations/{conversation_id}/archive",
        params={"userId": USER_ID},
    )
    assert missing.status_code == 404

    archived = memory_client.post(
        f"/internal/conversations/{conversation_id}/archive",
        json={"userId": USER_ID},
    )
    assert archived.status_code == 200
    body = archived.json()
    assert body["ok"] is True
    assert body["jobId"]

    # userId 也支持 query 形式，方便 GET 风格的调用方复用
    archived_by_query = memory_client.post(
        f"/internal/conversations/{conversation_id}/archive",
        params={"userId": USER_ID},
    )
    assert archived_by_query.status_code == 200

    payloads = memory_client.portal.call(_archive_job_payloads_async, conversation_id)
    # 手动归档不带清理标记：只归档、不删库
    assert payloads == [{}, {}]

    missing_user = memory_client.post(
        f"/internal/conversations/{conversation_id}/archive",
        json={},
    )
    assert missing_user.status_code == 422


def test_memory_list_search_keys_and_delete(memory_client):
    """记忆：列表只含 active，keys/search 返回紧凑结构，删除后列表不再包含且重复删除 404。"""
    memory_id = memory_client.portal.call(
        _create_memory_async, USER_ID, "phase0_crud_key", "喜欢晨跑",
    )

    listed = memory_client.get("/internal/memories", params={"userId": USER_ID})
    assert listed.status_code == 200
    memories = listed.json()["memories"]
    assert any(item["id"] == memory_id and item["key"] == "phase0_crud_key" for item in memories)

    searched = memory_client.post(
        "/internal/memory/search",
        json={"userId": USER_ID, "query": "晨跑", "topK": 3},
    )
    assert searched.status_code == 200
    assert isinstance(searched.json()["memories"], list)

    keys = memory_client.get("/internal/memory/keys", params={"userId": USER_ID})
    assert keys.status_code == 200
    key_rows = keys.json()["keys"]
    # keys 也是驼峰结构，与其余内部接口保持一致（canonical 为空时回退到原始 key）
    assert any(
        item["key"] == "phase0_crud_key"
        and item["canonicalKey"] == "phase0_crud_key"
        and item["type"] == "preference"
        for item in key_rows
    )
    assert all(set(item) == {"canonicalKey", "key", "type"} for item in key_rows)

    deleted = memory_client.delete(
        f"/internal/memories/{memory_id}",
        params={"userId": USER_ID},
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}

    after_delete = memory_client.get("/internal/memories", params={"userId": USER_ID})
    assert all(item["id"] != memory_id for item in after_delete.json()["memories"])

    again = memory_client.delete(
        f"/internal/memories/{memory_id}",
        params={"userId": USER_ID},
    )
    assert again.status_code == 404


def test_memory_search_uses_track_access_false(memory_client, monkeypatch):
    """候选召回必须显式传 track_access=False。

    这是唯一真正校验该约定的用例：search_memory 不提交 session，ORM 里的访问计数改动会被
    回滚，因此“读 access_count 仍为 0”无法证伪；这里直接截获传给仓储的实参，改动即失败。
    假仓储返回空列表，避免依赖向量化与库内数据。
    """
    import services.memory.api_memory as memory_api

    captured = {}

    async def fake_search(*args, **kwargs):
        captured["track_access"] = kwargs.get("track_access")
        return []

    monkeypatch.setattr(memory_api.MemoryRepository, "search", fake_search)
    response = memory_client.post(
        "/internal/memory/search",
        json={"userId": 999999, "query": "膝盖", "topK": 5},
    )
    assert response.status_code == 200
    assert response.json() == {"memories": []}
    assert captured["track_access"] is False


def test_memory_search_returns_camel_case_without_touching_access_stats(
        memory_client, test_user_id,
):
    """语义检索：真实向量化后能召回该记忆，返回驼峰字段，且不增加访问次数。

    access_count 断言只是补充检查：search_memory 不提交 session，计数即便被改动也会回滚，
    所以“召回不写访问统计”的强校验由 test_memory_search_uses_track_access_false 承担。
    """
    value = "膝盖有伤，避免跑步"
    memory_id = memory_client.portal.call(
        _create_memory_with_embedding_async,
        test_user_id,
        "knee_injury",
        "constraint",
        value,
        "constraint.knee_injury",
    )

    searched = memory_client.post(
        "/internal/memory/search",
        json={"userId": test_user_id, "query": value, "topK": 3},
    )
    assert searched.status_code == 200
    memories = searched.json()["memories"]
    assert memories

    first = memories[0]
    assert first["canonicalKey"] == "constraint.knee_injury"
    assert first["key"] == "knee_injury"
    assert first["type"] == "constraint"
    # 检索结果统一驼峰，不再暴露仓储层的 snake_case
    assert set(first) == {
        "id",
        "type",
        "key",
        "canonicalKey",
        "value",
        "confidence",
        "validFrom",
        "expiresAt",
        "distance",
        "score",
    }
    # track_access=False：候选召回不能污染访问频率排序
    assert memory_client.portal.call(_access_count_async, memory_id) == 0


def test_archive_metadata_returns_camel_case(memory_client, test_user_id):
    """归档元数据：存在 ready 快照时返回 200，字段为前端使用的驼峰结构。"""
    conversation_id = _create_conversation(memory_client, title="phase0 归档元数据")["id"]
    archive_id = memory_client.portal.call(
        _insert_archive_async, conversation_id, test_user_id,
    )

    response = memory_client.get(
        f"/internal/conversations/{conversation_id}/archive",
        params={"userId": test_user_id},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == archive_id
    assert body["conversationId"] == conversation_id
    assert body["snapshotVersion"] == 1
    assert body["objectKey"] == "tenant=0/user=999999/conv/v1/messages.jsonl.gz"
    assert body["format"] == "jsonl.gz"
    assert body["schemaVersion"] == 1
    assert body["messageCount"] == 1
    assert body["status"] == "ready"
    # 不泄漏仓储层 snake_case 字段
    assert "object_key" not in body
    assert "snapshot_version" not in body


def test_forget_preview_returns_candidates_and_auto_delete(memory_client):
    """forget 预览返回候选、autoDeleteMemoryId 与策略；确认删除走 /internal/memory/forget。"""
    memory_id = memory_client.portal.call(
        _create_memory_async, USER_ID, "phase0_forget_key", "早睡",
    )

    preview = memory_client.post(
        "/internal/memory/forget-preview",
        json={"userId": USER_ID, "query": "忘掉早睡"},
    )
    assert preview.status_code == 200
    body = preview.json()
    assert isinstance(body["candidates"], list)
    assert "autoDeleteMemoryId" in body
    assert "strategy" in body
    # 精确命中 value 时允许自动删除，预览里应把候选 id 指向刚写入的记忆
    assert any(item["id"] == memory_id for item in body["candidates"])

    confirmed = memory_client.post(
        "/internal/memory/forget",
        json={"userId": USER_ID, "memoryId": memory_id},
    )
    assert confirmed.status_code == 200
    assert confirmed.json() == {"ok": True}

    missing = memory_client.post(
        "/internal/memory/forget",
        json={"userId": USER_ID, "memoryId": memory_id},
    )
    assert missing.status_code == 404


def test_knowledge_search_returns_chunks(memory_client):
    """知识库检索返回 chunks 列表；本地未入库时允许为空，有结果时校验字段结构。"""
    response = memory_client.post(
        "/internal/knowledge/search",
        json={"query": "训练", "topK": 3},
    )
    assert response.status_code == 200
    chunks = response.json()["chunks"]
    assert isinstance(chunks, list)
    assert len(chunks) <= 3
    for chunk in chunks:
        assert set(chunk) == {"content", "source", "distance"}


def test_missing_conversation_returns_404(memory_client):
    """随机会话 id 的读取/删除返回 404，不区分“不存在”与“不属于该用户”。"""
    conversation_id = uuid4().hex
    messages = memory_client.get(
        f"/internal/conversations/{conversation_id}/messages",
        params={"userId": USER_ID},
    )
    assert messages.status_code == 404

    deleted = memory_client.delete(
        f"/internal/conversations/{conversation_id}",
        params={"userId": USER_ID},
    )
    assert deleted.status_code == 404
