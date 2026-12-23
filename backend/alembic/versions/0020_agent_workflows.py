"""agent workflows: the board on the Workflows page

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-23

Additive only (ADR-058). `cli_workspaces.kind` keeps the Workflows page's agent
workflows apart from the CLI's workspaces; every existing row is "cli". A
session gets a job for its model (`purpose`), a card color, its incoming
connections (`depends_on`, a list of session ids) and its place on the board.
`agent_workflow_runs` holds the runs.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def _when(name: str, **options) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), **options)


def upgrade() -> None:
    op.add_column(
        "cli_workspaces",
        sa.Column("kind", sa.String(16), server_default="cli", nullable=False),
    )
    op.add_column("cli_sessions", sa.Column("purpose", sa.Text(), nullable=True))
    op.add_column("cli_sessions", sa.Column("color", sa.String(7), nullable=True))
    op.add_column(
        "cli_sessions",
        sa.Column("depends_on", JSONVariant, server_default=sa.text("'[]'"), nullable=False),
    )
    op.add_column("cli_sessions", sa.Column("position", JSONVariant, nullable=True))
    op.create_table(
        "agent_workflow_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("cli_workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("input", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("steps", JSONVariant, nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        _when("started_at", nullable=False),
        _when("finished_at", nullable=True),
        _when("heartbeat_at", nullable=True),
        _when("created_at", server_default=sa.func.now(), nullable=False),
        _when("updated_at", server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_agent_workflow_runs_workspace_id", "agent_workflow_runs", ["workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_workflow_runs_workspace_id", "agent_workflow_runs")
    op.drop_table("agent_workflow_runs")
    with op.batch_alter_table("cli_sessions") as batch:
        for column in ("position", "depends_on", "color", "purpose"):
            batch.drop_column(column)
    with op.batch_alter_table("cli_workspaces") as batch:
        batch.drop_column("kind")
