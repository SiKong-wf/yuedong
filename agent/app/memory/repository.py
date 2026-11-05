import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from .models import Conversation, Message, utcnow


class ConversationNotFound(Exception):
    pass


class ConversationBusy(Exception):
    pass


class ConversationRepository:
    @staticmethod
    async def create(
            session: AsyncSession,
            user_id: int,
            title: str = "新对话",
    ) -> Conversation:
        now = utcnow()
        conversation = Conversation(
            id=uuid.uuid4().hex,
            user_id=user_id,
            title=title[:100] or "新对话",
            status="idle",
            message_count=0,
            last_message_at=now,
            created_at=now,
            updated_at=now,
        )
        session.add(conversation)
        await session.commit()
        await session.refresh(conversation)
        return conversation

    @staticmethod
    async def get(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
    ) -> Conversation | None:
        stmt = select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            Conversation.deleted_at.is_(None),
        )
        return await session.scalar(stmt)

    @staticmethod
    async def list(
            session: AsyncSession,
            user_id: int,
            limit: int = 50,
    ) -> list[Conversation]:
        stmt = (
            select(Conversation)
            .where(
                Conversation.user_id == user_id,
                Conversation.deleted_at.is_(None),
            )
            .order_by(
                Conversation.last_message_at.desc(),
                Conversation.created_at.desc(),
            )
            .limit(max(1, min(limit, 100)))
        )
        return list(await session.scalars(stmt))

    @staticmethod
    async def rename(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            title: str,
    ) -> Conversation:
        conversation = await ConversationRepository.get(session, user_id, conversation_id)
        if conversation is None:
            raise ConversationNotFound(conversation_id)
        conversation.title = title.strip()[:100] or "新对话"
        conversation.updated_at = utcnow()
        await session.commit()
        await session.refresh(conversation)
        return conversation

    @staticmethod
    async def soft_delete(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
    ) -> None:
        conversation = await ConversationRepository.get(session, user_id, conversation_id)
        if conversation is None:
            raise ConversationNotFound(conversation_id)
        now = utcnow()
        conversation.deleted_at = now
        conversation.updated_at = now
        conversation.status = "idle"
        conversation.generating_at = None
        await session.commit()

    @staticmethod
    async def acquire_generation(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
    ) -> bool:
        now = utcnow()
        stale_before = now - timedelta(seconds=settings.generation_timeout_seconds)
        stmt = (
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Conversation.deleted_at.is_(None),
                or_(
                    Conversation.status == "idle",
                    and_(
                        Conversation.status == "generating",
                        Conversation.generating_at < stale_before,
                    ),
                ),
            )
            .values(status="generating", generating_at=now, updated_at=now)
        )
        result = await session.execute(stmt)
        await session.commit()
        return result.rowcount == 1

    @staticmethod
    async def release_generation(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
    ) -> None:
        stmt = (
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            .values(status="idle", generating_at=None, updated_at=utcnow())
        )
        await session.execute(stmt)
        await session.commit()


class MessageRepository:
    @staticmethod
    async def append(
            session: AsyncSession,
            conversation: Conversation,
            role: str,
            content: str,
            status: str = "completed",
            steps: list[dict[str, Any]] | None = None,
            model: str | None = None,
            client_message_id: str | None = None,
    ) -> Message:
        if client_message_id:
            existing = await session.scalar(
                select(Message).where(
                    Message.conversation_id == conversation.id,
                    Message.client_message_id == client_message_id,
                )
            )
            if existing is not None:
                return existing

        seq = conversation.message_count + 1
        now = utcnow()
        message = Message(
            conversation_id=conversation.id,
            user_id=conversation.user_id,
            seq=seq,
            role=role,
            content=content,
            status=status,
            steps_json=steps,
            model=model,
            client_message_id=client_message_id,
            created_at=now,
        )
        session.add(message)
        conversation.message_count = seq
        conversation.last_message_at = now
        conversation.updated_at = now
        if role == "user" and seq == 1 and conversation.title == "新对话":
            conversation.title = _title_from(content)
        await session.commit()
        await session.refresh(message)
        return message

    @staticmethod
    async def find_by_client_id(
            session: AsyncSession,
            conversation_id: str,
            client_message_id: str,
    ) -> Message | None:
        return await session.scalar(
            select(Message).where(
                Message.conversation_id == conversation_id,
                Message.client_message_id == client_message_id,
            )
        )

    @staticmethod
    async def recent(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            limit: int = 12,
    ) -> list[Message]:
        stmt = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.user_id == user_id,
            )
            .order_by(Message.seq.desc())
            .limit(max(1, min(limit, 100)))
        )
        rows = list(await session.scalars(stmt))
        rows.reverse()
        return rows

    @staticmethod
    async def after_seq(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            seq: int,
            limit: int = 30,
    ) -> list[Message]:
        stmt = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.user_id == user_id,
                Message.seq > seq,
                Message.role.in_(("user", "assistant")),
            )
            .order_by(Message.seq)
            .limit(max(1, min(limit, 100)))
        )
        return list(await session.scalars(stmt))

    @staticmethod
    async def page(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            before_seq: int | None = None,
            limit: int = 50,
    ) -> list[Message]:
        stmt = select(Message).where(
            Message.conversation_id == conversation_id,
            Message.user_id == user_id,
        )
        if before_seq is not None:
            stmt = stmt.where(Message.seq < before_seq)
        stmt = stmt.order_by(Message.seq.desc()).limit(max(1, min(limit, 200)))
        rows = list(await session.scalars(stmt))
        rows.reverse()
        return rows


def _title_from(content: str, limit: int = 30) -> str:
    text = " ".join(content.strip().split())
    if not text:
        return "新对话"
    return text[:limit]
