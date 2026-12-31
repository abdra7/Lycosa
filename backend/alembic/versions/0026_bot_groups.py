"""several bots in one chat

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-31

Additive only (ADR-087). A group is one shared transcript; each of its bots keeps an
ordinary session of its own behind it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def _when(name: str, *, now: bool = True, nullable: bool = False) -> sa.Column:
    default = sa.func.now() if now else None
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=nullable)


def _group(**kwargs) -> sa.Column:
    fk = sa.ForeignKey("bot_groups.id", ondelete="CASCADE")
    return sa.Column("group_id", sa.Uuid(), fk, nullable=False, **kwargs)


def upgrade() -> None:
    op.create_table(
        "bot_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_type", sa.String(16), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("routing_mode", sa.String(16), nullable=False),
        sa.Column("max_hops", sa.Integer(), nullable=False),
        sa.Column("may_ask_each_other", sa.Boolean(), nullable=False),
        sa.Column("share_folder_content", sa.Boolean(), nullable=False),
        sa.Column("next_seq", sa.Integer(), nullable=False),
        _when("created_at"),
        _when("updated_at"),
    )
    op.create_index("ix_bot_groups_owner_id", "bot_groups", ["owner_id"])
    op.create_table(
        "bot_group_members",
        _group(primary_key=True),
        sa.Column(
            "bot_id",
            sa.Uuid(),
            sa.ForeignKey("cli_workspaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("cli_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("place", sa.Integer(), nullable=False),
        sa.Column("words", JSONVariant, nullable=False),
        sa.Column("sums_up", sa.Boolean(), nullable=False),
        sa.Column("last_given", sa.Integer(), nullable=False),
        sa.Column("knows_folder", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("session_id", name="uq_bot_group_members_session_id"),
    )
    op.create_index("ix_bot_group_members_bot_id", "bot_group_members", ["bot_id"])
    op.create_table(
        "bot_group_messages",
        _group(primary_key=True),
        sa.Column("message_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("bot_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(60), nullable=True),
        sa.Column("icon", sa.String(40), nullable=True),
        sa.Column("color", sa.String(7), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("from_folder", sa.Boolean(), nullable=False),
        sa.Column("did", JSONVariant, nullable=True),
        sa.Column("steps", JSONVariant, nullable=True),
        sa.Column("action_id", sa.Uuid(), nullable=True),
        sa.Column("action", JSONVariant, nullable=True),
        sa.Column("action_state", sa.String(16), nullable=True),
        sa.Column("action_workflow_id", sa.Uuid(), nullable=True),
        _when("created_at"),
        sa.UniqueConstraint("action_id", name="uq_bot_group_messages_action_id"),
    )
    op.create_table(
        "bot_group_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _group(),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("hops", sa.Integer(), nullable=False),
        sa.Column("max_hops", sa.Integer(), nullable=False),
        sa.Column("turns", JSONVariant, nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        _when("started_at"),
        _when("finished_at", now=False, nullable=True),
        _when("heartbeat_at", now=False, nullable=True),
    )
    op.create_index("ix_bot_group_runs_group_id", "bot_group_runs", ["group_id"])


def downgrade() -> None:
    # without these tables, a version before this one would list the bots' chats of a
    # group among their own
    chats = "SELECT session_id FROM bot_group_members"
    op.execute(f"UPDATE tasks SET cli_session_id = NULL WHERE cli_session_id IN ({chats})")
    op.execute(
        "CREATE TEMPORARY TABLE _group_chats AS SELECT session_id AS id FROM bot_group_members"
    )
    for table in ("bot_group_runs", "bot_group_messages", "bot_group_members", "bot_groups"):
        op.drop_table(table)
    op.execute("DELETE FROM cli_sessions WHERE id IN (SELECT id FROM _group_chats)")
    op.execute("DROP TABLE _group_chats")
