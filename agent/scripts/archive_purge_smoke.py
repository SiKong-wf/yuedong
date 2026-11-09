"""归档清理冒烟测试。

验证两件事：
1. 普通归档（payload 不带 purge_after_archive）只生成快照，不删除会话正文。
2. 删除会话触发的归档（payload 带 purge_after_archive=true）在归档成功后删除
   消息、摘要、抽取审计、会话任务和会话主记录，但保留归档与长期记忆。

测试使用 user_id=999999 和随机 memory_key，结束后清理测试数据与归档文件。
"""

import asyncio
import shutil
import sys
import uuid
from pathlib import Path

from sqlalchemy import delete, func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.db import SessionLocal
from app.memory.cleanup import PURGE_AFTER_ARCHIVE_KEY
from app.memory.job_repository import JobRepository
from app.memory.jobs import process_job
from app.memory.memory_repository import MemoryRepository
from app.memory.models import (
    AgentArchive,
    AgentJob,
    Conversation,
    ConversationSummary,
    Memory,
    MemoryDecision,
    MemoryHistory,
    Message,
)
from app.memory.repository import ConversationRepository, MessageRepository

TEST_USER_ID = 999999
MEMORY_KEY = f"smoke_purge_{uuid.uuid4().hex[:8]}"


async def _count(session, model, *conditions) -> int:
    return int(await session.scalar(
        select(func.count()).select_from(model).where(*conditions)
    ) or 0)


async def _cleanup(conversation_id: str | None) -> None:
    async with SessionLocal() as session:
        if conversation_id:
            await session.execute(delete(AgentJob).where(
                AgentJob.conversation_id == conversation_id,
                AgentJob.user_id == TEST_USER_ID,
            ))
            await session.execute(delete(AgentArchive).where(
                AgentArchive.conversation_id == conversation_id,
                AgentArchive.user_id == TEST_USER_ID,
            ))
            await session.execute(delete(MemoryDecision).where(
                MemoryDecision.conversation_id == conversation_id,
                MemoryDecision.user_id == TEST_USER_ID,
            ))
            await session.execute(delete(ConversationSummary).where(
                ConversationSummary.conversation_id == conversation_id,
                ConversationSummary.user_id == TEST_USER_ID,
            ))
            await session.execute(delete(Message).where(
                Message.conversation_id == conversation_id,
                Message.user_id == TEST_USER_ID,
            ))
            await session.execute(delete(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == TEST_USER_ID,
            ))
        await session.execute(delete(MemoryHistory).where(
            MemoryHistory.user_id == TEST_USER_ID,
        ))
        await session.execute(delete(Memory).where(
            Memory.user_id == TEST_USER_ID,
            Memory.memory_key == MEMORY_KEY,
        ))
        await session.commit()
    if conversation_id:
        shutil.rmtree(
            settings.archive_path / f"tenant=0/user={TEST_USER_ID}/conversation={conversation_id}",
            ignore_errors=True,
        )


async def main() -> None:
    conversation_id: str | None = None
    try:
        # 1. 造一段带消息、摘要、抽取审计、任务和长期记忆的会话
        async with SessionLocal() as session:
            conversation = await ConversationRepository.create(
                session, TEST_USER_ID, "归档清理冒烟测试",
            )
            conversation_id = conversation.id
            user_message = await MessageRepository.append(
                session, conversation, role="user", content="我膝盖有伤，别安排跑步",
            )
            assistant_message = await MessageRepository.append(
                session, conversation, role="assistant", content="建议避免跑步和深蹲",
            )
            session.add(ConversationSummary(
                conversation_id=conversation_id,
                user_id=TEST_USER_ID,
                version=1,
                covered_until_seq=assistant_message.seq,
                summary_json={"constraints": ["膝盖有伤，避免跑步"]},
                prompt_version="smoke",
            ))
            session.add(MemoryDecision(
                conversation_id=conversation_id,
                message_id=assistant_message.id,
                user_id=TEST_USER_ID,
                model="smoke",
                prompt_version="smoke",
                raw_json={"memories": []},
                action="save",
                scope="long_term",
                memory_type="constraint",
                memory_key=MEMORY_KEY,
                value="膝盖有伤，避免跑步",
                confidence=0.9,
                sensitivity="normal",
                validation_result="applied",
            ))
            memory = await MemoryRepository.upsert(
                session,
                user_id=TEST_USER_ID,
                memory_key=MEMORY_KEY,
                memory_type="constraint",
                value="膝盖有伤，避免跑步",
                confidence=0.9,
                source_conversation_id=conversation_id,
                source_message_id=assistant_message.id,
            )
            summary_job = await JobRepository.enqueue(
                session, "summary", TEST_USER_ID, conversation_id, {},
            )
            # 直接标成 completed，避免正在运行的 worker 抢到它去调 LLM
            summary_job.status = "completed"
            summary_job.attempts = 1
            await session.commit()
            print("setup:", conversation_id, "memory:", memory.id)

        # 2. 普通归档：不带 purge 标记，不能删除正文
        async with SessionLocal() as session:
            normal_job = await JobRepository.enqueue(
                session, "archive_conversation", TEST_USER_ID, conversation_id, {},
            )
            # 标成 running，避免 worker 与本次测试并发处理同一个任务
            normal_job.status = "running"
            normal_job.attempts = 1
            await session.commit()
        await process_job(normal_job)
        async with SessionLocal() as session:
            assert await session.get(Conversation, conversation_id) is not None
            assert await _count(session, Message, Message.conversation_id == conversation_id) == 2
            assert await _count(session, ConversationSummary, ConversationSummary.conversation_id == conversation_id) == 1
            assert await _count(session, MemoryDecision, MemoryDecision.conversation_id == conversation_id) == 1
            assert await _count(session, Memory, Memory.user_id == TEST_USER_ID, Memory.memory_key == MEMORY_KEY) == 1
            archive = await session.scalar(
                select(AgentArchive).where(
                    AgentArchive.conversation_id == conversation_id,
                    AgentArchive.user_id == TEST_USER_ID,
                )
            )
            assert archive is not None and archive.status == "ready"
        print("normal archive: body kept, snapshot ready")

        # 3. 删除触发归档：先软删除，再带 purge 标记归档
        async with SessionLocal() as session:
            await ConversationRepository.soft_delete(session, TEST_USER_ID, conversation_id)
            purge_job = await JobRepository.enqueue(
                session,
                "archive_conversation",
                TEST_USER_ID,
                conversation_id,
                {PURGE_AFTER_ARCHIVE_KEY: True},
            )
            purge_job.status = "running"
            purge_job.attempts = 1
            await session.commit()
        await process_job(purge_job)
        async with SessionLocal() as session:
            assert await session.get(Conversation, conversation_id) is None
            assert await _count(session, Message, Message.conversation_id == conversation_id) == 0
            assert await _count(session, ConversationSummary, ConversationSummary.conversation_id == conversation_id) == 0
            assert await _count(session, MemoryDecision, MemoryDecision.conversation_id == conversation_id) == 0
            # 长期记忆必须保留
            assert await _count(session, Memory, Memory.user_id == TEST_USER_ID, Memory.memory_key == MEMORY_KEY) == 1
            # 归档元数据必须保留
            archive = await session.scalar(
                select(AgentArchive).where(
                    AgentArchive.conversation_id == conversation_id,
                    AgentArchive.user_id == TEST_USER_ID,
                )
            )
            assert archive is not None and archive.status == "ready"
        print("delete archive: body purged, memory and snapshot kept")
        print("PASS")
    finally:
        await _cleanup(conversation_id)


if __name__ == "__main__":
    asyncio.run(main())
