"""Drop obsolete latest_session_summaries column from coach_user_meta.

Revision ID: 0003_drop_session_summaries
Revises: 0002_drop_legacy_private_until
Create Date: 2026-12-28 09:35:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0003_drop_session_summaries"
down_revision: Union[str, Sequence[str], None] = "0002_drop_legacy_private_until"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return any(col["name"] == column_name for col in inspector.get_columns(table_name))


def upgrade() -> None:
    if _has_column("coach_user_meta", "latest_session_summaries"):
        op.drop_column("coach_user_meta", "latest_session_summaries")


def downgrade() -> None:
    if not _has_column("coach_user_meta", "latest_session_summaries"):
        op.add_column(
            "coach_user_meta",
            sa.Column("latest_session_summaries", mysql.JSON(), nullable=True),
        )
        op.execute(
            sa.text(
                "UPDATE coach_user_meta "
                "SET latest_session_summaries = JSON_ARRAY() "
                "WHERE latest_session_summaries IS NULL"
            )
        )
        op.alter_column(
            "coach_user_meta",
            "latest_session_summaries",
            existing_type=mysql.JSON(),
            nullable=False,
        )
