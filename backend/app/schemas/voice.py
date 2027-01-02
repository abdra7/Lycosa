"""A talk with the voice assistant (ADR-095)."""

import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.llm.live import VOICES, Line
from app.llm.types import Effort, Usage


class Part(BaseModel):
    """An ear or a voice on its own (ADR-099)."""

    model_config = ConfigDict(extra="forbid")
    account_id: uuid.UUID
    model: str = Field(min_length=1, max_length=200)


class Reader(Part):
    voice: str = Field(min_length=1, max_length=100)


class Parts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ear: Part
    reads: Reader | None = None  # None: the user's own computer reads the answers
    effort: Effort | None = None  # how much the model thinks before it answers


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
    # None: the model hears and speaks itself
    parts: Parts | None = None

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


class PartsLine(BaseModel):
    """No line: the app asks for each part of an exchange."""

    parts: Literal[True] = True
    here: bool  # the computer itself reads the answers


class TalkOut(BaseModel):
    talk: str
    session_id: uuid.UUID
    line: Line | PartsLine


class LineIn(TalkIn):
    """The same talk on another line: Google closes one after about ten minutes."""

    handle: str | None = Field(default=None, max_length=4_000)
    plain: bool = False


class Picture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media_type: Literal["image/jpeg", "image/png"]
    data: str = Field(min_length=4, max_length=12_000_000, repr=False)


class CallIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    heard: str = Field(default="", max_length=4_000)  # since a question was asked aloud
    lately: str = Field(default="", max_length=4_000)  # the user's last words, with no question


class CallOut(BaseModel):
    answer: dict[str, Any] = Field(default_factory=dict)  # for the model
    picture: dict[str, str] | None = Field(default=None, repr=False)
    app: dict[str, Any] | None = None  # what the app itself has to do


class HearIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # base64, 16 bit, 16 kHz, one channel: a minute and a bit at most
    sound: str = Field(min_length=4, max_length=3_000_000, repr=False)


class HeardOut(BaseModel):
    text: str  # empty: nobody spoke


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    answer: dict[str, Any] = Field(default_factory=dict)
    picture: Picture | None = None


class ThinkIn(BaseModel):
    """What the model didn't know yet: the user's words, what came of its calls, or a note of
    the app."""

    model_config = ConfigDict(extra="forbid")
    heard: str = Field(default="", max_length=20_000)
    note: str = Field(default="", max_length=40_000)
    results: list[Result] = Field(default_factory=list, max_length=32)


class Wish(BaseModel):
    id: str
    name: str
    args: dict[str, Any]


class ThoughtOut(BaseModel):
    said: str
    aloud: list[str]  # the same in pieces that a voice reads
    calls: list[Wish]


class ReadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=400)


class SoundOut(BaseModel):
    sound: str = Field(repr=False)  # base64, 16 bit, one channel
    rate: int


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
    readers: dict[str, list[str]]  # a model that only reads aloud, and its voices
