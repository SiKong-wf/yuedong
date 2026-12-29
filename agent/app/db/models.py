"""yuedong_coach MySQL 8 核心表 ORM 定义（14 张 InnoDB + utf8mb4 表）。

全部时间列采用 DATETIME(3) 且统一写入 UTC_TIMESTAMP(3) / UTC_DATE()（禁止 NOW()）。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, Index, Text, UniqueConstraint, desc, text
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, INTEGER, JSON, MEDIUMTEXT, TINYINT, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


_MYSQL_TABLE_ARGS: dict[str, Any] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


class CoachHealth(Base):
    """1. 用户健康档案与伤病红线（原 HEALTH.md 唯一真相）。"""

    __tablename__ = "coach_health"
    __table_args__ = (_MYSQL_TABLE_ARGS,)

    user_id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=False)
    basic_info: Mapped[str] = mapped_column(VARCHAR(500), nullable=False, server_default=text("''"))
    equipment: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    conditions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    forbidden_actions: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    safe_alternatives: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachHealthProposal(Base):
    """2. 待确认健康变更提案（同部位/同条件合并去重，绝不擅改 coach_health）。"""

    __tablename__ = "coach_health_proposal"
    __table_args__ = (
        Index("idx_user_status", "user_id", "status", "updated_at"),
        _MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(VARCHAR(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    part: Mapped[str] = mapped_column(VARCHAR(64), nullable=False, server_default=text("''"))
    kind: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'add'"))
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'pending'"))
    merge_count: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("1"))
    source: Mapped[str] = mapped_column(VARCHAR(128), nullable=False, server_default=text("'background'"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachPlan(Base):
    """3. 当前周期训练课表（原 PLAN.md）。"""

    __tablename__ = "coach_plan"
    __table_args__ = (_MYSQL_TABLE_ARGS,)

    user_id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=False)
    week_of: Mapped[date | None] = mapped_column(Date, nullable=True)
    title: Mapped[str] = mapped_column(VARCHAR(120), nullable=False, server_default=text("''"))
    goal: Mapped[str] = mapped_column(VARCHAR(500), nullable=False, server_default=text("''"))
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachNote(Base):
    """4. 动态长期手记（active / retired 统一落表，MEMORY.md 实时渲染）。"""

    __tablename__ = "coach_note"
    __table_args__ = (
        UniqueConstraint("user_id", "slug", name="uk_user_slug"),
        Index("idx_user_status", "user_id", "status", "pinned", "last_used_at"),
        Index("idx_status_expires", "status", "expires_at", "user_id"),
        Index("idx_status_user", "status", "user_id"),
        _MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    slug: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    note_type: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'active'"))
    title: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    hook: Mapped[str] = mapped_column(VARCHAR(128), nullable=False, server_default=text("''"))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    why: Mapped[str] = mapped_column(VARCHAR(500), nullable=False, server_default=text("''"))
    how_to_apply: Mapped[str] = mapped_column(VARCHAR(500), nullable=False, server_default=text("''"))
    pinned: Mapped[int] = mapped_column(TINYINT(1), nullable=False, server_default=text("0"))
    used_count: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    last_used_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3), nullable=True)
    expires_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachUserMeta(Base):
    """5. 用户记忆仓元信息：notes_revision 乐观锁。"""

    __tablename__ = "coach_user_meta"
    __table_args__ = (_MYSQL_TABLE_ARGS,)

    user_id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=False)
    notes_revision: Mapped[int] = mapped_column(BIGINT, nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachRejectedNote(Base):
    """6. 近期用户主动撤销/遗忘/删除手记黑名单（30 天防后台复活）。"""

    __tablename__ = "coach_rejected_note"
    __table_args__ = (
        Index("idx_rejected_at", "rejected_at"),
        _MYSQL_TABLE_ARGS,
    )

    user_id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=False)
    slug: Mapped[str] = mapped_column(VARCHAR(64), primary_key=True)
    title: Mapped[str] = mapped_column(VARCHAR(64), nullable=False, server_default=text("''"))
    hook: Mapped[str] = mapped_column(VARCHAR(128), nullable=False, server_default=text("''"))
    reason: Mapped[str] = mapped_column(VARCHAR(64), nullable=False, server_default=text("'user_undo'"))
    rejected_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachStage1Pending(Base):
    """7. Stage 1 待 Stage 2 整合的候选草稿（uk_user_conv 幂等去重）。"""

    __tablename__ = "coach_stage1_pending"
    __table_args__ = (
        UniqueConstraint("user_id", "conv_id", name="uk_user_conv"),
        Index("idx_updated", "updated_at"),
        _MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    conv_id: Mapped[str] = mapped_column(VARCHAR(36), nullable=False)
    until_seq: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    attempts: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    last_error: Mapped[str] = mapped_column(VARCHAR(255), nullable=False, server_default=text("''"))
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachStage1Failed(Base):
    """8. Stage 2 毒丸死信表（刻意无 (user_id, conv_id) 唯一键，避免锁死同会话后续提取）。"""

    __tablename__ = "coach_stage1_failed"
    __table_args__ = (
        Index("idx_user_failed", "user_id", "failed_at"),
        _MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    conv_id: Mapped[str] = mapped_column(VARCHAR(36), nullable=False)
    until_seq: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    attempts: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    last_error: Mapped[str] = mapped_column(VARCHAR(255), nullable=False, server_default=text("''"))
    failed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachConversation(Base):
    """9a. 会话主表（含无痕开关、滚动折叠水位与提取水位）。"""

    __tablename__ = "coach_conversation"
    __table_args__ = (
        Index("idx_user_last", "user_id", desc("last_message_at")),
        Index("idx_incognito_last_msg", "incognito", "last_message_at"),
        _MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(VARCHAR(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    title: Mapped[str] = mapped_column(VARCHAR(120), nullable=False, server_default=text("'新对话'"))
    incognito: Mapped[int] = mapped_column(TINYINT(1), nullable=False, server_default=text("0"))
    message_count: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    last_seq: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    mode_start_seq: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    extract_watermark: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    compact_summary: Mapped[str] = mapped_column(Text, nullable=False)
    compact_until_seq: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("0"))
    last_message_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachMessage(Base):
    """9b. 消息窄热表（LLM 上下文热路径只查本表，绝不 JOIN coach_message_extra）。"""

    __tablename__ = "coach_message"
    __table_args__ = (
        UniqueConstraint("conv_id", "seq", name="uk_conv_seq"),
        UniqueConstraint("conv_id", "client_message_id", name="uk_conv_client_msg"),
        Index("idx_user_conv_seq", "user_id", "conv_id", "seq"),
        _MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=True)
    conv_id: Mapped[str] = mapped_column(VARCHAR(36), nullable=False)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    seq: Mapped[int] = mapped_column(INTEGER, nullable=False)
    role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    content: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'completed'"))
    client_message_id: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    incognito: Mapped[int] = mapped_column(TINYINT(1), nullable=False, server_default=text("0"))
    elapsed_ms: Mapped[int | None] = mapped_column(INTEGER, nullable=True)
    trace_id: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
    feedback: Mapped[str | None] = mapped_column(VARCHAR(8), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachMessageExtra(Base):
    """9c. 消息垂直副表（仅 steps/notices/action_cards/usage_json 非空时写入）。"""

    __tablename__ = "coach_message_extra"
    __table_args__ = (
        Index("idx_user_conv", "user_id", "conv_id"),
        _MYSQL_TABLE_ARGS,
    )

    message_id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=False)
    conv_id: Mapped[str] = mapped_column(VARCHAR(36), nullable=False)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    steps: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    notices: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    action_cards: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    usage_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class CoachActionTicket(Base):
    """10. L2 敏感写确认卡（含 attempt 围栏与 pt1.* 防伪令牌 checkpoint 持久化）。"""

    __tablename__ = "coach_action_ticket"
    __table_args__ = (
        Index("idx_user_status_exp", "user_id", "status", "expires_at"),
        Index("idx_created_at", "created_at"),
        _MYSQL_TABLE_ARGS,
    )

    ticket_id: Mapped[str] = mapped_column(VARCHAR(40), primary_key=True)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    action_type: Mapped[str] = mapped_column(VARCHAR(40), nullable=False)
    title: Mapped[str] = mapped_column(VARCHAR(120), nullable=False, server_default=text("''"))
    summary: Mapped[str] = mapped_column(VARCHAR(500), nullable=False, server_default=text("''"))
    warning: Mapped[str] = mapped_column(VARCHAR(500), nullable=False, server_default=text("''"))
    details: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'pending'"))
    attempt: Mapped[str | None] = mapped_column(VARCHAR(40), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachToolRegistry(Base):
    """11. 工具注册表与元数据目录（驱动延迟加载目录生成、get_tool_doc 与 run_tool 权限/启停管控）。"""

    __tablename__ = "coach_tool_registry"
    __table_args__ = (
        Index("idx_enabled_mode_order", "enabled", "mount_mode", "sort_order", "tool_name"),
        _MYSQL_TABLE_ARGS,
    )

    tool_name: Mapped[str] = mapped_column(VARCHAR(64), primary_key=True)
    category: Mapped[str] = mapped_column(VARCHAR(32), nullable=False, server_default=text("'core'"))
    mount_mode: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'deferred'"))
    short_desc: Mapped[str] = mapped_column(VARCHAR(160), nullable=False, server_default=text("''"))
    full_schema: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    role_scope: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'all'"))
    allow_incognito: Mapped[int] = mapped_column(TINYINT(1), nullable=False, server_default=text("1"))
    read_only: Mapped[int] = mapped_column(TINYINT(1), nullable=False, server_default=text("0"))
    enabled: Mapped[int] = mapped_column(TINYINT(1), nullable=False, server_default=text("1"))
    sort_order: Mapped[int] = mapped_column(INTEGER, nullable=False, server_default=text("100"))
    updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)


class CoachToolResult(Base):
    """12. 可安全回查的工具结果外置表（绑定 message_id，与未压缩上下文同生共死，强实时工具绝不入表）。"""

    __tablename__ = "coach_tool_result"
    __table_args__ = (
        UniqueConstraint("ref_id", name="uk_ref_id"),
        Index("idx_user_conv_incog_seq", "user_id", "conv_id", "incognito", "message_seq", "step_idx"),
        Index("idx_user_conv_msg", "user_id", "conv_id", "message_id"),
        _MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=True)
    ref_id: Mapped[str] = mapped_column(VARCHAR(32), nullable=False)
    user_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    conv_id: Mapped[str] = mapped_column(VARCHAR(36), nullable=False)
    message_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    message_seq: Mapped[int] = mapped_column(INTEGER, nullable=False)
    step_idx: Mapped[int] = mapped_column(INTEGER, nullable=False)
    tool_name: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    recall_mode: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    incognito: Mapped[int] = mapped_column(TINYINT(1), nullable=False, server_default=text("0"))
    notes_revision: Mapped[int | None] = mapped_column(BIGINT, nullable=True)
    summary: Mapped[str] = mapped_column(VARCHAR(160), nullable=False, server_default=text("''"))
    payload_json: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), nullable=False)
