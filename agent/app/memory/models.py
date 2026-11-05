from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME as MYSQL_DATETIME
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Conversation(Base):
    __tablename__ = "agent_conversation"
    __table_args__ = (
        Index("idx_conv_user_list", "user_id", "deleted_at", "last_message_at"),
        Index("idx_conv_status", "status", "generating_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(100), nullable=False, default="新对话")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="idle")
    generating_at: Mapped[datetime | None] = mapped_column(MYSQL_DATETIME(fsp=3))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(MYSQL_DATETIME(fsp=3))
    created_at: Mapped[datetime] = mapped_column(MYSQL_DATETIME(fsp=3), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(MYSQL_DATETIME(fsp=3), nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(MYSQL_DATETIME(fsp=3))


class Message(Base):
    __tablename__ = "agent_message"
    __table_args__ = (
        UniqueConstraint("conversation_id", "seq", name="uk_conv_seq"),
        UniqueConstraint("conversation_id", "client_message_id", name="uk_conv_client"),
        Index("idx_msg_conv_time", "conversation_id", "created_at"),
        Index("idx_msg_user_time", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="completed")
    steps_json: Mapped[Any | None] = mapped_column(JSON)
    model: Mapped[str | None] = mapped_column(String(64))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    client_message_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(MYSQL_DATETIME(fsp=3), nullable=False, default=utcnow)


class ConversationSummary(Base):
    __tablename__ = "agent_conversation_summary"
    __table_args__ = (
        UniqueConstraint("conversation_id", "version", name="uk_summary_version"),
        Index("idx_summary_latest", "conversation_id", "version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    covered_until_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    summary_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(MYSQL_DATETIME(fsp=3), nullable=False, default=utcnow)
