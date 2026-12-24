"""workflow blocks: If, Schedule, HTTP request and Webhook on the board

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-24

Additive only (ADR-062). A block is a card like an agent (a `cli_sessions` row)
with a row in `workflow_blocks` that says what it does. `branches` names the
side of an If block ("yes" or "no") for the connections that come from one.
`started_by` is the block that started a run; NULL is the user.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def _when(name: str, **options) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), **options)


def upgrade() -> None:
    op.create_table(
        "workflow_blocks",
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("cli_sessions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("config", JSONVariant, nullable=False),
        sa.Column("result", JSONVariant, nullable=True),
        _when("next_run_at", nullable=True),
        sa.Column("hook_hash", sa.String(64), nullable=True),
        _when("created_at", server_default=sa.func.now(), nullable=False),
        _when("updated_at", server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_workflow_blocks_next_run_at", "workflow_blocks", ["next_run_at"])
    op.create_index("ix_workflow_blocks_hook_hash", "workflow_blocks", ["hook_hash"], unique=True)
    op.add_column(
        "cli_sessions",
        sa.Column("branches", JSONVariant, server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column("agent_workflow_runs", sa.Column("started_by", sa.String(60), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("agent_workflow_runs") as batch:
        batch.drop_column("started_by")
    with op.batch_alter_table("cli_sessions") as batch:
        batch.drop_column("branches")
    op.drop_index("ix_workflow_blocks_hook_hash", "workflow_blocks")
    op.drop_index("ix_workflow_blocks_next_run_at", "workflow_blocks")
    op.drop_table("workflow_blocks")
