"""Agent sessions (ADR-047): a user's conversation with a model that can use
workspace tools on one node. Inference target (account + model) and execution
target (node + workspace) are both explicit on the session."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONVariant, TimestampMixin, UUIDPkMixin


class AgentSession(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "agent_sessions"

    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # the CLI session this agent runs in (Sprint 17 §13, migration 0015)
    cli_session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cli_sessions.id", ondelete="CASCADE"), unique=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(16))  # chat | plan | agent | autonomous
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("llm_provider_accounts.id", ondelete="SET NULL"), nullable=True
    )
    model: Mapped[str] = mapped_column(String(200))
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True
    )
    workspace: Mapped[str] = mapped_column(String(1024))
    # idle | running | awaiting_approval | stopped | failed
    status: Mapped[str] = mapped_column(String(24), default="idle")
    # conversation for the model + calls waiting for approval
    state: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    next_seq: Mapped[int] = mapped_column(Integer, default=1)
    # lease on a running turn (ADR-052, migration 0018): renewed by the worker
    # running it, so the leader can fail turns a crash or restart orphaned
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentEvent(UUIDPkMixin, Base):
    __tablename__ = "agent_events"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    # user | assistant | tool_call | tool_result | approval_requested | approval_decided
    # | tool_denied | rollback | error | finish | stopped
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentApproval(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "agent_approvals"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True
    )
    call_id: Mapped[str] = mapped_column(String(120))
    tool: Mapped[str] = mapped_column(String(64))
    args_sha256: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    risk: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(
        String(16), default="pending"
    )  # pending|approved|rejected|expired
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentCommandRule(UUIDPkMixin, TimestampMixin, Base):
    """A user's standing decision about terminal commands in one workspace on one
    computer (ADR-049), like Claude Code's `Bash(npm run *)` rules. "Yes, and
    don't ask again" saves an allow rule; deny rules block a command outright."""

    __tablename__ = "agent_command_rules"
    __table_args__ = (UniqueConstraint("owner_user_id", "node_id", "workspace", "kind", "pattern"),)

    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    workspace: Mapped[str] = mapped_column(String(1024))
    kind: Mapped[str] = mapped_column(String(8))  # allow | deny
    pattern: Mapped[str] = mapped_column(String(500))
