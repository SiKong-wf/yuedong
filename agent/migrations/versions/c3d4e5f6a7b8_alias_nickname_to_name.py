"""alias fix: nickname belongs to profile.name

Revision ID: c3d4e5f6a7b8
Revises: b7c8d9e0f1a2
Create Date: 2026-11-09

把 nickname / preferred_name / display_name / 昵称 / 称呼 统一映射到 profile.name。
之前 nickname 映射到 profile.nickname，导致“用户自报姓名”被当成昵称单独存一条。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b7c8d9e0f1a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NAME_ALIASES = (
    ("nickname", "profile.name"),
    ("preferred_name", "profile.name"),
    ("display_name", "profile.name"),
    ("昵称", "profile.name"),
    ("称呼", "profile.name"),
)


def upgrade() -> None:
    values = ", ".join(
        f"('{alias}', '{canonical}', 'profile', 'active', 'seed', now(), now())"
        for alias, canonical in NAME_ALIASES
    )
    op.execute(sa.text(
        "INSERT INTO agent_memory_key_alias "
        "(alias, canonical_key, memory_type, status, source, created_at, updated_at) "
        f"VALUES {values} "
        "ON CONFLICT (alias) DO UPDATE SET "
        "canonical_key = EXCLUDED.canonical_key, "
        "memory_type = EXCLUDED.memory_type, "
        "status = 'active', source = 'seed', updated_at = now()"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "UPDATE agent_memory_key_alias "
        "SET canonical_key = 'profile.nickname', updated_at = now() "
        "WHERE alias = 'nickname'"
    ))
    op.execute(sa.text(
        "DELETE FROM agent_memory_key_alias "
        "WHERE alias IN ('preferred_name', 'display_name', '昵称', '称呼')"
    ))
