"""what a chat's model remembers, and a model that waits for an agent at work

Revision ID: 0030
Revises: 0029
Create Date: 2027-01-01

Additive only (ADR-092).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("cli_workspaces", sa.Column("token_limit", sa.Integer(), nullable=True))
    op.add_column("cli_sessions", sa.Column("token_limit", sa.Integer(), nullable=True))
    op.add_column(
        "cli_sessions", sa.Column("clears", JSONVariant, nullable=False, server_default="[]")
    )
    op.add_column("cli_sessions", sa.Column("next_model", JSONVariant, nullable=True))


def downgrade() -> None:
    op.drop_column("cli_sessions", "next_model")
    op.drop_column("cli_sessions", "clears")
    op.drop_column("cli_sessions", "token_limit")
    op.drop_column("cli_workspaces", "token_limit")
