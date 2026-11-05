import asyncio
import sys
import uuid
from pathlib import Path

from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.chat_service import PreparedChat, _heartbeat
from app.config import settings
from app.db import SessionLocal
from app.memory.models import Conversation, Message
from app.memory.repository import ConversationRepository, LeaseLost, MessageRepository


async def main() -> None:
    original_lease = settings.generation_lease_seconds
    original_heartbeat = settings.generation_heartbeat_seconds
    settings.generation_lease_seconds = 1
    settings.generation_heartbeat_seconds = 0.3
    user_id = 999999
    try:
        async with SessionLocal() as session:
            conversation = await ConversationRepository.create(session, user_id, "租约测试")
            cid = conversation.id
            token_a = uuid.uuid4().hex
            token_b = uuid.uuid4().hex

            assert await ConversationRepository.acquire_generation(session, user_id, cid, token_a)
            assert not await ConversationRepository.acquire_generation(session, user_id, cid, token_b)

            # A 的心跳在租约过期前续期，B 仍然不能抢
            await asyncio.sleep(0.6)
            assert await ConversationRepository.renew_generation(session, user_id, cid, token_a)
            await asyncio.sleep(0.6)
            assert not await ConversationRepository.acquire_generation(session, user_id, cid, token_b)

            # 停止心跳后租约过期，B 可以接管
            await asyncio.sleep(1.2)
            assert await ConversationRepository.acquire_generation(session, user_id, cid, token_b)

            # A 不能再释放 B 的锁，也不能再写消息
            assert not await ConversationRepository.release_generation(session, user_id, cid, token_a)
            try:
                await MessageRepository.append(
                    session,
                    conversation,
                    role="assistant",
                    content="stale write",
                    lease_token=token_a,
                )
                raise AssertionError("旧租约不应写入成功")
            except LeaseLost:
                pass

            assert await MessageRepository.append(
                session,
                conversation,
                role="assistant",
                content="owner write",
                lease_token=token_b,
            )
            assert await ConversationRepository.release_generation(session, user_id, cid, token_b)

            # 实际 heartbeat 任务续租：超过租约时间后别人仍不能抢
            token_c = uuid.uuid4().hex
            token_d = uuid.uuid4().hex
            assert await ConversationRepository.acquire_generation(session, user_id, cid, token_c)
            prepared = PreparedChat(
                conversation=conversation,
                user_message=None,  # type: ignore[arg-type]
                history=[],
                lease_token=token_c,
            )
            heartbeat = asyncio.create_task(_heartbeat(prepared))
            await asyncio.sleep(2.5)
            assert not await ConversationRepository.acquire_generation(session, user_id, cid, token_d)
            assert not prepared.lease_lost
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
            assert await ConversationRepository.release_generation(session, user_id, cid, token_c)

            await session.execute(delete(Message).where(Message.conversation_id == cid))
            await session.execute(delete(Conversation).where(Conversation.id == cid))
            await session.commit()
            print("LEASE OK")
    finally:
        settings.generation_lease_seconds = original_lease
        settings.generation_heartbeat_seconds = original_heartbeat


if __name__ == "__main__":
    asyncio.run(main())
