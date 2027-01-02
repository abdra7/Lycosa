"""The second way to talk (ADR-099): an ear, any model with tools, and a voice, each on its
own. For accounts without a model that hears and speaks itself.

The app listens, and asks here one after the other: what was said (`hear`), what the model
answers or wants to do (`think`), and the sound of its answer (`aloud`), unless the computer
itself reads it. What the model wants to do goes the way of every talk (`voice.act`): here
nothing is run and no yes is judged."""

import base64
import json
import re
import time
import unicodedata
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_runtime import prompt_tools, runtime, voice
from app.agent_runtime.runtime import RuntimeError_
from app.db.base import storable
from app.llm import catalog, gateway, pictures, speech, usage
from app.llm.accounts import Actor, connection_for, require_account
from app.llm.errors import LLMError, UnsupportedCapabilityError
from app.llm.routing import Target
from app.llm.types import ImagePart, LLMRequest, Message, Role, TextPart, ToolCall, Usage
from app.models.agent_session import AgentSession

KEPT = 60  # messages that the model gets again
MAX_STEPS = 30  # answers of tools after the user's last words
NOTE = (
    "Your answers are read aloud by a voice of its own: write plain sentences as one says them, "
    "without Markdown, signs and emojis. What the user says was written down by a program that "
    "can mishear: take the likeliest meaning, and ask when none makes sense."
)
TOO_MANY = "It did many steps without an end, so Lycosa stopped it. Say what it should do next."
NO_TOOLS = "This model can't use tools, and the voice assistant needs them. Choose another one"
_HEAR_WITHIN, _READ_WITHIN = 40.0, 40.0


def begin(
    session: AgentSession,
    *,
    told: str,
    ear: dict[str, str],
    reads: dict[str, str] | None,
    languages: list[str],
    manner: str,
    effort: str | None,
) -> None:
    parts = {
        "told": f"{told}\n{NOTE}",
        "ear": ear,
        "reads": reads,
        "languages": languages,
        "manner": manner,
        "effort": effort,
        "messages": [],
    }
    runtime._set_state(session, parts=parts)


def _of(session: AgentSession) -> dict[str, Any]:
    parts = session.state.get("parts")
    if not parts:
        raise RuntimeError_(409, "This talk has one model for everything")
    return parts


async def _with_sound(
    db: AsyncSession, actor: Actor, chosen: dict[str, str], seconds: float, ask: Any
) -> Any:
    """One request to an ear or a voice, counted like every other one. `ask` gets the
    adapter and the connection, and returns (what it is for, what it used)."""
    account = await require_account(db, actor, uuid.UUID(chosen["account_id"]), "use")
    began, attempts, used, fault = time.monotonic(), 1, None, None
    conn = await connection_for(db, account)
    await db.commit()  # nothing stays open in the database while a provider works
    adapter = catalog.get(account.provider)
    try:
        (out, used), attempts = await gateway.with_retries(
            lambda: ask(adapter, conn), deadline=seconds
        )
        return out
    except LLMError as exc:
        fault, attempts = exc, getattr(exc, "attempts", 1)
        raise
    finally:
        await usage.record(
            db,
            request_id=uuid.uuid4().hex[:16],
            user_id=actor.user_id,
            api_key_id=None,
            account_id=account.id,
            provider=account.provider,
            model=chosen["model"],
            purpose="voice",
            task_id=None,
            workflow_run_id=None,
            status="failed" if fault else "succeeded",
            error_code=fault.code if fault else None,
            attempts=attempts,
            fallback_index=0,
            stream=False,
            latency_ms=int((time.monotonic() - began) * 1000),
            usage=used,
        )
        await db.commit()


async def hear(db: AsyncSession, session: AgentSession, actor: Actor, sound: bytes) -> str:
    """The words of one recording. The sound itself is kept nowhere."""
    parts = _of(session)
    model, languages = parts["ear"]["model"], parts["languages"]
    return await _with_sound(
        db,
        actor,
        parts["ear"],
        _HEAR_WITHIN,
        lambda adapter, conn: adapter.write_down(conn, model, sound, languages),
    )


async def aloud(
    db: AsyncSession, session: AgentSession, actor: Actor, text: str
) -> tuple[bytes, int]:
    parts = _of(session)
    if (chosen := parts["reads"]) is None:
        raise RuntimeError_(409, "This computer itself reads the answers of this talk")

    async def ask(adapter: Any, conn: Any) -> tuple[tuple[bytes, int], Usage]:
        sound = await adapter.read_aloud(
            conn, chosen["model"], chosen["voice"], text, parts["manner"]
        )
        return (sound.data, sound.rate), sound.usage

    return await _with_sound(db, actor, chosen, _READ_WITHIN, ask)


# --- the model ------------------------------------------------------------------------


def _answer(result: dict[str, Any]) -> Message:
    content: Any = json.dumps(result["answer"], ensure_ascii=False)
    if picture := result.get("picture"):
        shown = ImagePart(media_type=picture["media_type"], data=picture["data"])
        content = [TextPart(text=content), shown]
    return Message(role=Role.TOOL, tool_call_id=result["id"], name=result["name"], content=content)


def _unanswered(messages: list[Message]) -> list[Message]:
    """An answer for each call that got none, or no provider takes the conversation."""
    answered = {m.tool_call_id for m in messages if m.role == Role.TOOL}
    return [
        runtime._not_run(call) for m in messages for call in m.tool_calls if call.id not in answered
    ]


