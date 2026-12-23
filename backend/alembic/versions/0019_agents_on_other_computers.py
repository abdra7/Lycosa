"""agents on other computers: the way back to each node, its default model

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-23

Additive only (Sprint 18). `nodes.reachability` holds the last test of the
connection from the controller to the node's agent. NULL means it was never
tested. `nodes.default_model` ({runtime, name}) is the model the user chose for
that computer. NULL means none, and Lycosa picks one that can chat.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("nodes", sa.Column("reachability", JSONVariant, nullable=True))
    op.add_column("nodes", sa.Column("default_model", JSONVariant, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("nodes") as batch:
        batch.drop_column("default_model")
        batch.drop_column("reachability")
