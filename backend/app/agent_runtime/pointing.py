"""A click at a place of the picture (ADR-082): how the model says a place, and which
picture it means.

Models count in two ways. Some name the pixel of the picture they got, others a number from
0 to 999 across it, whatever its size. The same place is then another number, and a wrong
guess clicks somewhere else. So only a model whose maker documents its way gets the pointer
(Vision_Providers.md); every other one still sees the page and uses names and references.
"""

import re
from typing import Any

from app.agent_runtime import looks

TOOL = "browser_point"
PIXELS, THOUSAND = "pixels", "thousand"
# No provider changes a picture of 1280 × 720 before its model gets it (ADR-080)
_WAYS = (
    # platform.claude.com/docs/build-with-claude/vision-coordinates
    (re.compile(r"claude-[a-z]"), PIXELS),
    # developers.openai.com/api/docs/guides/tools-computer-use: from GPT-5.4 on
    (re.compile(r"gpt-(5\.([4-9]|\d\d)|[6-9]|\d\d)(?!\d)"), PIXELS),
    # ai.google.dev/gemini-api/docs/computer-use: from Gemini 3 on
    (re.compile(r"gemini-([3-9]|\d\d|[a-z-]+-latest)"), THOUSAND),
)
NOT_SEEN = (
    "you have no picture of the page as it is now. Look with browser_look first, and point at "
    "a place in what you get then"
)
GONE = (
    "The picture of this place is gone, so nobody can see what the click would hit. Answer No: "
    "the agent can look again"
)


def way_of(provider: str, model: str) -> str | None:
    """How this model says a place, or None when its maker doesn't tell."""
    if provider == "claude_subscription":
        return PIXELS  # its models are Claude, also as "opus"
    name = model.lower().rsplit("/", 1)[-1]
    return next((way for names, way in _WAYS if names.match(name)), None)


def as_told(tool: dict[str, Any], way: str) -> dict[str, Any]:
    """The tool with the numbers that this model uses."""
    schema = tool.get("parameters") or {}
    props = dict(schema.get("properties") or {})
    for name, side in (("x", "left"), ("y", "top")):
        number = dict(props.get(name) or {"type": "integer", "minimum": 0})
        if way == THOUSAND:
            number["maximum"] = 999
            number["description"] = f"0 to 999 across the picture, from its {side} edge"
        else:
            number["description"] = f"Pixels of the picture from its {side} edge"
        props[name] = number
    return {**tool, "parameters": {**schema, "properties": props}}


def place(session_id: Any, arguments: dict[str, Any], way: str) -> dict[str, Any] | str:
    """The same place in pixels of the newest picture, with its checksum; or why not."""
    look = looks.to_point_at(session_id)
    if look is None:
        return NOT_SEEN
    x, y = arguments["x"], arguments["y"]
    if way == THOUSAND:  # the middle of what this number covers
        x, y = (2 * x + 1) * look.width // 2000, (2 * y + 1) * look.height // 2000
    if not (0 <= x < look.width and 0 <= y < look.height):
        return f"this place is outside the picture, which is {look.width} × {look.height}"
    return {**arguments, "x": x, "y": y, "picture": look.sha256}


def place_shown(given: Any) -> tuple[looks.Look, dict[str, int]] | None:
    """The part of the page around a place without a name, and where in it the click goes;
    None when it isn't whole. The user says yes to this picture, so nothing is guessed."""
    cut, _ = looks.checked("", given)
    if cut is None:
        return None
    x, y = given.get("x"), given.get("y")
    if type(x) is not int or type(y) is not int:
        return None
    if not (0 <= x < cut.width and 0 <= y < cut.height):
        return None
    return cut, {"x": x, "y": y, "width": cut.width, "height": cut.height}
