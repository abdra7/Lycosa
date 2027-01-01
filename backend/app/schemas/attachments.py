"""What a message may have beside its text (ADR-088, ADR-090)."""

import base64
import binascii
import uuid
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# one message, its text and all its attachments together
MAX_MESSAGE_CHARS = 200_000
MAX_ATTACHMENTS = 20
# pictures: a provider takes eight in a request, and the way to a computer's own model 32 MB
MAX_PICTURES = 8
MAX_PICTURE_BYTES = 4 * 1024 * 1024
MAX_PICTURES_BYTES = 20 * 1024 * 1024

FileName = Annotated[str, StringConstraints(pattern=r"^[^\[\]\x00-\x1f\x7f]{1,120}$")]


class PastedText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: FileName
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


_BEGINNINGS = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def kind_of(picture: bytes) -> str | None:
    """What it really is, by its first bytes: a name or a sender can say anything."""
    if picture[:4] == b"RIFF" and picture[8:12] == b"WEBP":
        return "image/webp"
    return next((kind for begin, kind in _BEGINNINGS if picture.startswith(begin)), None)


class Picture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: FileName
    data: str = Field(min_length=1, repr=False)  # base64

    @field_validator("data")
    @classmethod
    def a_picture(cls, data: str) -> str:
        if len(data) > MAX_PICTURE_BYTES * 4 // 3 + 4:
            raise ValueError(f"A picture can have {MAX_PICTURE_BYTES // 1024 // 1024} MB")
        try:
            kind = kind_of(base64.b64decode(data, validate=True))
        except binascii.Error:
            kind = None
        if kind is None:
            raise ValueError("This file isn't a PNG, JPEG, GIF or WebP picture")
        return data


Given = PastedText | Picture


class AttachmentInfo(BaseModel):
    """All that a list needs: a page asks for it every two seconds."""

    id: uuid.UUID
    name: str
    chars: int
    lines: int
    # of a picture
    media_type: str | None = None
    size: int | None = None


# the row of a message without one has NULL; the page always gets a list
AttachmentInfos = Annotated[list[AttachmentInfo], BeforeValidator(lambda kept: kept or [])]


class PictureReader(BaseModel):
    """One model that a picture of a message would go to."""

    model_config = ConfigDict(from_attributes=True)
    name: str  # of the chat, the agent or the bot
    sees: bool | None
    goes_to: str | None


class AttachmentOut(AttachmentInfo):
    model_config = ConfigDict(from_attributes=True)
    text: str
    data: str | None = None  # of a picture, base64


class WithAttachments(BaseModel):
    """A message with a text, in a field of its own name, and its attachments."""

    attachments: list[Given] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)

    def written(self) -> str:
        raise NotImplementedError

    @model_validator(mode="after")
    def in_one_message(self) -> "WithAttachments":
        names = [a.name for a in self.attachments]
        if len(names) != len(set(names)):
            raise ValueError("Two attachments have the same name")
        pictures = [a for a in self.attachments if isinstance(a, Picture)]
        if len(pictures) > MAX_PICTURES:
            raise ValueError(f"A message can have {MAX_PICTURES} pictures")
        if sum(len(p.data) for p in pictures) > MAX_PICTURES_BYTES * 4 // 3:
            together = MAX_PICTURES_BYTES // 1024 // 1024
            raise ValueError(f"The pictures of a message can have {together} MB together")
        texts = [a for a in self.attachments if isinstance(a, PastedText)]
        size = len(self.written()) + sum(len(a.text) for a in texts)
        if size > MAX_MESSAGE_CHARS:
            raise ValueError(
                f"This message has {size:,} characters with its attachments. "
                f"It can have {MAX_MESSAGE_CHARS:,}"
            )
        return self
