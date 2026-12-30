"""The pictures that an agent's model sees (ADR-080).

`browser_look` brings a picture of the page back. It is held here, in this process's
memory, and nowhere else: not in the session's state, the timeline, a log or on a disk.
What is kept is a line, "Picture of github.com, 1280 × 720, 03:12".

Only the newest picture goes along with a step (ADR-076: what a model gets again). An
older one, one from before a restart, and every one of a finished turn is its line.
"""

import base64
import binascii
import hashlib
import struct
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.llm.types import ImagePart, Message, Role, TextPart

TOOL = "browser_look"
MAX_KEPT = 32  # agents that wait for their user keep theirs; the oldest goes first
MAX_BYTES = 8 * 1024 * 1024
GONE = "(You don't have this picture any more. browser_look takes a new one.)"
BLIND = (
    "(You didn't get this picture: this model can't see pictures. Use browser_read, and don't "
    "describe what you didn't see.)"
)
FOR_USER = (
    "This model can't see pictures: its provider refused one. The agent goes on with the text "
    "of the page. To let it see, choose a model that takes pictures."
)
_NOT_WHOLE = "The picture didn't arrive whole. Use browser_look again."


@dataclass(frozen=True)
class Look:
    call_id: str
    image: ImagePart = field(repr=False)
    width: int
    height: int
    sha256: str


_newest: dict[uuid.UUID, Look] = {}


def newest(session_id: uuid.UUID) -> Look | None:
    return _newest.get(session_id)


def forget(session_id: uuid.UUID) -> None:
    _newest.pop(session_id, None)


def take(session_id: uuid.UUID, call_id: str, answer: dict[str, Any]) -> dict[str, Any]:
    """The agent's answer without the picture, which is kept for the next step. In its
    place stands the line. A picture that isn't what it says is no picture."""
    given = answer.get("picture")
    rest = {k: v for k, v in answer.items() if k != "picture"}
    if answer.get("status") != "succeeded":
        return rest
    look, line = _checked(call_id, given)
    if look is None:
        return {**rest, "status": "failed", "result": None, "error": _NOT_WHOLE}
    _newest.pop(session_id, None)
    _newest[session_id] = look
    while len(_newest) > MAX_KEPT:
        del _newest[next(iter(_newest))]
    return {**rest, "picture": line}


def _checked(call_id: str, given: Any) -> tuple[Look | None, str]:
    if not isinstance(given, dict):
        return None, ""
    try:
        text, line = str(given["base64"]), str(given["line"])[:200]
        data = base64.b64decode(text, validate=True)
        if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != given["sha256"]:
            return None, ""
        size = struct.unpack(">II", data[16:24]) if data[:4] == b"\x89PNG" else None
        if given["media_type"] != "image/png" or size != (given["width"], given["height"]):
            return None, ""
        image = ImagePart(media_type="image/png", data=text)
    except (KeyError, TypeError, ValueError, binascii.Error, struct.error):
        return None, ""
    return Look(call_id, image, size[0], size[1], given["sha256"]), line


def attach(session_id: uuid.UUID, messages: list[Message], *, blind: bool = False) -> list[Message]:
    """The conversation as this step sends it: the newest picture beside its line, and
    behind every other line that the model doesn't have that picture."""
    look = None if blind else _newest.get(session_id)
    return [_shown(m, look, blind) if _is_look(m) else m for m in messages]


def _is_look(message: Message) -> bool:
    return (
        message.role == Role.TOOL
        and message.name == TOOL
        and message.text().startswith('{"status": "succeeded"')
    )


def _shown(message: Message, look: Look | None, blind: bool) -> Message:
    text = message.text()
    if look is not None and look.call_id == message.tool_call_id:
        return message.model_copy(update={"content": [TextPart(text=text), look.image]})
    return message.model_copy(update={"content": f"{text}\n{BLIND if blind else GONE}"})


def without(messages: list[Message]) -> list[Message]:
    """The same request for a model whose provider refused the picture."""
    return [_told(m) if m.images() else m for m in messages]


def _told(message: Message) -> Message:
    parts = [message.content] if isinstance(message.content, str) else message.content
    text = "".join(
        p if isinstance(p, str) else p.text if isinstance(p, TextPart) else f"\n{BLIND}"
        for p in parts
    )
    return message.model_copy(update={"content": text})
