"""Pictures in a request for a model that may not take them (ADR-080, ADR-090)."""

from app.llm.errors import (
    InvalidRequestError,
    LLMError,
    ModelNotFoundError,
    NodeUnavailableError,
    UnsupportedCapabilityError,
)
from app.llm.types import LLMRequest, Message, Role, TextPart

BLIND_PAGE = (
    "(You didn't get this picture: this model can't see pictures. Use browser_read, and don't "
    "describe what you didn't see.)"
)
BLIND = (
    "(You didn't get this picture: this model can't see pictures. Say so, and don't describe "
    "what you didn't see.)"
)


def refused(exc: LLMError, request: LLMRequest) -> bool:
    """Whether this failure can come from the picture in the request. Each provider says
    it another way, and most only that the request is wrong."""
    if not request.uses_vision():
        return False
    if isinstance(exc, NodeUnavailableError):  # some local programs answer with a 500
        return exc.status in (500, 501)
    return isinstance(exc, UnsupportedCapabilityError | InvalidRequestError | ModelNotFoundError)


def without(messages: list[Message]) -> list[Message]:
    """The same request for a model whose provider refused the picture."""
    return [_told(m) if m.images() else m for m in messages]


def _told(message: Message) -> Message:
    parts = [message.content] if isinstance(message.content, str) else message.content
    blind = BLIND_PAGE if message.role == Role.TOOL else BLIND
    text = "".join(
        p if isinstance(p, str) else p.text if isinstance(p, TextPart) else f"\n{blind}"
        for p in parts
    )
    return message.model_copy(update={"content": text})
