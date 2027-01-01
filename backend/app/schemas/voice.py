"""A talk with the voice assistant (ADR-095)."""

import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.llm.live import VOICES, Line
from app.llm.types import Usage


class TalkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: uuid.UUID
    model: str = Field(min_length=1, max_length=200)
    voice: str = VOICES[0]
    # how the user wants it to speak, in their own words: a dialect, a manner
    manner: str = Field(default="", max_length=600)
    # BCP-47; a model that knows them writes the words down in the right language
    languages: list[str] = Field(default_factory=list, max_length=6)
    asks: Literal["every", "risky", "never"] = "risky"
    node_id: uuid.UUID | None = None
    workspace: str = Field(default="", max_length=1024)
    now: str = Field(default="", max_length=80)  # the user's own clock

    @field_validator("voice")
    @classmethod
    def _known(cls, name: str) -> str:
        if name not in VOICES:
            raise ValueError("Lycosa doesn't know this voice")
        return name

    @field_validator("languages")
    @classmethod
    def _tags(cls, tags: list[str]) -> list[str]:
        if not all(re.fullmatch(r"[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8}){0,2}", t) for t in tags):
            raise ValueError("Give languages as tags such as en-US")
        return tags


class TalkOut(BaseModel):
    talk: str
    session_id: uuid.UUID
    line: Line


class LineIn(TalkIn):
    """The same talk on another line: Google closes one after about ten minutes."""

    handle: str | None = Field(default=None, max_length=4_000)
    plain: bool = False


class CallIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    heard: str = Field(default="", max_length=4_000)


class CallOut(BaseModel):
    answer: dict[str, Any] = Field(default_factory=dict)  # for the model
    picture: dict[str, str] | None = Field(default=None, repr=False)
    app: dict[str, Any] | None = None  # what the app itself has to do


class WordsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    heard: str = Field(default="", max_length=20_000)
    said: str = Field(default="", max_length=20_000)


class EndIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seconds: int = Field(default=0, ge=0, le=86_400)
    why: str | None = Field(default=None, max_length=300)
    usage: Usage = Field(default_factory=Usage)


class ChatOut(BaseModel):
    session_id: uuid.UUID | None
    voices: list[str]
