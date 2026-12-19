"""agent session lease: heartbeat_at on agent_sessions

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-20

Additive only: one nullable column (ADR-052, the ADR-034 lease applied to
agent turns). Every worker renews it while it runs a session's turn; the
leader fails `running` sessions whose lease lapsed, so a controller restart
no longer leaves a CLI agent stuck in "running". Rows from before this
revision stay NULL and the reaper falls back to their `updated_at`.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_sessions", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch:
        batch.drop_column("heartbeat_at")