def _newest(messages: list[Message]) -> list[Message]:
    """The last part of the talk, from something that the user said on."""
    if len(messages) <= KEPT:
        return messages
    late = messages[-KEPT:]
    first = next((i for i, m in enumerate(late) if m.role == Role.USER), None)
    return late[first:] if first is not None else messages


def _kept(message: Message) -> dict[str, Any]:
    """A picture goes to the model once, with the step that it belongs to."""
    if message.images():
        message = message.model_copy(update={"content": message.text()})
    return storable(message.model_dump(mode="json"))


async def think(
    db: AsyncSession,
    session: AgentSession,
    actor: Actor,
    *,
    heard: str = "",
    note: str = "",
    results: list[dict[str, Any]] | None = None,
) -> tuple[str, list[ToolCall]]:
    """(what it says, what it wants to do)."""
    parts = _of(session)
    messages = [Message.model_validate(m) for m in parts["messages"]]
    open_calls = {m.tool_call_id for m in _unanswered(messages)}
    messages += [_answer(r) for r in results or [] if r["id"] in open_calls]
    if said := heard or note:
        messages += [*_unanswered(messages), Message(role=Role.USER, content=said)]
    messages = _newest(messages)
    # also when the model fails now: it must not do again what was done
    await _keep(db, session, messages)
    last = max((i for i, m in enumerate(messages) if m.role == Role.USER), default=0)
    if sum(m.role == Role.TOOL for m in messages[last:]) > MAX_STEPS:
        return TOO_MANY, []
    tools, _ = await voice.tools_of(db, session)
    specs = voice.specs(tools)
    request = LLMRequest(
        model=session.model,
        system=parts["told"],
        messages=messages,
        tools=specs,
        reasoning_effort=parts["effort"],
    )
    response = await _asked(db, session, actor, request)
    by_name = {s.name: s for s in specs}
    content, calls = response.content or "", list(response.tool_calls)
    if not calls and (written := prompt_tools.spoken_call(content, by_name)) is not None:
        content, calls = "", [written]
    calls = [
        call.model_copy(update={"arguments": prompt_tools.fit(call.arguments, spec.parameters)})
        if (spec := by_name.get(call.name)) is not None
        else call
        for call in calls
    ]
    # some servers call every step's first call the same
    calls = [c.model_copy(update={"id": f"call_{uuid.uuid4().hex[:12]}"}) for c in calls]
    messages.append(Message(role=Role.ASSISTANT, content=content, tool_calls=calls))
    await _keep(db, session, messages)
    return content.strip(), calls


async def _asked(db: AsyncSession, session: AgentSession, actor: Actor, request: LLMRequest) -> Any:
    assert session.account_id is not None
    # the user read what this account's provider gets before the talk began
    account = await require_account(db, actor, session.account_id, "use")
    target = Target(account, session.model)
    ctx = gateway.CallContext(actor=actor, purpose="voice")
    if session.state["parts"].get("blind"):
        request = request.model_copy(update={"messages": pictures.without(request.messages)})
    await db.commit()
    try:
        try:
            return (await gateway.generate(db, ctx, request, [target])).response
        except LLMError as exc:
            if not pictures.refused(exc, request):
                raise
        await db.refresh(session)
        runtime._set_state(session, parts={**_of(session), "blind": True})
        told = request.model_copy(update={"messages": pictures.without(request.messages)})
        return (await gateway.generate(db, ctx, told, [target])).response
    except UnsupportedCapabilityError as exc:
        raise RuntimeError_(409, NO_TOOLS) from exc
    finally:
        await db.commit()  # what it used is counted, also when it failed


async def _keep(db: AsyncSession, session: AgentSession, messages: list[Message]) -> None:
    await db.refresh(session)  # the words of the talk are written down beside this
    if (parts := session.state.get("parts")) is not None:  # None: it ended meanwhile
        runtime._set_state(session, parts={**parts, "messages": [_kept(m) for m in messages]})
    await db.commit()


# --- what is read aloud ---------------------------------------------------------------

_MARKS = re.compile(r"```.*?```|[*_`#>|]+|\[([^\]]*)\]\([^)]*\)", re.S)
_ENDS = re.compile(r"(?<=[.!?؟…。])\s+|\n+")


def sentences(text: str) -> list[str]:
    """What is said, in pieces that every voice takes, without the signs of Markdown."""
    plain = _MARKS.sub(lambda m: m.group(1) or " ", text)
    plain = "".join(c for c in plain if c == "°" or unicodedata.category(c) != "So")  # emojis
    out: list[str] = []
    for whole in _ENDS.split(plain):
        rest = " ".join(whole.split())
        while len(rest) > speech.SENTENCE:
            at = max(rest.rfind(sign, 0, speech.SENTENCE) for sign in ("، ", ", ", "; ", " "))
            at = at if at > 0 else speech.SENTENCE - 1
            out.append(rest[: at + 1].strip())
            rest = rest[at + 1 :].strip()
        if any(c.isalnum() for c in rest):
            out.append(rest)
    return out


def sound_of(given: str) -> bytes:
    """What the app sent, as the sound that it is."""
    try:
        return base64.b64decode(given, validate=True)
    except ValueError:
        raise RuntimeError_(422, "This is no sound") from None
