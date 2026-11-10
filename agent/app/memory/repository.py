"""会话与消息仓储：软删除、生成锁、seq 递增和幂等写入都在这里落地。

在架构中的角色：Memory Service 的数据访问出口，所有查询都强制带 user_id，
把越权访问挡在 SQL 条件里而不是依赖调用方自觉。

被谁调用：services/memory/api_memory.py（列表/详情/重命名/删除）、api_context.py、
api_lease.py、api_chat.py，以及 memory/context.py（取最近消息）。
app/chat_service.py 已改为调用 Memory Service，不再直接使用本模块。
依赖：models.Conversation / models.Message。
"""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..chat_errors import ConversationBusy, ConversationNotFound, LeaseLost
from ..config import settings
from .models import Conversation, Message, utcnow

__all__ = [
    "ConversationBusy",
    "ConversationNotFound",
    "ConversationRepository",
    "LeaseLost",
    "MessageRepository",
]


class ConversationRepository:
    """会话读写。"""

    @staticmethod
    async def create(
            session: AsyncSession,
            user_id: int,
            title: str = "新对话",
    ) -> Conversation:
        """创建会话，id 用 32 位 uuid hex（无横线），标题截断到 100 字。"""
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
        """按 id + user_id 取未删除的会话，用于归属校验。"""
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
        """列出未删除会话，最近有消息的排前面。"""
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
        """修改标题；空标题回退为“新对话”。异常：ConversationNotFound。"""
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
        """软删除：只写 deleted_at，同时释放生成锁，消息数据保留供归档。

        异常：ConversationNotFound。
        """
        conversation = await ConversationRepository.get(session, user_id, conversation_id)
        if conversation is None:
            raise ConversationNotFound(conversation_id)
        now = utcnow()
        conversation.deleted_at = now
        conversation.updated_at = now
        conversation.status = "idle"
        conversation.generating_at = None
        conversation.generation_token = None
        await session.commit()

    @staticmethod
    async def acquire_generation(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            token: str,
    ) -> bool:
        """抢占会话生成租约，返回是否成功。

        `status=generating` 但 `generating_at` 超过租约时间才允许接管；
        生成期间由 heartbeat 持续续租，因此慢请求不会被误判为僵尸。
        """
        now = utcnow()
        stale_before = now - timedelta(seconds=settings.generation_lease_seconds)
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
            .values(
                status="generating",
                generating_at=now,
                generation_token=token,
                updated_at=now,
            )
        )
        result = await session.execute(stmt)
        await session.commit()
        # rowcount==0 说明条件不满足（别人持有锁或会话不存在）
        return result.rowcount == 1

    @staticmethod
    async def renew_generation(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            token: str,
    ) -> bool:
        """心跳续租；token 不匹配说明租约已被接管。"""
        stmt = (
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Conversation.status == "generating",
                Conversation.generation_token == token,
            )
            .values(generating_at=utcnow(), updated_at=utcnow())
        )
        result = await session.execute(stmt)
        await session.commit()
        return result.rowcount == 1

    @staticmethod
    async def release_generation(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            token: str,
    ) -> bool:
        """只释放自己持有的租约；旧持有者不能清掉新持有者的锁。"""
        stmt = (
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Conversation.status == "generating",
                Conversation.generation_token == token,
            )
            .values(
                status="idle",
                generating_at=None,
                generation_token=None,
                updated_at=utcnow(),
            )
        )
        result = await session.execute(stmt)
        await session.commit()
        return result.rowcount == 1


class MessageRepository:
    """消息读写；seq 由 conversation.message_count 递增分配。"""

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
            lease_token: str | None = None,
            commit: bool = True,
    ) -> Message:
        """追加一条消息并同步会话计数/最后活跃时间。

        带 client_message_id 时先查重，命中直接返回已有消息（幂等）；首条用户消息会
        自动生成会话标题。带 lease_token 时先校验租约，旧持有者不能再写入。

        commit=False 时只 flush 不提交，事务保持打开，由调用方把消息与后置任务（如
        agent_job 入队）放进同一个事务原子提交；默认 True 保持既有调用方行为不变。
        """
        if lease_token:
            fresh = await session.scalar(
                select(Conversation).where(
                    Conversation.id == conversation.id,
                    Conversation.user_id == conversation.user_id,
                    Conversation.status == "generating",
                    Conversation.generation_token == lease_token,
                    Conversation.deleted_at.is_(None),
                )
            )
            if fresh is None:
                raise LeaseLost(conversation.id)
            conversation = fresh

        if client_message_id:
            # 查重必须带角色：用户键 `foo:assistant` 与助手派生键 `foo:assistant` 会重合，
            # 只按幂等键查会把另一角色的行当成本次幂等命中，静默吞掉本次写入
            existing = await session.scalar(
                select(Message).where(
                    Message.conversation_id == conversation.id,
                    Message.client_message_id == client_message_id,
                    Message.role == role,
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
        await session.flush()
        if commit:
            await session.commit()
            await session.refresh(message)
        return message

    @staticmethod
    async def find_by_client_id(
            session: AsyncSession,
            conversation_id: str,
            client_message_id: str,
            role: str | None = None,
    ) -> Message | None:
        """按幂等键查已存在的消息，用于识别重复提交与回放助手回答。

        role 非空时额外限定角色：用户消息与助手消息共用 client_message_id 列，用户键
        `foo:assistant` 与助手派生键 `foo:assistant` 存在字面重合，不隔离角色就会把用户行
        当成助手回放返回。role=None 保持“只按幂等键查”的旧语义。
        """
        stmt = select(Message).where(
            Message.conversation_id == conversation_id,
            Message.client_message_id == client_message_id,
        )
        if role is not None:
            stmt = stmt.where(Message.role == role)
        return await session.scalar(stmt)

    @staticmethod
    async def recent(
            session: AsyncSession,
            user_id: int,
            conversation_id: str,
            limit: int = 12,
    ) -> list[Message]:
        """取最近 limit 条消息，结果按 seq 升序返回（便于直接喂给模型）。"""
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
        """取 seq 之后的消息（摘要覆盖范围之外的增量），只含 user/assistant。"""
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
        """按 seq 向历史方向翻页，返回结果仍按 seq 升序。"""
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
    """从消息内容压缩出标题（合并空白后截断）。"""
    text = " ".join(content.strip().split())
    if not text:
        return "新对话"
    return text[:limit]
