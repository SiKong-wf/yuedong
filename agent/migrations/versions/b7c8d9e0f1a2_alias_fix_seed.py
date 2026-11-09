"""alias fix: seed additional synonyms

Revision ID: b7c8d9e0f1a2
Revises: 9f1c2d3e4a5b
Create Date: 2026-11-09

补齐第一批迁移之后发现的常见同义 key：
- nickname / knee_discomfort / morning_running_preference
- 每周训练次数相关的多种写法统一到 constraint.max_weekly_training_sessions

使用 ON CONFLICT 保证已手工插入过的环境也能安全执行。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7c8d9e0f1a2"
down_revision: Union[str, Sequence[str], None] = "9f1c2d3e4a5b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ALIAS_ROWS = (
    ("nickname", "profile.nickname", "profile"),
    ("knee_discomfort", "constraint.knee_injury", "constraint"),
    ("morning_running_preference", "preference.training_time", "preference"),
    ("max_training_sessions_per_week", "constraint.max_weekly_training_sessions", "constraint"),
    ("max_weekly_training_sessions", "constraint.max_weekly_training_sessions", "constraint"),
    ("weekly_training_sessions", "constraint.max_weekly_training_sessions", "constraint"),
    ("training_sessions_per_week", "constraint.max_weekly_training_sessions", "constraint"),
    ("每周训练次数", "constraint.max_weekly_training_sessions", "constraint"),
    ("每周训练上限", "constraint.max_weekly_training_sessions", "constraint"),
)


def upgrade() -> None:
    values = ", ".join(
        f"('{alias}', '{canonical_key}', '{memory_type}', 'active', 'seed', now(), now())"
        for alias, canonical_key, memory_type in ALIAS_ROWS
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
    aliases = ", ".join(f"'{alias}'" for alias, _, _ in ALIAS_ROWS)
    op.execute(sa.text(
        f"DELETE FROM agent_memory_key_alias WHERE alias IN ({aliases})"
    ))
