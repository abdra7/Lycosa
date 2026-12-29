"""what the Usage page adds up

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-29

Additive only (ADR-079). Four facts about a request that were known when it ended
and not kept: how much of the input came from the provider's cache, how much of
the output was reasoning, which model answered where only a name such as "default"
was asked for, and what the tokens cost at the provider's public price. All are
empty for earlier rows: nothing is worked out afterwards.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("llm_usage", sa.Column("cached_tokens", sa.Integer(), nullable=True))
    op.add_column("llm_usage", sa.Column("reasoning_tokens", sa.Integer(), nullable=True))
    op.add_column("llm_usage", sa.Column("answered_model", sa.String(200), nullable=True))
    op.add_column("llm_usage", sa.Column("list_cost", sa.Numeric(18, 8), nullable=True))


def downgrade() -> None:
    for column in ("list_cost", "answered_model", "reasoning_tokens", "cached_tokens"):
        op.drop_column("llm_usage", column)
