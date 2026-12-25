"""What only a bot has (ADR-070). The bot itself is a workspace of the kind
"bot", which holds its name and owner, and each chat with it is a CLI session."""

import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONVariant, TimestampMixin


class Bot(TimestampMixin, Base):
    __tablename__ = "bots"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cli_workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    description: Mapped[str] = mapped_column(String(300), default="")
    icon: Mapped[str | None] = mapped_column(String(40))  # a name in the app's icon set
    color: Mapped[str | None] = mapped_column(String(7))  # "#rrggbb"; NULL is the app's own
    instructions: Mapped[str] = mapped_column(Text(), default="")
    # CliSettings and the computer that runs the model: every chat takes both from
    # here with each message, so a change reaches the open ones
    settings: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict)
    node_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    stopped: Mapped[bool] = mapped_column(Boolean, default=False)  # takes no messages
