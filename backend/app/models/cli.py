"""Persistent, principal-owned workspaces: the desktop's CLI view, and the
agent workflows of its Workflows page (ADR-058), which the CLI never lists."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONVariant, TimestampMixin, UUIDPkMixin


class CliWorkspace(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "cli_workspaces"
    __table_args__ = (UniqueConstraint("owner_type", "owner_id", "normalized_name"),)

    owner_type: Mapped[str] = mapped_column(String(16))
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    name: Mapped[str] = mapped_column(String(60))
    normalized_name: Mapped[str] = mapped_column(String(180))
    kind: Mapped[str] = mapped_column(String(16), default="cli", server_default="cli")
    # of each agent of a workflow, since its last clear; NULL: none (ADR-092)
    token_limit: Mapped[int | None] = mapped_column(Integer)


class CliSession(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "cli_sessions"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cli_workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(60))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    # Preserve an unavailable node's identity instead of silently unpinning
    # the session and running its next prompt on another computer.
    node_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    # an agent of a workflow (ADR-058, migration 0020)
    purpose: Mapped[str | None] = mapped_column(Text())  # the agent's job, told to its model
    color: Mapped[str | None] = mapped_column(String(7))  # "#rrggbb"; NULL is the app's own
    # its incoming connections: ids of the agents that work before it and
    # whose latest answer goes with each of its prompts
    depends_on: Mapped[list[str]] = mapped_column(JSONVariant, default=list, server_default="[]")
    # {id of an If block before it: "yes" | "no"}, the side its connection comes from
    branches: Mapped[dict[str, str]] = mapped_column(JSONVariant, default=dict, server_default="{}")
    # {x, y} where the user put its card; NULL leaves the place to the page
    position: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)
    # NULL: as the workflow says; 0: none (ADR-092, migration 0030)
    token_limit: Mapped[int | None] = mapped_column(Integer)
    # when its model began to remember anew, the last one last: services/memory.py
    clears: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, default=list, server_default="[]"
    )
    # {settings, node_id} that it takes when its work is done: its model, mode and consent
    next_model: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)


class WorkflowBlock(TimestampMixin, Base):
    """What a card that is not an agent does (ADR-062): it judges an answer, asks
    a web address, or starts the workflow."""

    __tablename__ = "workflow_blocks"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cli_sessions.id", ondelete="CASCADE"), primary_key=True
    )
    type: Mapped[str] = mapped_column(String(16))  # if | http | schedule | webhook
    # app/schemas/blocks.py; the values of headers and a webhook's token are sealed
    config: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    # {status, at, output?, error?} of the last time it did something
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    hook_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)


class AgentWorkflowRun(UUIDPkMixin, TimestampMixin, Base):
    """One run of an agent workflow: each agent after the ones before it."""

    __tablename__ = "agent_workflow_runs"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cli_workspaces.id", ondelete="CASCADE"), index=True
    )
    input: Mapped[str] = mapped_column(Text())
    # names and sizes of its pasted texts (ADR-088, migration 0027)
    attachments: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONVariant)
    status: Mapped[str] = mapped_column(String(16))  # running | succeeded | failed | stopped
    # {session id: {name, status, error?, retry_at?, started_at?, finished_at?}}; a step
    # is waiting | running | succeeded | failed | skipped | stopped. An If block's has
    # `took` ("yes" | "no"); one that is skipped because of it has `off`
    steps: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    error: Mapped[str | None] = mapped_column(Text())
    started_by: Mapped[str | None] = mapped_column(String(60))  # a block's name; NULL: the user
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # lease (as ADR-034): renewed by the worker that runs it
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
