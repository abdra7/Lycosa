"""The owner's corrections to detected hardware (Sprint 17 Phase B): a device's
memory, a device the probes missed, or system RAM, per node.

Revision ID: 0017
Revises: 0016
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_hardware_overrides",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "node_id", sa.Uuid(), sa.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("device_key", sa.String(120), nullable=False),
        sa.Column("memory_gb", sa.Float(), nullable=True),
        sa.Column("added", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("vendor", sa.String(20), nullable=True),
        sa.Column("backend", sa.String(10), nullable=True),
        sa.Column("memory_kind", sa.String(10), nullable=True),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column(
            "updated_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("node_id", "device_key"),
    )
    op.create_index("ix_node_hardware_overrides_node_id", "node_hardware_overrides", ["node_id"])


def downgrade() -> None:
    op.drop_index("ix_node_hardware_overrides_node_id", "node_hardware_overrides")
    op.drop_table("node_hardware_overrides")
