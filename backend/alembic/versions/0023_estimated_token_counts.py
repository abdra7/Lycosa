"""token counts that Lycosa estimated

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-24

Additive only (ADR-066). Some local programs give no token count. Lycosa then
estimates it, and `llm_usage.tokens_estimated` says so; every earlier row holds
only what the provider reported.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "llm_usage",
        sa.Column("tokens_estimated", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("llm_usage", "tokens_estimated")
