"""Initialize yuedong_coach 12 core tables (MySQL 8 InnoDB + utf8mb4).

Revision ID: 0001_init_yuedong_coach
Revises:
Create Date: 2026-12-26 10:15:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0001_init_yuedong_coach"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_KW = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def upgrade() -> None:
    # 1. coach_health
    op.create_table(
        "coach_health",
        sa.Column("user_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("basic_info", mysql.VARCHAR(length=500), server_default=sa.text("''"), nullable=False),
        sa.Column("equipment", mysql.JSON(), nullable=False),
        sa.Column("conditions", mysql.JSON(), nullable=False),
        sa.Column("forbidden_actions", mysql.JSON(), nullable=False),
        sa.Column("safe_alternatives", mysql.JSON(), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        **_TABLE_KW,
    )

    # 2. coach_health_proposal
    op.create_table(
        "coach_health_proposal",
        sa.Column("id", mysql.VARCHAR(length=32), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("part", mysql.VARCHAR(length=64), server_default=sa.text("''"), nullable=False),
        sa.Column("kind", mysql.VARCHAR(length=16), server_default=sa.text("'add'"), nullable=False),
        sa.Column("status", mysql.VARCHAR(length=16), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("merge_count", mysql.INTEGER(), server_default=sa.text("1"), nullable=False),
        sa.Column("source", mysql.VARCHAR(length=128), server_default=sa.text("'background'"), nullable=False),
        sa.Column("payload", mysql.JSON(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        **_TABLE_KW,
    )
    op.create_index("idx_user_status", "coach_health_proposal", ["user_id", "status", "updated_at"])

    # 3. coach_plan
    op.create_table(
        "coach_plan",
        sa.Column("user_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("week_of", sa.Date(), nullable=True),
        sa.Column("title", mysql.VARCHAR(length=120), server_default=sa.text("''"), nullable=False),
        sa.Column("goal", mysql.VARCHAR(length=500), server_default=sa.text("''"), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("items", mysql.JSON(), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        **_TABLE_KW,
    )

    # 4. coach_note
    op.create_table(
        "coach_note",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("slug", mysql.VARCHAR(length=64), nullable=False),
        sa.Column("note_type", mysql.VARCHAR(length=16), nullable=False),
        sa.Column("status", mysql.VARCHAR(length=16), server_default=sa.text("'active'"), nullable=False),
        sa.Column("title", mysql.VARCHAR(length=64), nullable=False),
        sa.Column("hook", mysql.VARCHAR(length=128), server_default=sa.text("''"), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("why", mysql.VARCHAR(length=500), server_default=sa.text("''"), nullable=False),
        sa.Column("how_to_apply", mysql.VARCHAR(length=500), server_default=sa.text("''"), nullable=False),
        sa.Column("pinned", mysql.TINYINT(display_width=1), server_default=sa.text("0"), nullable=False),
        sa.Column("used_count", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_used_at", mysql.DATETIME(fsp=3), nullable=True),
        sa.Column("expires_at", sa.Date(), nullable=True),
        sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "slug", name="uk_user_slug"),
        **_TABLE_KW,
    )
    op.create_index("idx_user_status", "coach_note", ["user_id", "status", "pinned", "last_used_at"])
    op.create_index("idx_status_expires", "coach_note", ["status", "expires_at", "user_id"])
    op.create_index("idx_status_user", "coach_note", ["status", "user_id"])

    # 5. coach_user_meta
    op.create_table(
        "coach_user_meta",
        sa.Column("user_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("notes_revision", mysql.BIGINT(), server_default=sa.text("0"), nullable=False),
        sa.Column("latest_session_summaries", mysql.JSON(), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        **_TABLE_KW,
    )

    # 6. coach_rejected_note
    op.create_table(
        "coach_rejected_note",
        sa.Column("user_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("slug", mysql.VARCHAR(length=64), nullable=False),
        sa.Column("title", mysql.VARCHAR(length=64), server_default=sa.text("''"), nullable=False),
        sa.Column("hook", mysql.VARCHAR(length=128), server_default=sa.text("''"), nullable=False),
        sa.Column("reason", mysql.VARCHAR(length=64), server_default=sa.text("'user_undo'"), nullable=False),
        sa.Column("rejected_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "slug"),
        **_TABLE_KW,
    )
    op.create_index("idx_rejected_at", "coach_rejected_note", ["rejected_at"])

    # 7. coach_stage1_pending
    op.create_table(
        "coach_stage1_pending",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("conv_id", mysql.VARCHAR(length=36), nullable=False),
        sa.Column("until_seq", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("candidates", mysql.JSON(), nullable=False),
        sa.Column("attempts", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", mysql.VARCHAR(length=255), server_default=sa.text("''"), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "conv_id", name="uk_user_conv"),
        **_TABLE_KW,
    )
    op.create_index("idx_updated", "coach_stage1_pending", ["updated_at"])

    # 8. coach_stage1_failed（毒丸死信表，刻意无 (user_id, conv_id) 唯一键）
    op.create_table(
        "coach_stage1_failed",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("conv_id", mysql.VARCHAR(length=36), nullable=False),
        sa.Column("until_seq", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("candidates", mysql.JSON(), nullable=False),
        sa.Column("attempts", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", mysql.VARCHAR(length=255), server_default=sa.text("''"), nullable=False),
        sa.Column("failed_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        **_TABLE_KW,
    )
    op.create_index("idx_user_failed", "coach_stage1_failed", ["user_id", "failed_at"])

    # 9a. coach_conversation
    op.create_table(
        "coach_conversation",
        sa.Column("id", mysql.VARCHAR(length=36), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("title", mysql.VARCHAR(length=120), server_default=sa.text("'新对话'"), nullable=False),
        sa.Column("incognito", mysql.TINYINT(display_width=1), server_default=sa.text("0"), nullable=False),
        sa.Column("message_count", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_seq", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("mode_start_seq", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("legacy_private_until", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("extract_watermark", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("compact_summary", sa.Text(), nullable=False),
        sa.Column("compact_until_seq", mysql.INTEGER(), server_default=sa.text("0"), nullable=False),
        sa.Column("task_state", mysql.JSON(), nullable=True),
        sa.Column("last_message_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        **_TABLE_KW,
    )
    op.create_index("idx_user_last", "coach_conversation", ["user_id", sa.text("last_message_at DESC")])
    op.create_index("idx_incognito_last_msg", "coach_conversation", ["incognito", "last_message_at"])

    # 9b. coach_message（窄热表）
    op.create_table(
        "coach_message",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("conv_id", mysql.VARCHAR(length=36), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("seq", mysql.INTEGER(), nullable=False),
        sa.Column("role", mysql.VARCHAR(length=16), nullable=False),
        sa.Column("content", mysql.MEDIUMTEXT(), nullable=False),
        sa.Column("status", mysql.VARCHAR(length=16), server_default=sa.text("'completed'"), nullable=False),
        sa.Column("client_message_id", mysql.VARCHAR(length=64), nullable=True),
        sa.Column("incognito", mysql.TINYINT(display_width=1), server_default=sa.text("0"), nullable=False),
        sa.Column("elapsed_ms", mysql.INTEGER(), nullable=True),
        sa.Column("trace_id", mysql.VARCHAR(length=64), nullable=True),
        sa.Column("feedback", mysql.VARCHAR(length=8), nullable=True),
        sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conv_id", "seq", name="uk_conv_seq"),
        sa.UniqueConstraint("conv_id", "client_message_id", name="uk_conv_client_msg"),
        **_TABLE_KW,
    )
    op.create_index("idx_user_conv_seq", "coach_message", ["user_id", "conv_id", "seq"])

    # 9c. coach_message_extra（垂直副表，仅非空写入，LLM 热路径不 JOIN）
    op.create_table(
        "coach_message_extra",
        sa.Column("message_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("conv_id", mysql.VARCHAR(length=36), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("steps", mysql.JSON(), nullable=True),
        sa.Column("notices", mysql.JSON(), nullable=True),
        sa.Column("action_cards", mysql.JSON(), nullable=True),
        sa.Column("usage_json", mysql.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("message_id"),
        **_TABLE_KW,
    )
    op.create_index("idx_user_conv", "coach_message_extra", ["user_id", "conv_id"])

    # 10. coach_action_ticket
    op.create_table(
        "coach_action_ticket",
        sa.Column("ticket_id", mysql.VARCHAR(length=40), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("action_type", mysql.VARCHAR(length=40), nullable=False),
        sa.Column("title", mysql.VARCHAR(length=120), server_default=sa.text("''"), nullable=False),
        sa.Column("summary", mysql.VARCHAR(length=500), server_default=sa.text("''"), nullable=False),
        sa.Column("warning", mysql.VARCHAR(length=500), server_default=sa.text("''"), nullable=False),
        sa.Column("details", mysql.JSON(), nullable=False),
        sa.Column("status", mysql.VARCHAR(length=16), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempt", mysql.VARCHAR(length=40), nullable=True),
        sa.Column("payload", mysql.JSON(), nullable=False),
        sa.Column("result", mysql.JSON(), nullable=True),
        sa.Column("expires_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("started_at", mysql.DATETIME(fsp=3), nullable=True),
        sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.PrimaryKeyConstraint("ticket_id"),
        **_TABLE_KW,
    )
    op.create_index("idx_user_status_exp", "coach_action_ticket", ["user_id", "status", "expires_at"])
    op.create_index("idx_created_at", "coach_action_ticket", ["created_at"])


def downgrade() -> None:
    op.drop_index("idx_created_at", table_name="coach_action_ticket")
    op.drop_index("idx_user_status_exp", table_name="coach_action_ticket")
    op.drop_table("coach_action_ticket")

    op.drop_index("idx_user_conv", table_name="coach_message_extra")
    op.drop_table("coach_message_extra")

    op.drop_index("idx_user_conv_seq", table_name="coach_message")
    op.drop_table("coach_message")

    op.drop_index("idx_incognito_last_msg", table_name="coach_conversation")
    op.drop_index("idx_user_last", table_name="coach_conversation")
    op.drop_table("coach_conversation")

    op.drop_index("idx_user_failed", table_name="coach_stage1_failed")
    op.drop_table("coach_stage1_failed")

    op.drop_index("idx_updated", table_name="coach_stage1_pending")
    op.drop_table("coach_stage1_pending")

    op.drop_index("idx_rejected_at", table_name="coach_rejected_note")
    op.drop_table("coach_rejected_note")

    op.drop_table("coach_user_meta")

    op.drop_index("idx_status_user", table_name="coach_note")
    op.drop_index("idx_status_expires", table_name="coach_note")
    op.drop_index("idx_user_status", table_name="coach_note")
    op.drop_table("coach_note")

    op.drop_table("coach_plan")

    op.drop_index("idx_user_status", table_name="coach_health_proposal")
    op.drop_table("coach_health_proposal")

    op.drop_table("coach_health")
