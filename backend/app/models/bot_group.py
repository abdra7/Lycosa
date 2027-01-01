"""Several bots in one chat (ADR-087): one shared transcript, and behind it a chat of
its own for each bot, which is an ordinary session of that bot."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONVariant, TimestampMixin, UUIDPkMixin


class BotGroup(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "bot_groups"

    owner_type: Mapped[str] = mapped_column(String(16))
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    name: Mapped[str] = mapped_column(String(60))
    routing_mode: Mapped[str] = mapped_column(String(16), default="fitting")
    max_hops: Mapped[int] = mapped_column(Integer, default=3)
    may_ask_each_other: Mapped[bool] = mapped_column(Boolean, default=False)
    share_folder_content: Mapped[bool] = mapped_column(Boolean, default=False)
    # the number of the next message; whoever takes one keeps this row locked
    next_seq: Mapped[int] = mapped_column(Integer, default=1)


class BotGroupMember(Base):
    __tablename__ = "bot_group_members"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bot_groups.id", ondelete="CASCADE"), primary_key=True
    )
    bot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cli_workspaces.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    # its own chat behind the group
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cli_sessions.id", ondelete="CASCADE"), unique=True
    )
    place: Mapped[int] = mapped_column(Integer)
    words: Mapped[list[str]] = mapped_column(JSONVariant, default=list)
    sums_up: Mapped[bool] = mapped_column(Boolean, default=False)
    # the last message that its conversation with tools holds
    last_given: Mapped[int] = mapped_column(Integer, default=0)
    # that conversation can hold content of a folder: its own steps, or another's answer
    knows_folder: Mapped[bool] = mapped_column(Boolean, default=False)


class BotGroupMessage(Base):
    """A line of the shared transcript. Rows are only added; of a plan the state changes."""

    __tablename__ = "bot_group_messages"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bot_groups.id", ondelete="CASCADE"), primary_key=True
    )
    message_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    kind: Mapped[str] = mapped_column(String(8))  # user | bot | note (a line of Lycosa)
    # who, as it was then: the bot can have another name now, or be gone
    bot_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    name: Mapped[str | None] = mapped_column(String(60))
    icon: Mapped[str | None] = mapped_column(String(40))
    color: Mapped[str | None] = mapped_column(String(7))
    text: Mapped[str] = mapped_column(Text())
    # the user's: names and sizes of its pasted texts (ADR-088, migration 0027)
    attachments: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONVariant)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # content of a folder can be in it
    from_folder: Mapped[bool] = mapped_column(Boolean, default=False)
    # what the bot did for it, in numbers, and where its steps stand
    did: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)
    steps: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)
    # a workflow that the bot proposes: nothing of it exists before the user's yes
    action_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, unique=True)
    action: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)
    action_state: Mapped[str | None] = mapped_column(String(16))  # waiting | approved | discarded
    action_workflow_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    @property
    def plan(self) -> dict[str, Any] | None:
        if self.action is None:
            return None
        now = {"state": self.action_state, "workflow_id": self.action_workflow_id}
        return {**self.action, "id": self.action_id, **now}


class BotGroupRun(UUIDPkMixin, Base):
    """The answers to one message of the user."""

    __tablename__ = "bot_group_runs"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bot_groups.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[int] = mapped_column(Integer)
    # running | waiting | succeeded | failed | stopped | max_hops_reached
    status: Mapped[str] = mapped_column(String(20))
    hops: Mapped[int] = mapped_column(Integer, default=0)
    max_hops: Mapped[int] = mapped_column(Integer)
    # [{bot_id, name, why, status, error?, started_at?, finished_at?}]; a turn is
    # waiting | running | succeeded | failed | stopped | skipped
    turns: Mapped[list[dict[str, Any]]] = mapped_column(JSONVariant, default=list)
    error: Mapped[str | None] = mapped_column(Text())
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # lease (as ADR-034): renewed by the worker that runs it
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
