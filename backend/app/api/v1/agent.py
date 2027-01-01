"""Agent sessions API (ADR-047, Sprint 17 §13).

An agent session lives inside a CLI session: it is created, configured,
prompted and deleted through /cli/sessions. This router serves the rest of
it to the CLI card: its timeline, approvals, stop and undo, plus the folders
a computer's owner allowed. Sessions are personal."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.agent_runtime import commands, gallery, runtime
from app.api.deps import DbDep, Principal, require_roles
from app.db.base import storable
from app.llm.accounts import Actor
from app.models.agent_session import AgentCommandRule, AgentSession
from app.models.user import ROLE_ADMIN, ROLE_OPERATOR
from app.services import asks

router = APIRouter(prefix="/agent", tags=["agent"])
OperatorDep = Annotated[Principal, Depends(require_roles(ROLE_ADMIN, ROLE_OPERATOR))]


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    # terminal commands (ADR-049), like Claude Code's prompt: "Yes, and don't ask
    # again" saves allow rules; "No" can tell the agent what to do instead
    remember: bool = False
    feedback: str | None = Field(default=None, max_length=2000)


class AnswerIn(BaseModel):
    """What the user says to an agent's question: one of its answers, or own words."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    answer: str = Field(min_length=1, max_length=2000)


class RollbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checkpoint_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class SessionOut(BaseModel):
    id: uuid.UUID
    cli_session_id: uuid.UUID | None
    title: str
    mode: str
    account_id: uuid.UUID | None
    model: str
    node_id: uuid.UUID | None
    workspace: str
    status: str
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class EventOut(BaseModel):
    seq: int
    kind: str
    payload: dict[str, Any]
    created_at: datetime


def _actor(principal: Principal) -> Actor:
    if principal.type != "user":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Agent sessions need a user session")
    return Actor.from_principal(principal)


def _out(session: AgentSession) -> SessionOut:
    return SessionOut.model_validate(session, from_attributes=True)


def _http(exc: runtime.RuntimeError_) -> HTTPException:
    return HTTPException(exc.status, str(exc))


async def _owned(db, session_id: uuid.UUID, actor: Actor) -> AgentSession:
    session = await db.get(AgentSession, session_id)
    if session is None or session.owner_user_id != actor.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent session not found")
    return session


@router.get("/nodes/{node_id}/workspaces")
async def node_workspaces(node_id: uuid.UUID, principal: OperatorDep, db: DbDep) -> dict[str, Any]:
    """The folders the node's owner allowed, and the tools its agent offers."""
    _actor(principal)
    try:
        listing = await runtime.node_tools(db, node_id)
    except runtime.RuntimeError_ as exc:
        raise _http(exc) from None
    return {
        "workspaces": listing.get("workspaces", []),
        # None: an agent from before the browser (ADR-075)
        "browser": listing.get("browser"),
        "tools": [{"id": t.get("id"), "risk": t.get("risk")} for t in listing["tools"]],
        "commands": listing.get("commands", {}),
    }


@router.get("/asks", response_model=list[asks.Ask])
async def what_waits(principal: OperatorDep, db: DbDep) -> list[asks.Ask]:
    """Everything that waits for this user's yes or answer, in one request (ADR-093)."""
    if principal.type != "user":
        return []
    return await asks.of(db, principal.id)


@router.get("/sessions/{session_id}", response_model=SessionOut)
async def get_session(session_id: uuid.UUID, principal: OperatorDep, db: DbDep) -> SessionOut:
    return _out(await _owned(db, session_id, _actor(principal)))


@router.get("/sessions/{session_id}/events", response_model=list[EventOut])
async def session_events(
    session_id: uuid.UUID,
    principal: OperatorDep,
    db: DbDep,
    after: Annotated[int, Query(ge=0)] = 0,
) -> list[EventOut]:
    await _owned(db, session_id, _actor(principal))
    return [
        EventOut.model_validate(e, from_attributes=True)
        for e in await runtime.events_after(db, session_id, after)
    ]


@router.get("/sessions/{session_id}/pictures")
async def session_pictures(
    session_id: uuid.UUID, principal: OperatorDep, db: DbDep
) -> dict[str, list[str]]:
    """Which pictures of this agent's web pages are kept (ADR-086)."""
    await _owned(db, session_id, _actor(principal))
    return {"pictures": gallery.names(session_id)}


@router.get("/sessions/{session_id}/pictures/{picture_id}")
async def session_picture(
    session_id: uuid.UUID, picture_id: str, principal: OperatorDep, db: DbDep, response: Response
) -> dict[str, str]:
    """One of them. Only its session's owner gets it."""
    await _owned(db, session_id, _actor(principal))
    data = gallery.get(session_id, picture_id)
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This picture isn't kept any more")
    response.headers["Cache-Control"] = "no-store"
    return {"media_type": "image/png", "base64": data}


