"""What the user wrote while an agent, an answer or a group was still working (ADR-089)."""

import uuid
from typing import Any

from sqlalchemy import Boolean, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONVariant, TimestampMixin, UUIDPkMixin


class WaitingMessage(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "waiting_messages"

    owner_type: Mapped[str] = mapped_column(String(16))
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # the session or the group of bots that it is for
    place_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    text: Mapped[str] = mapped_column(Text())
    # the long pasted texts of it, as in any message (ADR-088)
    attachments: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONVariant)
    # an agent reads it before its next step; else it is sent when the work is done
    steer: Mapped[bool] = mapped_column(Boolean, default=False)
    # it isn't sent by itself: the user pressed Stop, or something went wrong
    held: Mapped[bool] = mapped_column(Boolean, default=False)
    problem: Mapped[str | None] = mapped_column(Text())
