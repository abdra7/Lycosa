"""pictures in a message

Revision ID: 0029
Revises: 0028
Create Date: 2027-01-01

Additive only (ADR-090). The pictures are files in the data folder; the table says whose they
are and what kind.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("attachments", sa.Column("media_type", sa.String(20), nullable=True))
    op.add_column("attachments", sa.Column("size", sa.Integer(), nullable=True))


def downgrade() -> None:
    # an older Lycosa would show a picture as an empty text
    op.execute("DELETE FROM attachments WHERE media_type IS NOT NULL")
    op.drop_column("attachments", "size")
    op.drop_column("attachments", "media_type")
