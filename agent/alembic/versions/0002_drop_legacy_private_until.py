"""Drop obsolete legacy_private_until column from coach_conversation.

Revision ID: 0002_drop_legacy_private_until
Revises: 0001_init_yuedong_coach
Create Date: 2026-12-27 13:15:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0002_drop_legacy_private_until"
down_revision: Union[str, Sequence[str], None] = "0001_init_yuedong_coach"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return any(col["name"] == column_name for col in inspector.get_columns(table_name))


def upgrade() -> None:
    if _has_column("coach_conversation", "legacy_private_until"):
        op.drop_column("coach_conversation", "legacy_private_until")


def downgrade() -> None:
    if not _has_column("coach_conversation", "legacy_private_until"):
        op.add_column(
            "coach_conversation",
            sa.Column(
                "legacy_private_until",
                mysql.INTEGER(),
                server_default=sa.text("0"),
                nullable=False,
            ),
        )
