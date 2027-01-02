"""The voice assistant (ADR-095). The app holds the line to the model; here it gets a token for
it, and here every action is decided and run."""

import base64
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_runtime import gallery, parts, runtime, screen, voice
from app.api.deps import DbDep, Principal, require_roles
from app.llm import live, speech, usage
from app.llm.accounts import AccountError, Actor, require_account
from app.llm.errors import LLMError
from app.llm.types import ToolCall
from app.models.agent_session import AgentSession
from app.models.user import ROLE_ADMIN, ROLE_OPERATOR
from app.schemas.voice import (
    CallIn,
    CallOut,
    ChatOut,
    EndIn,
    HeardOut,
    HearIn,
    LineIn,
    Parts,
    PartsLine,
    ReadIn,
    SoundOut,
    TalkIn,
    TalkOut,
    ThinkIn,
    ThoughtOut,
    Wish,
    WordsIn,
)

router = APIRouter(prefix="/voice", tags=["voice"])
OperatorDep = Annotated[Principal, Depends(require_roles(ROLE_ADMIN, ROLE_OPERATOR))]


def _actor(principal: Principal) -> Actor:
    if principal.type != "user":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The voice assistant needs a user session")
    return Actor.from_principal(principal)


async def _talk(db: AsyncSession, actor: Actor, talk: str) -> AgentSession:
    session = await voice.chat_of(db, actor.user_id) if actor.user_id else None
    if session is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This talk is over")
    try:
        voice.running(session, talk)
    except runtime.RuntimeError_ as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return session


@asynccontextmanager
async def _in_words() -> AsyncIterator[None]:
    """What goes wrong at a provider, as the user reads it."""
    try:
        yield
    except (AccountError, runtime.RuntimeError_) as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except LLMError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, exc.public_message) from None


async def _line(
    db: AsyncSession, actor: Actor, session: AgentSession, body: TalkIn, **more: object
) -> live.Line | PartsLine:
    async with _in_words():
        account = await require_account(db, actor, body.account_id, "use")
        tools, why = await voice.tools_of(db, session)
        told = voice.system(
            session, tools, why, manner=body.manner, languages=body.languages, now=body.now
        )
        if body.parts is not None:
            return await _parts(db, actor, session, body, body.parts, told)
        setup = live.setup_of(
            body.model,
            system=told,
            tools=voice.specs(tools),
            voice=body.voice,
            languages=body.languages,
            **more,  # type: ignore[arg-type]
        )
        return await live.open_line(db, account, setup)


async def _parts(
    db: AsyncSession, actor: Actor, session: AgentSession, body: TalkIn, chosen: Parts, told: str
) -> PartsLine:
    for part in (chosen.ear, chosen.reads):
        if part is not None:
            await require_account(db, actor, part.account_id, "use")
    parts.begin(
        session,
        told=told,
        ear=chosen.ear.model_dump(mode="json"),
        reads=chosen.reads.model_dump(mode="json") if chosen.reads else None,
        languages=body.languages,
        manner=body.manner,
        effort=chosen.effort,
    )
    return PartsLine(here=chosen.reads is None)


