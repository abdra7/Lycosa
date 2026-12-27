"""What of a conversation an agent's model gets again (ADR-076).

A model remembers nothing: every step sends the whole conversation again. Three
pages read in the morning went along with every step of the day (F-40). Here the
long results from before go short, with their beginning, their end and a number;
`earlier_result` gives one of them back. The idea is ObservationPack of NVIDIA's
SoL-Pi (arXiv 2609.20519), with other limits.

What is kept stays whole, so the timeline, Undo and a second look lose nothing.
A result that went short stays short, and they go in batches: a provider's cache
finds only what is the same as before, up to the first change.
"""

from typing import Any

from app.llm.types import Message, Role, ToolSpec

EARLIER = "earlier_result"
LONG = 2_000  # characters; a shorter result stays
HEAD, TAIL = 700, 300
FULL_AFTER = 16_000  # what of the long results stays whole after shortening
FULL_IN_TURN = 60_000  # in the middle of a turn, only above this
NEWEST = 2  # of a turn at work, these always stay whole

SPEC = ToolSpec(
    name=EARLIER,
    description="All of an earlier tool result that you were sent only the beginning and "
    "the end of. Use it only when you need the part between.",
    parameters={
        "type": "object",
        "properties": {"number": {"type": "integer", "minimum": 1}},
        "required": ["number"],
        "additionalProperties": False,
    },
)
TOOL: dict[str, Any] = {
    "id": EARLIER,
    "description": SPEC.description,
    "parameters": SPEC.parameters,
    "risk": "read",
}


def shorten(messages: list[Message], short: list[str]) -> tuple[list[Message], list[str]]:
    """(what the model gets, the calls whose results are short from now on).
    `short` are those of the step before; a result's number is its place there."""
    long = [m for m in messages if m.role == Role.TOOL and len(m.text()) > LONG and m.tool_call_id]
    whole = [m for m in long if m.tool_call_id not in short]
    begins = bool(messages) and messages[-1].role == Role.USER
    keep, limit = (1, FULL_AFTER) if begins else (NEWEST, FULL_IN_TURN)
    size = sum(len(m.text()) for m in whole)
    now = list(short)
    if size > limit:
        for message in whole[:-keep]:
            if size <= FULL_AFTER:
                break
            now.append(str(message.tool_call_id))
            size -= len(message.text())
    if not now:
        return messages, now
    number = {call: i for i, call in enumerate(now, 1)}
    return [
        _short(m, number[m.tool_call_id]) if m.role == Role.TOOL and m.tool_call_id in number else m
        for m in messages
    ], now


def _short(message: Message, number: int) -> Message:
    text = message.text()
    note = (
        f"[Lycosa sends only the beginning and the end of this earlier result, of {len(text):,} "
        f"characters. All of it: {EARLIER} with number {number}.]"
    )
    return message.model_copy(update={"content": f"{note}\n{text[:HEAD]}\n[…]\n{text[-TAIL:]}"})


def earlier(
    messages: list[Message], short: list[str], number: Any
) -> tuple[str | None, str | None]:
    """(the whole result, why there is none)."""
    if isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= len(short):
        for message in messages:
            if message.role == Role.TOOL and message.tool_call_id == short[number - 1]:
                return message.text(), None
        return None, "This result is no longer kept: run the tool again"
    return None, f"There is no earlier result with number {number}"
