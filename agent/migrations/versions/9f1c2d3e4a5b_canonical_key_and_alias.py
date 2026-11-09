"""canonical key and alias table

Revision ID: 9f1c2d3e4a5b
Revises: 65ca33f3a546
Create Date: 2026-11-09

给长期记忆增加系统统一身份 canonical_key：
- agent_memory.canonical_key / canonical_source
- agent_memory_decision.canonical_key / match_strategy / candidates_json
- agent_memory_key_alias 别名表
- pg_trgm 索引与 active 部分唯一索引
"""

from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "9f1c2d3e4a5b"
down_revision: Union[str, Sequence[str], None] = "65ca33f3a546"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ALIASES = (
    ("name", "profile.name", "profile"),
    ("user_name", "profile.name", "profile"),
    ("full_name", "profile.name", "profile"),
    ("real_name", "profile.name", "profile"),
    ("姓名", "profile.name", "profile"),
    ("occupation", "profile.occupation", "profile"),
    ("job", "profile.occupation", "profile"),
    ("profession", "profile.occupation", "profile"),
    ("职业", "profile.occupation", "profile"),
    ("running_experience", "profile.running_experience", "profile"),
    ("跑步经验", "profile.running_experience", "profile"),
    ("training_time", "preference.training_time", "preference"),
    ("workout_time", "preference.training_time", "preference"),
    ("训练时间", "preference.training_time", "preference"),
    ("knee_injury", "constraint.knee_injury", "constraint"),
    ("knee_pain", "constraint.knee_injury", "constraint"),
    ("膝盖受伤", "constraint.knee_injury", "constraint"),
    ("膝盖疼", "constraint.knee_injury", "constraint"),
    ("goal_10k", "goal.10k", "goal"),
    ("10k_goal", "goal.10k", "goal"),
    ("10公里目标", "goal.10k", "goal"),
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.add_column("agent_memory", sa.Column("canonical_key", sa.String(length=128), nullable=True))
    op.add_column("agent_memory", sa.Column("canonical_source", sa.String(length=16), nullable=True))
    op.add_column("agent_memory_decision", sa.Column("canonical_key", sa.String(length=128), nullable=True))
    op.add_column("agent_memory_decision", sa.Column("match_strategy", sa.String(length=32), nullable=True))
    op.add_column(
        "agent_memory_decision",
        sa.Column("candidates_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    op.create_table(
        "agent_memory_key_alias",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("alias", sa.String(length=64), nullable=False),
        sa.Column("canonical_key", sa.String(length=128), nullable=False),
        sa.Column("memory_type", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("alias", name="uk_memory_alias"),
    )

    op.create_index("idx_memory_canonical", "agent_memory", ["user_id", "canonical_key"], unique=False)
    op.create_index(
        "uk_memory_user_canonical_active",
        "agent_memory",
        ["user_id", "canonical_key"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND canonical_key IS NOT NULL"),
    )
    op.create_index(
        "idx_memory_value_trgm",
        "agent_memory",
        ["value"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"value": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_memory_key_trgm",
        "agent_memory",
        ["memory_key"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"memory_key": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_alias_trgm",
        "agent_memory_key_alias",
        ["alias"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"alias": "gin_trgm_ops"},
    )

    now = datetime.now(timezone.utc)
    alias_table = sa.table(
        "agent_memory_key_alias",
        sa.column("alias", sa.String),
        sa.column("canonical_key", sa.String),
        sa.column("memory_type", sa.String),
        sa.column("status", sa.String),
        sa.column("source", sa.String),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(alias_table, [
        {
            "alias": alias,
            "canonical_key": canonical_key,
            "memory_type": memory_type,
            "status": "active",
            "source": "seed",
            "created_at": now,
            "updated_at": now,
        }
        for alias, canonical_key, memory_type in ALIASES
    ])


def downgrade() -> None:
    op.drop_index("idx_alias_trgm", table_name="agent_memory_key_alias")
    op.drop_index("idx_memory_key_trgm", table_name="agent_memory")
    op.drop_index("idx_memory_value_trgm", table_name="agent_memory")
    op.drop_index("uk_memory_user_canonical_active", table_name="agent_memory")
    op.drop_index("idx_memory_canonical", table_name="agent_memory")
    op.drop_table("agent_memory_key_alias")
    op.drop_column("agent_memory_decision", "candidates_json")
    op.drop_column("agent_memory_decision", "match_strategy")
    op.drop_column("agent_memory_decision", "canonical_key")
    op.drop_column("agent_memory", "canonical_source")
    op.drop_column("agent_memory", "canonical_key")