@router.get("", response_model=ChatOut)
async def chat(principal: OperatorDep, db: DbDep) -> ChatOut:
    actor = _actor(principal)
    session = await voice.chat_of(db, actor.user_id) if actor.user_id else None
    return ChatOut(
        session_id=session.id if session else None,
        voices=speech.GOOGLE_VOICES,
        readers=speech.READERS,
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def forget(principal: OperatorDep, db: DbDep) -> None:
    """Delete what was said. What the talks used stays counted."""
    actor = _actor(principal)
    session = await voice.chat_of(db, actor.user_id) if actor.user_id else None
    if session is None:
        return
    if session.state.get("talk"):
        raise HTTPException(status.HTTP_409_CONFLICT, "End the talk first")
    gallery.forget(session.id)
    await db.delete(session)
    await db.commit()


@router.post("/talks", response_model=TalkOut)
async def begin(body: TalkIn, principal: OperatorDep, db: DbDep) -> TalkOut:
    actor = _actor(principal)
    session = await voice.begin(
        db,
        actor,
        account_id=body.account_id,
        model=body.model,
        node_id=body.node_id,
        folder=body.workspace,
        asks_when=body.asks,
    )
    talk = str(session.state["talk"])
    try:
        line = await _line(db, actor, session, body)
    except HTTPException as exc:
        await voice.end(db, session, actor, seconds=0, why=str(exc.detail))
        raise
    await db.commit()
    return TalkOut(talk=talk, session_id=session.id, line=line)


@router.post("/talks/{talk}/line", response_model=live.Line | PartsLine)
async def another_line(
    talk: str, body: LineIn, principal: OperatorDep, db: DbDep
) -> live.Line | PartsLine:
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    line = await _line(db, actor, session, body, handle=body.handle, plain=body.plain)
    await db.commit()
    return line


@router.post("/talks/{talk}/hear", response_model=HeardOut)
async def hear(talk: str, body: HearIn, principal: OperatorDep, db: DbDep) -> HeardOut:
    """What was said in a recording, in a talk without a live model (ADR-099)."""
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    async with _in_words():
        return HeardOut(text=await parts.hear(db, session, actor, parts.sound_of(body.sound)))


@router.post("/talks/{talk}/think", response_model=ThoughtOut)
async def think(talk: str, body: ThinkIn, principal: OperatorDep, db: DbDep) -> ThoughtOut:
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    results = [r.model_dump(exclude_none=True) for r in body.results]
    async with _in_words():
        said, calls = await parts.think(
            db, session, actor, heard=body.heard, note=body.note, results=results
        )
    wishes = [Wish(id=c.id, name=c.name, args=c.arguments) for c in calls]
    return ThoughtOut(said=said, aloud=parts.sentences(said), calls=wishes)


@router.post("/talks/{talk}/aloud", response_model=SoundOut)
async def aloud(talk: str, body: ReadIn, principal: OperatorDep, db: DbDep) -> SoundOut:
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    async with _in_words():
        data, rate = await parts.aloud(db, session, actor, body.text)
    return SoundOut(sound=base64.b64encode(data).decode(), rate=rate)


@router.post("/talks/{talk}/calls", response_model=CallOut)
async def call(talk: str, body: CallIn, principal: OperatorDep, db: DbDep) -> CallOut:
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    wanted = ToolCall(id=f"talk-{uuid.uuid4().hex[:12]}", name=body.name, arguments=body.arguments)
    try:
        answer = await voice.act(db, session, actor, wanted, body.heard, body.lately)
    except runtime.RuntimeError_ as exc:
        raise HTTPException(exc.status, str(exc)) from None
    if (app := answer.get("app")) is not None:
        return CallOut(app=app)
    return CallOut(answer=answer, picture=screen.picture_of(session.id, wanted.id))


@router.post("/talks/{talk}/words", status_code=status.HTTP_204_NO_CONTENT)
async def words(talk: str, body: WordsIn, principal: OperatorDep, db: DbDep) -> None:
    session = await _talk(db, _actor(principal), talk)
    await voice.said(db, session, body.heard, body.said)


@router.post("/talks/{talk}/end", status_code=status.HTTP_204_NO_CONTENT)
async def end(talk: str, body: EndIn, principal: OperatorDep, db: DbDep) -> None:
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    account_id, model = session.account_id, session.model
    await voice.end(db, session, actor, seconds=body.seconds, why=body.why)
    if body.usage.total_tokens:
        await usage.record(
            db,
            request_id=talk,
            user_id=actor.user_id,
            api_key_id=None,
            account_id=account_id,
            provider="gemini",
            model=model,
            purpose="voice",
            task_id=None,
            workflow_run_id=None,
            status="succeeded",
            error_code=None,
            attempts=1,
            fallback_index=0,
            stream=True,
            latency_ms=body.seconds * 1000,
            usage=body.usage,
        )
        await db.commit()
