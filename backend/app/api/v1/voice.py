"""The voice assistant (ADR-095). The app holds the line to the model; here it gets a token for
it, and here every action is decided and run."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_runtime import gallery, runtime, screen, voice
from app.api.deps import DbDep, Principal, require_roles
from app.llm import live, usage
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
    LineIn,
    TalkIn,
    TalkOut,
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


async def _line(
    db: AsyncSession, actor: Actor, session: AgentSession, body: TalkIn, **more: object
) -> live.Line:
    try:
        account = await require_account(db, actor, body.account_id, "use")
        tools, why = await voice.tools_of(db, session)
        told = voice.system(
            session, tools, why, manner=body.manner, languages=body.languages, now=body.now
        )
        setup = live.setup_of(
            body.model,
            system=told,
            tools=voice.specs(tools),
            voice=body.voice,
            languages=body.languages,
            **more,  # type: ignore[arg-type]
        )
        return await live.open_line(db, account, setup)
    except AccountError as exc:
        raise HTTPException(exc.status, exc.message) from None
    except LLMError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, exc.public_message) from None


@router.get("", response_model=ChatOut)
async def chat(principal: OperatorDep, db: DbDep) -> ChatOut:
    actor = _actor(principal)
    session = await voice.chat_of(db, actor.user_id) if actor.user_id else None
    return ChatOut(session_id=session.id if session else None, voices=live.VOICES)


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


@router.post("/talks/{talk}/line", response_model=live.Line)
async def another_line(talk: str, body: LineIn, principal: OperatorDep, db: DbDep) -> live.Line:
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    line = await _line(db, actor, session, body, handle=body.handle, plain=body.plain)
    await db.commit()
    return line


@router.post("/talks/{talk}/calls", response_model=CallOut)
async def call(talk: str, body: CallIn, principal: OperatorDep, db: DbDep) -> CallOut:
    actor = _actor(principal)
    session = await _talk(db, actor, talk)
    wanted = ToolCall(id=f"talk-{uuid.uuid4().hex[:12]}", name=body.name, arguments=body.arguments)
    try:
        answer = await voice.act(db, session, actor, wanted, body.heard)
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
