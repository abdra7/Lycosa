"""long pasted texts beside a message

Revision ID: 0027
Revises: 0026
Create Date: 2027-01-01

Additive only (ADR-088). The text of a message names its attachments; the message keeps
their names and sizes, and this table their content.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def _when(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "attachments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_type", sa.String(16), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("place_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("chars", sa.Integer(), nullable=False),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        _when("created_at"),
        _when("updated_at"),
    )
    op.create_index("ix_attachments_place_id", "attachments", ["place_id"])
    op.add_column("bot_group_messages", sa.Column("attachments", JSONVariant, nullable=True))
    op.add_column("agent_workflow_runs", sa.Column("attachments", JSONVariant, nullable=True))


def downgrade() -> None:
    op.drop_column("agent_workflow_runs", "attachments")
    op.drop_column("bot_group_messages", "attachments")
    op.drop_index("ix_attachments_place_id", table_name="attachments")
    op.drop_table("attachments")
