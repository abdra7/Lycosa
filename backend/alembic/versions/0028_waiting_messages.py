"""messages that wait while an agent works

Revision ID: 0028
Revises: 0027
Create Date: 2027-01-01

Additive only (ADR-089).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def _when(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "waiting_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_type", sa.String(16), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("place_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("attachments", JSONVariant, nullable=True),
        sa.Column("steer", sa.Boolean(), nullable=False),
        sa.Column("held", sa.Boolean(), nullable=False),
        sa.Column("problem", sa.Text(), nullable=True),
        _when("created_at"),
        _when("updated_at"),
    )
    op.create_index("ix_waiting_messages_place_id", "waiting_messages", ["place_id"])


def downgrade() -> None:
    op.drop_index("ix_waiting_messages_place_id", table_name="waiting_messages")
    op.drop_table("waiting_messages")
