"""Bots (ADR-070)."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.schemas.cli import CliSettings, Color, Name, SessionOut

Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Instructions = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
IconName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9-]{0,39}$")]


def _no_copy(settings: CliSettings) -> CliSettings:
    if settings.agent.worktree:  # ADR-061
        raise ValueError("Only an agent of a workflow can work in its own copy of a project")
    return settings


BotSettings = Annotated[CliSettings, AfterValidator(_no_copy)]


class BotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    description: Description = ""
    icon: IconName | None = None
    color: Color | None = None
    instructions: Instructions = ""
    settings: BotSettings = Field(default_factory=CliSettings)
    node_id: uuid.UUID | None = None


class BotPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    description: Description | None = None
    icon: IconName | None = None
    color: Color | None = None
    instructions: Instructions | None = None
    settings: BotSettings | None = None
    node_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def non_null_fields(self) -> "BotPatch":
        for field in ("name", "description", "instructions", "settings"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class BotOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    icon: str | None
    color: str | None
    instructions: str
    settings: CliSettings
    node_id: uuid.UUID | None
    stopped: bool
    created_at: datetime
    chat_count: int = 0
    # the chat that was used last, with only its last question: what the bot is doing
    last_chat: SessionOut | None = None


class BotChat(BaseModel):
    """One line in the list of a bot's chats."""

    id: uuid.UUID
    name: str
    used_at: datetime
    working: bool
    waiting: bool  # for the user's approval


class BotPage(BaseModel):
    """All that a bot's own page shows, in one request: it asks every two
    seconds, and a client has 120 requests a minute (ADR-008)."""

    bot: BotOut
    chats: list[BotChat]  # the one that was used last comes first
    chat: SessionOut | None  # the open one, with everything that was said
