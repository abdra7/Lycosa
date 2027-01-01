"""Messages that wait while something works (ADR-089)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.attachments import (
    MAX_MESSAGE_CHARS,
    AttachmentInfos,
    PastedText,
    WithAttachments,
)
from app.schemas.task import NonBlankText

MAX_WAITING = 20


class WaitingIn(WithAttachments):
    model_config = ConfigDict(extra="forbid")
    session_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    text: NonBlankText = Field(max_length=MAX_MESSAGE_CHARS)
    steer: bool = False

    def written(self) -> str:
        return self.text

    @model_validator(mode="after")
    def for_one_place(self) -> "WaitingIn":
        if (self.session_id is None) == (self.group_id is None):
            raise ValueError("Give a session or a group")
        return self


class WaitingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    text: str
    attachments: AttachmentInfos = Field(default_factory=list)
    steer: bool
    held: bool
    problem: str | None
    created_at: datetime


class WaitingTaken(BaseModel):
    """Taken out again, whole, so that the user can change it."""

    text: str
    attachments: list[PastedText]
