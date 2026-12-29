"""Drop legacy coach_conversation.task_state and add coach_tool_result table.

Revision ID: 0005_add_coach_tool_result
Revises: 0004_add_coach_tool_registry
Create Date: 2026-12-28 16:08:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0005_add_coach_tool_result"
down_revision: Union[str, Sequence[str], None] = "0004_add_coach_tool_registry"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_KW = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def _has_table(table_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return table_name in inspector.get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table_name not in inspector.get_table_names():
        return False
    return any(col["name"] == column_name for col in inspector.get_columns(table_name))


def upgrade() -> None:
    if _has_column("coach_conversation", "task_state"):
        op.drop_column("coach_conversation", "task_state")

    if not _has_table("coach_tool_result"):
        op.create_table(
            "coach_tool_result",
            sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
            sa.Column("ref_id", mysql.VARCHAR(length=32), nullable=False),
            sa.Column("user_id", mysql.BIGINT(), nullable=False),
            sa.Column("conv_id", mysql.VARCHAR(length=36), nullable=False),
            sa.Column("message_id", mysql.BIGINT(), nullable=False),
            sa.Column("message_seq", mysql.INTEGER(), nullable=False),
            sa.Column("step_idx", mysql.INTEGER(), nullable=False),
            sa.Column("tool_name", mysql.VARCHAR(length=64), nullable=False),
            sa.Column("recall_mode", mysql.VARCHAR(length=16), nullable=False),
            sa.Column("incognito", mysql.TINYINT(display_width=1), server_default=sa.text("0"), nullable=False),
            sa.Column("notes_revision", mysql.BIGINT(), nullable=True),
            sa.Column("summary", mysql.VARCHAR(length=160), server_default=sa.text("''"), nullable=False),
            sa.Column("payload_json", mysql.MEDIUMTEXT(), nullable=False),
            sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("ref_id", name="uk_ref_id"),
            **_TABLE_KW,
        )
        op.create_index(
            "idx_user_conv_incog_seq",
            "coach_tool_result",
            ["user_id", "conv_id", "incognito", "message_seq", "step_idx"],
        )
        op.create_index(
            "idx_user_conv_msg",
            "coach_tool_result",
            ["user_id", "conv_id", "message_id"],
        )


def downgrade() -> None:
    if _has_table("coach_tool_result"):
        op.drop_index("idx_user_conv_msg", table_name="coach_tool_result")
        op.drop_index("idx_user_conv_incog_seq", table_name="coach_tool_result")
        op.drop_table("coach_tool_result")

    if not _has_column("coach_conversation", "task_state"):
        op.add_column(
            "coach_conversation",
            sa.Column("task_state", mysql.JSON(), nullable=True),
        )
