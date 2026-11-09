"""canonical_key / 混合召回 / forget 候选召回冒烟测试。

不调用 LLM，只验证数据库和纯函数：
1. user_name -> profile.name，重复写入只更新一行
2. 抽取上下文包含目标老记忆，且不更新 access_count
3. forget 能通过 alias / value / 歧义 / not found 返回正确候选

测试用户 999999 / 999998，结束后清理数据。
"""

import asyncio
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal
from app.embeddings import FastEmbedEmbeddingFunction
from app.memory.canonical import resolve_canonical_key
from app.memory.extractor import build_extraction_memory_context, extract_memories
from app.memory.forget import resolve_forget_candidates
from app.memory.memory_repository import MemoryRepository
from app.memory.models import (
    Conversation,
    ConversationSummary,
    Memory,
    MemoryDecision,
    MemoryHistory,
    Message,
    utcnow,
)
from app.memory.repository import ConversationRepository, MessageRepository

UID = 999999
EMPTY_UID = 999998


async def cleanup() -> None:
    async with SessionLocal() as session:
        for uid in (UID, EMPTY_UID):
            await session.execute(delete(MemoryHistory).where(MemoryHistory.user_id == uid))
            await session.execute(delete(MemoryDecision).where(MemoryDecision.user_id == uid))
            await session.execute(delete(Memory).where(Memory.user_id == uid))
            await session.execute(delete(Message).where(Message.user_id == uid))
            await session.execute(delete(ConversationSummary).where(ConversationSummary.user_id == uid))
            await session.execute(delete(Conversation).where(Conversation.user_id == uid))
        await session.commit()


