"""One open line to a model that hears and speaks itself (ADR-095): Google's Live API
(https://ai.google.dev/api/live, checked 2027-01-01).

The account's key never leaves the controller. It makes a token that opens one line within a
minute and is good for half an hour; the app gets that and nothing else. A line lasts about
ten minutes at Google: the app asks for another one and goes on with the talk by its handle.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from app.llm.accounts import connection_for
from app.llm.errors import UnsupportedCapabilityError
from app.llm.http import request_json
from app.llm.types import ToolSpec

_SERVICE = "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained"
OPENS_WITHIN, GOOD_FOR = timedelta(minutes=1), timedelta(minutes=30)
# the voices that Google's guide to the Live API names
VOICES = (
    "Kore Achernar Achird Algenib Algieba Alnilam Aoede Autonoe Callirrhoe Charon Despina "
    "Enceladus Erinome Fenrir Gacrux Iapetus Laomedeia Leda Orus Puck Pulcherrima Rasalgethi "
    "Sadachbia Sadaltager Schedar Sulafat Umbriel Vindemiatrix Zephyr Zubenelgenubi"
).split()
# of a tool's schema the live line takes these; Lycosa checks a call by the whole schema
_KEPT = ("type", "description", "enum", "minimum", "maximum")


class Line(BaseModel):
    url: str
    token: str = Field(repr=False)  # a secret: it never stands in a log
    setup: dict[str, Any]


def _schema(given: dict[str, Any], plain: bool = False) -> dict[str, Any]:
    kind = given.get("type")
    if not isinstance(kind, str):  # "anyOf" and lists of types: the first that says one
        choices = [*given.get("anyOf", []), *given.get("oneOf", [])]
        known = next((c for c in choices if isinstance(c.get("type"), str)), None)
        return _schema({**known, "description": given.get("description")} if known else _ANY, plain)
    kept = _KEPT[:3] if plain else _KEPT
    out = {k: given[k] for k in kept if given.get(k) is not None}
    if kind == "array":
        out["items"] = _schema(given.get("items") or _ANY, plain)
    if kind == "object":
        props = given.get("properties") or {}
        if not props:  # an object without names is refused
            return {**_ANY, "description": given.get("description") or "As JSON"}
        out["properties"] = {name: _schema(p, plain) for name, p in props.items()}
        out["required"] = [n for n in given.get("required", []) if n in props]
    return out


_ANY = {"type": "string"}


def _declared(tool: ToolSpec, plain: bool) -> dict[str, Any]:
    said: dict[str, Any] = {"name": tool.name, "description": tool.description}
    if (tool.parameters or {}).get("properties"):
        said["parameters"] = _schema(tool.parameters, plain)
    return said


def setup_of(
    model: str,
    *,
    system: str,
    tools: list[ToolSpec],
    voice: str,
    languages: list[str],
    handle: str | None = None,
    plain: bool = False,
) -> dict[str, Any]:
    """The first message of a line. `plain` leaves out what an older model may not know: the
    app asks for it when a line was closed before it began."""
    heard: dict[str, Any] = {} if plain or not languages else {"languageCodes": languages}
    setup: dict[str, Any] = {
        "model": f"models/{model.removeprefix('models/')}",
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
        "systemInstruction": {"parts": [{"text": system}]},
        "inputAudioTranscription": heard,
        "outputAudioTranscription": {},
    }
    if tools:
        setup["tools"] = [{"functionDeclarations": [_declared(t, plain) for t in tools]}]
    if not plain:
        setup["sessionResumption"] = {"handle": handle} if handle else {}
        setup["contextWindowCompression"] = {"slidingWindow": {}}
    return {"setup": setup}


async def open_line(db: Any, account: Any, setup: dict[str, Any]) -> Line:
    if account.provider != "gemini":
        raise UnsupportedCapabilityError(
            "This provider has no model that hears and speaks itself", provider=account.provider
        )
    conn = await connection_for(db, account)
    now = datetime.now(UTC)

    def at(after: timedelta) -> str:
        return (now + after).strftime("%Y-%m-%dT%H:%M:%SZ")

    made = await request_json(
        conn,
        "POST",
        "/auth_tokens",
        headers={"x-goog-api-key": conn.credential or "", "Content-Type": "application/json"},
        json_body={"uses": 1, "expireTime": at(GOOD_FOR), "newSessionExpireTime": at(OPENS_WITHIN)},
    )
    host = urlsplit(conn.base_url).netloc
    return Line(url=f"wss://{host}/ws/{_SERVICE}", token=str(made["name"]), setup=setup)
