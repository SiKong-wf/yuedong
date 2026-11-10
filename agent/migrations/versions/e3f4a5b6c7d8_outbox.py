"""agent_outbox 与 agent_event_consumed。

Revision ID: e3f4a5b6c7d8
Revises: c3d4e5f6a7b8
Create Date: 2026-11-10

事务性 outbox 表：业务写入与事件入队同事务提交，publisher 轮询待发布事件并标记结果；
消费幂等表：consumer 按 event_id 去重，保证至少一次投递下业务只处理一次。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, Sequence[str], None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_outbox",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("aggregate_id", sa.String(64)),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
    )
    # publisher 只按 status + next_retry_at 取到期事件
    op.create_index("idx_outbox_poll", "agent_outbox", ["status", "next_retry_at"])

    op.create_table(
        "agent_event_consumed",
        sa.Column("event_id", sa.String(64), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("agent_event_consumed")
    op.drop_index("idx_outbox_poll", table_name="agent_outbox")
    op.drop_table("agent_outbox")
