"""Persistent, principal-owned workspaces: the desktop's CLI view, and the
agent workflows of its Workflows page (ADR-058), which the CLI never lists."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint, Uuid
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
    # {x, y} where the user put its card; NULL leaves the place to the page
    position: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)


class AgentWorkflowRun(UUIDPkMixin, TimestampMixin, Base):
    """One run of an agent workflow: each agent after the ones before it."""

    __tablename__ = "agent_workflow_runs"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cli_workspaces.id", ondelete="CASCADE"), index=True
    )
    input: Mapped[str] = mapped_column(Text())
    status: Mapped[str] = mapped_column(String(16))  # running | succeeded | failed | stopped
    # {session id: {name, status, error?, retry_at?, started_at?, finished_at?}}; a step
    # is waiting | running | succeeded | failed | skipped | stopped
    steps: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    error: Mapped[str | None] = mapped_column(Text())
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # lease (as ADR-034): renewed by the worker that runs it
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
