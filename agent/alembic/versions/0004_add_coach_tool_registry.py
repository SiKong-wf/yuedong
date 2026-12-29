"""Add coach_tool_registry table for DB-driven deferred tool catalog.

Revision ID: 0004_add_coach_tool_registry
Revises: 0003_drop_session_summaries
Create Date: 2026-12-28 11:15:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0004_add_coach_tool_registry"
down_revision: Union[str, Sequence[str], None] = "0003_drop_session_summaries"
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


def upgrade() -> None:
    if not _has_table("coach_tool_registry"):
        op.create_table(
            "coach_tool_registry",
            sa.Column("tool_name", mysql.VARCHAR(length=64), nullable=False),
            sa.Column("category", mysql.VARCHAR(length=32), server_default=sa.text("'core'"), nullable=False),
            sa.Column("mount_mode", mysql.VARCHAR(length=16), server_default=sa.text("'deferred'"), nullable=False),
            sa.Column("short_desc", mysql.VARCHAR(length=160), server_default=sa.text("''"), nullable=False),
            sa.Column("full_schema", mysql.JSON(), nullable=False),
            sa.Column("role_scope", mysql.VARCHAR(length=16), server_default=sa.text("'all'"), nullable=False),
            sa.Column("allow_incognito", mysql.TINYINT(display_width=1), server_default=sa.text("1"), nullable=False),
            sa.Column("read_only", mysql.TINYINT(display_width=1), server_default=sa.text("0"), nullable=False),
            sa.Column("enabled", mysql.TINYINT(display_width=1), server_default=sa.text("1"), nullable=False),
            sa.Column("sort_order", mysql.INTEGER(), server_default=sa.text("100"), nullable=False),
            sa.Column("updated_at", mysql.DATETIME(fsp=3), nullable=False),
            sa.PrimaryKeyConstraint("tool_name"),
            **_TABLE_KW,
        )
        op.create_index(
            "idx_enabled_mode_order",
            "coach_tool_registry",
            ["enabled", "mount_mode", "sort_order", "tool_name"],
        )


def downgrade() -> None:
    if _has_table("coach_tool_registry"):
        op.drop_index("idx_enabled_mode_order", table_name="coach_tool_registry")
        op.drop_table("coach_tool_registry")