@router.post("/sessions/{session_id}/approvals/{approval_id}", response_model=SessionOut)
async def decide_approval(
    session_id: uuid.UUID,
    approval_id: uuid.UUID,
    body: DecisionIn,
    principal: OperatorDep,
    db: DbDep,
) -> SessionOut:
    actor = _actor(principal)
    session = await _owned(db, session_id, actor)
    try:
        await runtime.decide(
            db,
            session,
            actor,
            approval_id,
            body.decision == "approve",
            remember=body.remember,
            feedback=body.feedback,
        )
    except runtime.RuntimeError_ as exc:
        raise _http(exc) from None
    await db.refresh(session)
    return _out(session)


@router.post("/sessions/{session_id}/questions/{question_id}", response_model=SessionOut)
async def answer_question(
    session_id: uuid.UUID,
    question_id: uuid.UUID,
    body: AnswerIn,
    principal: OperatorDep,
    db: DbDep,
) -> SessionOut:
    actor = _actor(principal)
    session = await _owned(db, session_id, actor)
    try:
        await runtime.answer_question(db, session, actor, question_id, storable(body.answer))
    except runtime.RuntimeError_ as exc:
        raise _http(exc) from None
    await db.refresh(session)
    return _out(session)


@router.post("/sessions/{session_id}/stop", response_model=SessionOut)
async def stop_session(session_id: uuid.UUID, principal: OperatorDep, db: DbDep) -> SessionOut:
    actor = _actor(principal)
    session = await _owned(db, session_id, actor)
    await runtime.stop(db, session, actor)
    await db.refresh(session)
    return _out(session)


@router.post("/sessions/{session_id}/rollback")
async def rollback_change(
    session_id: uuid.UUID, body: RollbackIn, principal: OperatorDep, db: DbDep
) -> dict[str, Any]:
    actor = _actor(principal)
    session = await _owned(db, session_id, actor)
    if session.status in ("running", "awaiting_approval"):
        raise HTTPException(409, "Stop the agent before rolling back")
    try:
        return await runtime.rollback(db, session, actor, body.checkpoint_id)
    except runtime.RuntimeError_ as exc:
        raise _http(exc) from None


# --- terminal commands (ADR-049) ------------------------------------------------------


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["allow", "deny"]
    pattern: str = Field(min_length=1, max_length=500)


class RuleOut(BaseModel):
    id: uuid.UUID
    kind: str
    pattern: str
    created_at: datetime


@router.get("/sessions/{session_id}/commands")
async def list_background_commands(
    session_id: uuid.UUID, principal: OperatorDep, db: DbDep
) -> list[dict[str, Any]]:
    """The background commands this session started, and whether they still run."""
    session = await _owned(db, session_id, _actor(principal))
    try:
        return await runtime.background_commands(db, session)
    except runtime.RuntimeError_ as exc:
        raise _http(exc) from None


@router.post("/sessions/{session_id}/commands/{task_id}/stop")
async def stop_background_command(
    session_id: uuid.UUID, task_id: str, principal: OperatorDep, db: DbDep
) -> dict[str, Any]:
    actor = _actor(principal)
    session = await _owned(db, session_id, actor)
    try:
        return await runtime.stop_background(db, session, actor, task_id)
    except runtime.RuntimeError_ as exc:
        raise _http(exc) from None


def _rules_query(session: AgentSession):
    return select(AgentCommandRule).where(
        AgentCommandRule.owner_user_id == session.owner_user_id,
        AgentCommandRule.node_id == session.node_id,
        AgentCommandRule.workspace == session.workspace,
    )


@router.get("/sessions/{session_id}/rules", response_model=list[RuleOut])
async def list_rules(session_id: uuid.UUID, principal: OperatorDep, db: DbDep) -> list[RuleOut]:
    """Your command rules for this session's computer and folder."""
    session = await _owned(db, session_id, _actor(principal))
    rules = (await db.scalars(_rules_query(session).order_by(AgentCommandRule.created_at))).all()
    return [
        RuleOut(id=r.id, kind=r.kind, pattern=r.pattern, created_at=r.created_at) for r in rules
    ]


@router.post(
    "/sessions/{session_id}/rules",
    response_model=list[RuleOut],
    status_code=status.HTTP_201_CREATED,
)
async def add_rule(
    session_id: uuid.UUID, body: RuleIn, principal: OperatorDep, db: DbDep
) -> list[RuleOut]:
    session = await _owned(db, session_id, _actor(principal))
    if not commands.valid_rule(body.pattern):
        raise HTTPException(422, "Put the * after the command, e.g. 'npm run *'")
    await runtime.save_rules(db, session, body.kind, [body.pattern])
    await db.commit()
    return await list_rules(session_id, principal, db)


@router.delete("/sessions/{session_id}/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    session_id: uuid.UUID, rule_id: uuid.UUID, principal: OperatorDep, db: DbDep
) -> None:
    session = await _owned(db, session_id, _actor(principal))
    rule = await db.scalar(_rules_query(session).where(AgentCommandRule.id == rule_id))
    if rule is None:
        raise HTTPException(404, "Rule not found")
    await db.delete(rule)
    await db.commit()
