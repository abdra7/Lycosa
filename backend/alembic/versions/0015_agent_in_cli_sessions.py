"""Agent sessions live inside CLI sessions (Sprint 17 §13).

Additive on purpose: 0014 may already be applied on a local install, so the
link is a new column instead of a rewrite of 0014. At most one agent session
per CLI session; deleting the CLI session deletes its agent session, events
and approvals.

Revision ID: 0015
Revises: 0014
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch:
        batch.add_column(sa.Column("cli_session_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_agent_sessions_cli_session_id",
            "cli_sessions",
            ["cli_session_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_unique_constraint("uq_agent_sessions_cli_session_id", ["cli_session_id"])


def downgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch:
        batch.drop_constraint("uq_agent_sessions_cli_session_id", type_="unique")
        batch.drop_constraint("fk_agent_sessions_cli_session_id", type_="foreignkey")
        batch.drop_column("cli_session_id")
