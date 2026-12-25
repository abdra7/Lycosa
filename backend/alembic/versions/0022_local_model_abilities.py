"""what a local model can do, set by the user

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-24

Additive only (ADR-064). Most programs that run models give little more than a
name. `nodes.model_abilities` holds what the user says such a model can do;
NULL is nothing set.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("nodes", sa.Column("model_abilities", JSONVariant, nullable=True))


def downgrade() -> None:
    op.drop_column("nodes", "model_abilities")
