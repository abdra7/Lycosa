"""What a message may have beside its text (ADR-088)."""

import uuid
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

# one message, its text and all its attachments together
MAX_MESSAGE_CHARS = 200_000
MAX_ATTACHMENTS = 20

FileName = Annotated[str, StringConstraints(pattern=r"^[^\[\]\x00-\x1f\x7f]{1,120}$")]


class PastedText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: FileName
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class AttachmentInfo(BaseModel):
    """All that a list needs: a page asks for it every two seconds."""

    id: uuid.UUID
    name: str
    chars: int
    lines: int


# the row of a message without one has NULL; the page always gets a list
AttachmentInfos = Annotated[list[AttachmentInfo], BeforeValidator(lambda kept: kept or [])]


class AttachmentOut(AttachmentInfo):
    model_config = ConfigDict(from_attributes=True)
    text: str


class WithAttachments(BaseModel):
    """A message with a text, in a field of its own name, and its attachments."""

    attachments: list[PastedText] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)

    def written(self) -> str:
        raise NotImplementedError

    @model_validator(mode="after")
    def in_one_message(self) -> "WithAttachments":
        names = [a.name for a in self.attachments]
        if len(names) != len(set(names)):
            raise ValueError("Two attachments have the same name")
        size = len(self.written()) + sum(len(a.text) for a in self.attachments)
        if size > MAX_MESSAGE_CHARS:
            raise ValueError(
                f"This message has {size:,} characters with its attachments. "
                f"It can have {MAX_MESSAGE_CHARS:,}"
            )
        return self
