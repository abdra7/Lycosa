"""bots: made once, talked to in many chats

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-25

Additive only (ADR-070). A bot is a `cli_workspaces` row of the kind "bot" with a
row in `bots` for what only a bot has. Its chats are `cli_sessions`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def _when(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "bots",
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("cli_workspaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("description", sa.String(300), nullable=False),
        sa.Column("icon", sa.String(40), nullable=True),
        sa.Column("color", sa.String(7), nullable=True),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("settings", JSONVariant, nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("stopped", sa.Boolean(), nullable=False),
        _when("created_at"),
        _when("updated_at"),
    )


def downgrade() -> None:
    # without the table, a version before this one would keep workspaces that no
    # page shows and nobody can delete
    op.execute(
        "UPDATE tasks SET cli_session_id = NULL WHERE cli_session_id IN (SELECT s.id FROM "
        "cli_sessions s JOIN cli_workspaces w ON w.id = s.workspace_id WHERE w.kind = 'bot')"
    )
    op.drop_table("bots")
    op.execute("DELETE FROM cli_workspaces WHERE kind = 'bot'")
