import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONVariant, TimestampMixin, UUIDPkMixin


class NodeStatus(enum.StrEnum):
    REGISTERED = "registered"
    ONLINE = "online"
    OFFLINE = "offline"


class NodeRole(enum.StrEnum):
    AI_COMPUTE = "ai_compute"
    HYBRID = "hybrid"
    KNOWLEDGE = "knowledge"
    TOOL = "tool"
    VISION = "vision"
    STORAGE = "storage"


class Node(UUIDPkMixin, TimestampMixin, Base):
    """A device in the fabric.

    `hardware_profile` holds the raw registration payload; the normalized
    columns are denormalized from it for scheduler queries (Sprint 5).
    """

    __tablename__ = "nodes"

    name: Mapped[str] = mapped_column(String(100))
    status: Mapped[NodeStatus] = mapped_column(
        Enum(
            NodeStatus, values_callable=lambda e: [m.value for m in e], native_enum=False, length=20
        ),
        default=NodeStatus.REGISTERED,
    )
    role: Mapped[str | None] = mapped_column(String(50))
    hardware_profile: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)

    # recommendation engine output, recomputed on every (re-)registration;
    # `role` above stays operator-assigned and is never touched by the engine
    recommended_role: Mapped[str | None] = mapped_column(String(50))
    recommendation_confidence: Mapped[float | None] = mapped_column(Float)
    recommendation_rationale: Mapped[list[str] | None] = mapped_column(JSONVariant)

    # liveness: set by heartbeats, cleared to offline by the sweeper (ADR-011)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)

    # exec API contact info sent by the agent at registration; token is the
    # credential the controller presents when dispatching (ADR-011)
    agent_url: Mapped[str | None] = mapped_column(String(255))
    agent_token: Mapped[str | None] = mapped_column(String(128))

    # can the controller reach the agent? {ok, code, message, checked_at},
    # from the check of the way back (services/node_link.py); ok is null until
    # the first check. "Online" only says the agent can reach the controller.
    reachability: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant)

    # {runtime, name}: the model this computer uses when a task names none.
    # Set by the user, so a new registration never touches it.
    default_model: Mapped[dict[str, str] | None] = mapped_column(JSONVariant)

    # [{runtime, name, abilities}]: what the user says a model can do, for
    # programs that don't tell. What the program tells always wins.
    model_abilities: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONVariant)

    # normalized from hardware_profile at registration time
    cpu_cores: Mapped[int | None] = mapped_column(Integer)
    ram_gb: Mapped[float | None] = mapped_column(Float)
    gpu_count: Mapped[int | None] = mapped_column(Integer)
    gpu_vram_gb: Mapped[float | None] = mapped_column(Float)  # max VRAM of any single card
    storage_gb: Mapped[float | None] = mapped_column(Float)
    os_name: Mapped[str | None] = mapped_column(String(50))

    agents: Mapped[list["Agent"]] = relationship(back_populates="node")


class Agent(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "agents"

    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id"))
    name: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="registered")
    runtime: Mapped[str | None] = mapped_column(String(50))

    node: Mapped[Node] = relationship(back_populates="agents")
    capabilities: Mapped[list["AgentCapability"]] = relationship(back_populates="agent")


class AgentCapability(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "agent_capabilities"

    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id"))
    capability: Mapped[str] = mapped_column(String(100))
    # "metadata" is reserved on Declarative classes; attribute is `meta`, column stays "metadata"
    meta: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONVariant)

    agent: Mapped[Agent] = relationship(back_populates="capabilities")
