import uuid

from sqlalchemy import Boolean, Float, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPkMixin

# the row key for a system-RAM correction (devices use their probe key)
RAM_OVERRIDE_KEY = "ram"


class NodeHardwareOverride(UUIDPkMixin, TimestampMixin, Base):
    """The owner's correction to what the probes detected on a node (Sprint 17
    Phase B): a device's memory, a device the probes missed, or system RAM.
    Every estimate that uses one labels it "set by you"."""

    __tablename__ = "node_hardware_overrides"
    __table_args__ = (UniqueConstraint("node_id", "device_key"),)

    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), index=True
    )
    device_key: Mapped[str] = mapped_column(String(120))
    memory_gb: Mapped[float | None] = mapped_column(Float)
    added: Mapped[bool] = mapped_column(Boolean, default=False)
    name: Mapped[str | None] = mapped_column(String(200))
    vendor: Mapped[str | None] = mapped_column(String(20))
    backend: Mapped[str | None] = mapped_column(String(10))
    memory_kind: Mapped[str | None] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(String(300))
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
