"""What belongs to a message but stands beside its text: a long pasted text (ADR-088), or a
picture (ADR-090)."""

import uuid

from sqlalchemy import Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPkMixin


class Attachment(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "attachments"

    owner_type: Mapped[str] = mapped_column(String(16))
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # the session, the workflow (for the text of a run) or the group of bots that the
    # message was written in. It is deleted with it
    place_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    # the message has it in brackets, where the user put it: [pasted-text-1.txt]
    name: Mapped[str] = mapped_column(String(120))
    chars: Mapped[int] = mapped_column(Integer)
    lines: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text())
    # only of a picture, which is a file: services/message_pictures.py
    media_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
