"""ORM 模型定义：会话、消息、摘要、长期记忆、任务、决策审计、归档与知识库。

在架构中的角色：定义 Agent 侧 PostgreSQL 表结构与 pgvector 索引，是 memory 包下所有
repository 的数据契约，也是 Alembic 迁移的 target_metadata 来源。

关键状态流转：
- Conversation.status: idle -> generating -> idle（由生成锁控制）
- Memory.status: active -> expired / deleted / superseded
- AgentJob.status: pending -> running -> completed / failed（失败重排回 pending）
- OutboxEvent.status: pending -> published / failed（失败按退避重排回 pending）
- AgentArchive.status: ready -> deleted（过期清理）

依赖：pgvector.sqlalchemy、SQLAlchemy 2.0 声明式映射。
"""

from datetime import datetime, timezone
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """统一使用带时区的 UTC 时间，避免数据库时区歧义。"""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """SQLAlchemy 声明式基类，Alembic 通过 Base.metadata 生成迁移。"""


class Conversation(Base):
    """会话表：软删除 + 生成锁状态位。"""

    __tablename__ = "agent_conversation"
    __table_args__ = (
        # 列表页按 user_id + 未删除 + 最近活跃排序，走这个复合索引
        Index("idx_conv_user_list", "user_id", "deleted_at", "last_message_at"),
        # 找回超时的 generating 会话时按 status + generating_at 过滤
        Index("idx_conv_status", "status", "generating_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(100), nullable=False, default="新对话")
    # idle / generating；generating 时 generating_at 记录加锁时间用于判断陈旧锁
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="idle")
    generating_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    generation_token: Mapped[str | None] = mapped_column(String(32))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    # 软删除标记：非空即视为已删除，所有查询都带 deleted_at IS NULL
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Message(Base):
    """消息表：会话内 seq 递增，配合 client_message_id 做幂等。"""

    __tablename__ = "agent_message"
    __table_args__ = (
        # 同一会话内 seq 唯一，并发写入时由数据库兜底
        UniqueConstraint("conversation_id", "seq", name="uk_conv_seq"),
        # 同一会话内客户端消息 ID 唯一，杜绝重复提交
        UniqueConstraint("conversation_id", "client_message_id", name="uk_conv_client"),
        Index("idx_msg_conv_time", "conversation_id", "created_at"),
        Index("idx_msg_user_time", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # completed / aborted / error，中断和失败的回答也保留
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="completed")
    steps_json: Mapped[Any | None] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(String(64))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    client_message_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class ConversationSummary(Base):
    """会话摘要表：按 version 递增保存，covered_until_seq 标记摘要覆盖范围。"""

    __tablename__ = "agent_conversation_summary"
    __table_args__ = (
        UniqueConstraint("conversation_id", "version", name="uk_summary_version"),
        Index("idx_summary_latest", "conversation_id", "version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 摘要已覆盖到的消息 seq；后续上下文只取 seq 更大的消息
    covered_until_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    summary_json: Mapped[Any] = mapped_column(JSONB, nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class Memory(Base):
    """长期记忆表：canonical_key 做系统身份，memory_key 保留模型原始命名。"""

    __tablename__ = "agent_memory"
    __table_args__ = (
        UniqueConstraint("user_id", "memory_key", name="uk_memory_user_key"),
        Index("idx_memory_user_type", "user_id", "memory_type", "status"),
        Index("idx_memory_canonical", "user_id", "canonical_key"),
        # 只约束 active，允许 superseded/deleted 行保留同一个 canonical_key 作为历史
        Index(
            "uk_memory_user_canonical_active",
            "user_id",
            "canonical_key",
            unique=True,
            postgresql_where=text("status = 'active' AND canonical_key IS NOT NULL"),
        ),
        # pg_trgm：给 forget 的 key/value 模糊匹配用
        Index(
            "idx_memory_value_trgm",
            "value",
            postgresql_using="gin",
            postgresql_ops={"value": "gin_trgm_ops"},
        ),
        Index(
            "idx_memory_key_trgm",
            "memory_key",
            postgresql_using="gin",
            postgresql_ops={"memory_key": "gin_trgm_ops"},
        ),
        # HNSW：m=16 控制每个节点的邻居数（召回/内存折中），ef_construction=64
        # 控制建索引时的候选队列长度；向量已按余弦距离使用，故用 vector_cosine_ops
        Index(
            "idx_memory_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 模型原始 key，保留用于展示/审计；身份判断用 canonical_key
    memory_key: Mapped[str] = mapped_column(String(64), nullable=False)
    # 系统统一身份，例如 profile.name；老数据回填前允许为空
    canonical_key: Mapped[str | None] = mapped_column(String(128))
    # alias / fallback / canonical / manual
    canonical_source: Mapped[str | None] = mapped_column(String(16))
    memory_type: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(3, 2), nullable=False, default=0.80)
    # 每次内容更新/置信度衰减都会 +1，历史版本写入 agent_memory_history
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # active / expired / deleted / superseded
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    source_conversation_id: Mapped[str | None] = mapped_column(String(32))
    source_message_id: Mapped[int | None] = mapped_column(BigInteger)
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 召回统计，用于新鲜度/频率加权，不影响语义距离
    last_accessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # bge-small-zh 输出 512 维，维度必须与知识库向量一致
    embedding: Mapped[Any | None] = mapped_column(Vector(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AgentJob(Base):
    """后台任务表：轮询 + 退避重试，支撑记忆抽取/摘要/维护/归档。"""

    __tablename__ = "agent_job"
    __table_args__ = (
        # worker 只按 status + next_retry_at 取待执行任务
        Index("idx_job_poll", "status", "next_retry_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # summary / memory_extract / memory_maintenance / memory_consolidate / archive_conversation
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(String(32))
    # pending / running / completed / failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    payload_json: Mapped[Any | None] = mapped_column(JSONB)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class OutboxEvent(Base):
    """事务性 outbox：助手消息完成后待发布的事件。"""

    __tablename__ = "agent_outbox"
    __table_args__ = (
        Index("idx_outbox_poll", "status", "next_retry_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str | None] = mapped_column(String(64))
    payload_json: Mapped[Any] = mapped_column(JSONB, nullable=False)
    # pending / published / failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConsumerEvent(Base):
    """消费幂等表：同一 event_id 只处理一次。"""

    __tablename__ = "agent_event_consumed"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    consumed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class MemoryDecision(Base):
    """记忆抽取审计表：保存模型原始输出与校验结果，便于回溯为何写入/丢弃。"""

    __tablename__ = "agent_memory_decision"
    __table_args__ = (
        Index("idx_decision_user_time", "user_id", "created_at"),
        Index("idx_decision_conversation", "conversation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str | None] = mapped_column(String(32))
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    model: Mapped[str | None] = mapped_column(String(64))
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    raw_json: Mapped[Any | None] = mapped_column(JSONB)
    action: Mapped[str | None] = mapped_column(String(16))
    scope: Mapped[str | None] = mapped_column(String(16))
    memory_type: Mapped[str | None] = mapped_column(String(32))
    memory_key: Mapped[str | None] = mapped_column(String(64))
    canonical_key: Mapped[str | None] = mapped_column(String(128))
    value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    sensitivity: Mapped[str | None] = mapped_column(String(16))
    # 抽取/forget 的匹配策略：alias / fallback / key / value / trgm / vector
    match_strategy: Mapped[str | None] = mapped_column(String(32))
    # forget 歧义时保存候选列表，便于前端确认
    candidates_json: Mapped[Any | None] = mapped_column(JSONB)
    # applied / skipped / invalid_key / dynamic_data / low_confidence /
    # forgotten / forget_not_found / forget_ambiguous 等
    validation_result: Mapped[str | None] = mapped_column(String(32))
    applied_memory_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class MemoryKeyAlias(Base):
    """记忆 key 别名表：把模型自由写法和统一身份 canonical_key 解耦。"""

    __tablename__ = "agent_memory_key_alias"
    __table_args__ = (
        UniqueConstraint("alias", name="uk_memory_alias"),
        Index(
            "idx_alias_trgm",
            "alias",
            postgresql_using="gin",
            postgresql_ops={"alias": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 别名统一小写；中文别名也可保存
    alias: Mapped[str] = mapped_column(String(64), nullable=False)
    # 统一身份，例如 profile.name
    canonical_key: Mapped[str] = mapped_column(String(128), nullable=False)
    # 可选的类型约束；为空表示不限制
    memory_type: Mapped[str | None] = mapped_column(String(32))
    # active / disabled
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    # seed / manual
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="seed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AgentArchive(Base):
    """会话归档清单表：每次快照一行，记录对象 key、校验和与保留期。"""

    __tablename__ = "agent_archive"
    __table_args__ = (
        UniqueConstraint("conversation_id", "snapshot_version", name="uk_archive_snapshot"),
        Index("idx_archive_user_time", "user_id", "archived_at"),
        # 过期清理按 status + expires_at 扫描
        Index("idx_archive_expire", "status", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    snapshot_version: Mapped[int] = mapped_column(Integer, nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    manifest_key: Mapped[str | None] = mapped_column(String(512))
    format: Mapped[str] = mapped_column(String(16), nullable=False, default="jsonl.gz")
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    message_from_seq: Mapped[int | None] = mapped_column(Integer)
    message_to_seq: Mapped[int | None] = mapped_column(Integer)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64))
    # ready / deleted
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready")
    archived_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class KnowledgeChunk(Base):
    """知识库切块表：source + chunk_index 唯一，向量索引参数与记忆表一致。"""

    __tablename__ = "knowledge_chunk"
    __table_args__ = (
        UniqueConstraint("source", "chunk_index", name="uk_knowledge_source_chunk"),
        Index(
            "idx_knowledge_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[Any] = mapped_column(Vector(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class MemoryHistory(Base):
    """记忆历史版本表：每次更新/衰减前把旧值快照下来，支持追溯与回滚。"""

    __tablename__ = "agent_memory_history"
    __table_args__ = (
        UniqueConstraint("memory_id", "version", name="uk_memory_version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    memory_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    source_conversation_id: Mapped[str | None] = mapped_column(String(32))
    source_message_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