async def main() -> None:
    await cleanup()
    embedder = FastEmbedEmbeddingFunction()
    try:
        # 1. canonical_key + 别名
        async with SessionLocal() as session:
            canonical, source = await resolve_canonical_key(session, "profile", "user_name")
            assert canonical == "profile.name" and source == "alias", (canonical, source)
            fallback, fallback_source = await resolve_canonical_key(session, "goal", "marathon_sub3")
            assert fallback == "goal.marathon_sub3" and fallback_source == "fallback"
            weekly, weekly_source = await resolve_canonical_key(
                session, "constraint", "max_training_sessions_per_week",
            )
            assert weekly == "constraint.max_weekly_training_sessions"
            assert weekly_source == "alias"
            nickname, nickname_source = await resolve_canonical_key(
                session, "profile", "nickname",
            )
            assert nickname == "profile.name" and nickname_source == "alias"

            first = await MemoryRepository.upsert(
                session, UID, "name", "profile", "张三",
                confidence=0.9, canonical_key=canonical, canonical_source=source,
            )
            second = await MemoryRepository.upsert(
                session, UID, "user_name", "profile", "张三丰",
                confidence=0.92, canonical_key=canonical, canonical_source=source,
            )
            third = await MemoryRepository.upsert(
                session, UID, "nickname", "profile", "张三丰",
                confidence=0.92, canonical_key=canonical, canonical_source="alias",
            )
            await session.commit()
            assert first.id == second.id == third.id
            count = int(await session.scalar(
                select(func.count()).select_from(Memory).where(
                    Memory.user_id == UID,
                    Memory.canonical_key == "profile.name",
                    Memory.status == "active",
                )
            ) or 0)
            assert count == 1, f"expected 1 canonical row, got {count}"
            refreshed = await session.get(Memory, first.id)
            assert refreshed.version == 3 and refreshed.value == "张三丰"
            keys = await MemoryRepository.list_keys(session, UID)
            assert any(item["canonical_key"] == "profile.name" for item in keys)
        print("PASS canonical: alias + update + list_keys")

        # 2. 混合召回：target 建得最早，不在最近 5 条，但应被相关召回
        async with SessionLocal() as session:
            target_value = "膝盖有伤，避免跑步和深蹲"
            target_vector = (await asyncio.to_thread(embedder, [target_value]))[0]
            target = await MemoryRepository.upsert(
                session, UID, "knee_injury", "constraint",
                target_value,
                embedding=target_vector,
                confidence=0.95,
                canonical_key="constraint.knee_injury",
                canonical_source="alias",
            )
            target.updated_at = utcnow() - timedelta(days=30)
            await session.flush()

            values = [f"测试记忆{i}：每周训练{i % 5 + 1}次" for i in range(25)]
            vectors = (await asyncio.to_thread(embedder, values))
            for index, (value, vector) in enumerate(zip(values, vectors)):
                await MemoryRepository.upsert(
                    session, UID, f"test_memory_{index}", "preference", value,
                    embedding=vector, confidence=0.8,
                    canonical_key=f"preference.test_memory_{index}",
                    canonical_source="fallback",
                )
            await session.commit()

            before_access = target.access_count or 0
            context = await build_extraction_memory_context(
                session, UID, "膝盖又疼了，训练要注意什么", embedder,
            )
            assert "constraint.knee_injury" in context["keys"]
            assert "膝盖有伤" in context["relevant"], context["relevant"][:500]
            assert "膝盖有伤" not in context["recent"], "target should not be in recent 5"
            refreshed = await session.get(Memory, target.id)
            assert (refreshed.access_count or 0) == before_access, "extraction recall must not update access stats"
        print("PASS hybrid recall: old target in relevant, not recent, access stats untouched")

        # 3. forget：alias 精确命中
        async with SessionLocal() as session:
            resolution = await resolve_forget_candidates(
                session, UID, "忘掉膝盖受伤", model_key="knee_pain",
            )
            assert resolution.auto_delete_memory_id is not None
            assert resolution.strategy == "alias"
            assert resolution.candidates[0].canonical_key == "constraint.knee_injury"
        print("PASS forget alias:", resolution.auto_delete_memory_id)

        # 3b. 模型给了一个存在但无关的 key：不能自动删，必须让用户确认
        async with SessionLocal() as session:
            await MemoryRepository.upsert(
                session, UID, "occupation", "profile", "教练",
                confidence=0.9,
                canonical_key="profile.occupation",
                canonical_source="alias",
            )
            await session.commit()
            resolution = await resolve_forget_candidates(
                session, UID, "忘掉膝盖受伤", model_key="occupation",
            )
            assert resolution.auto_delete_memory_id is None, "wrong key must not auto delete"
            assert resolution.candidates
        print("PASS forget safety: wrong existing key requires confirmation")

        # 4. forget：value 精确命中
        async with SessionLocal() as session:
            resolution = await resolve_forget_candidates(
                session, UID, "忘掉张三丰",
            )
            assert resolution.auto_delete_memory_id is not None
            assert resolution.strategy == "value"
            assert resolution.candidates[0].canonical_key == "profile.name"
        print("PASS forget value:", resolution.auto_delete_memory_id)

        # 5. forget：同一 value 多条 -> 歧义，不能自动删
        async with SessionLocal() as session:
            for index in range(2):
                await MemoryRepository.upsert(
                    session, UID, f"same_value_{index}", "preference", "相同测试值",
                    confidence=0.8,
                    canonical_key=f"preference.same_value_{index}",
                    canonical_source="fallback",
                )
            await session.commit()
            resolution = await resolve_forget_candidates(
                session, UID, "忘掉相同测试值",
            )
            assert resolution.auto_delete_memory_id is None
            assert len(resolution.candidates) >= 2
        print("PASS forget ambiguous:", len(resolution.candidates), "candidates")

        # 6. forget：没有任何记忆的用户 -> not found
        async with SessionLocal() as session:
            resolution = await resolve_forget_candidates(
                session, EMPTY_UID, "忘掉完全不存在的东西xyz",
            )
            assert resolution.auto_delete_memory_id is None
            assert resolution.candidates == []
        print("PASS forget not found")

        # 7. delete_by_canonical（用一条测试记忆，不碰 knee target）
        async with SessionLocal() as session:
            deleted = await MemoryRepository.delete_by_canonical(
                session, UID, "preference.test_memory_0",
            )
            await session.commit()
            assert deleted is True
        print("PASS delete_by_canonical")

        # 8. extractor.forget 集成：模型输出 knee_pain，别名解析后删除 knee_injury
        async with SessionLocal() as session:
            conversation = await ConversationRepository.create(
                session, UID, "extractor forget smoke",
            )
            await MessageRepository.append(
                session, conversation, role="user", content="忘掉膝盖受伤",
            )
            assistant = await MessageRepository.append(
                session, conversation, role="assistant", content="好的，已经忘记。",
            )
            await session.commit()
            conversation_id = conversation.id
            assistant_id = assistant.id

        import app.memory.extractor as extractor_module
        original_chat_json = extractor_module.chat_json

        async def fake_chat_json(system, user, max_tokens=900):
            return {"memories": [{
                "action": "forget",
                "scope": "long_term",
                "type": "constraint",
                "key": "knee_pain",
                "value": "膝盖受伤",
                "confidence": 0.9,
                "sensitivity": "normal",
            }]}

        extractor_module.chat_json = fake_chat_json
        try:
            async with SessionLocal() as session:
                ok = await extract_memories(session, conversation_id, UID, assistant_id)
                assert ok is True
        finally:
            extractor_module.chat_json = original_chat_json

        async with SessionLocal() as session:
            target = await session.scalar(
                select(Memory).where(
                    Memory.user_id == UID,
                    Memory.canonical_key == "constraint.knee_injury",
                )
            )
            assert target is not None and target.status == "deleted"
            decision = await session.scalar(
                select(MemoryDecision).where(
                    MemoryDecision.user_id == UID,
                    MemoryDecision.message_id == assistant_id,
                )
            )
            assert decision is not None
            assert decision.validation_result == "forgotten"
            assert decision.match_strategy == "alias"
            assert decision.canonical_key == "constraint.knee_injury"
        print("PASS extractor forget integration: alias -> forgotten")
        print("ALL PASS")
    finally:
        await cleanup()


if __name__ == "__main__":
    asyncio.run(main())
