"""Provider-neutral, bounded chat execution contract for Sprint 12."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

# as the controller's own (app/llm/types.py): a message can have 200,000 characters of
# the user, and what Lycosa says about them
MAX_TEXT_CHARS = 400_000


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=MAX_TEXT_CHARS)


class TextPart(BaseModel):
    type: Literal["text"]
    text: str = Field(max_length=MAX_TEXT_CHARS)


class ImagePart(BaseModel):
    type: Literal["image"]
    media_type: Literal["image/png", "image/jpeg", "image/gif", "image/webp"]
    # base64, as the controller's own limit (about 8 MB)
    data: str = Field(min_length=1, max_length=11_200_000, pattern=r"^[A-Za-z0-9+/]+={0,2}$")


Part = Annotated[TextPart | ImagePart, Field(discriminator="type")]


class SeeingMessage(ChatMessage):
    """A message that can hold pictures between its text, for Claude Code (ADR-080)."""

    content: (
        Annotated[str, Field(max_length=MAX_TEXT_CHARS)]
        | Annotated[list[Part], Field(max_length=64)]
    )


class RuntimeRequest(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    temperature: float = Field(default=0.2, ge=0, le=1)
    max_tokens: int = Field(default=4096, ge=1, le=16384)
    stream: Literal[False] = False
    tools: list = Field(default_factory=list, max_length=0)
    agent_loop: Literal[False] = False


class RuntimeResponse(BaseModel):
    output: str
    provider: str
    model: str
    usage: dict[str, int] = Field(default_factory=dict)


class ProviderError(Exception):
    """Only fixed, public messages: no headers, requests, or response bodies."""
