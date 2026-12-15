"""Agent sessions API (ADR-047, Sprint 17 §13).

An agent session lives inside a CLI session: it is created, configured,
prompted and deleted through /cli/sessions. This router serves the rest of
it to the CLI card: its timeline, approvals, stop and undo, plus the folders
a computer's owner allowed. Sessions are personal."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.agent_runtime import runtime
from app.api.deps import DbDep, Principal, require_roles
from app.llm.accounts import Actor
from app.models.agent_session import AgentSession
from app.models.user import ROLE_ADMIN, ROLE_OPERATOR

router = APIRouter(prefix="/agent", tags=["agent"])
OperatorDep = Annotated[Principal, Depends(require_roles(ROLE_ADMIN, ROLE_OPERATOR))]


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]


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
        "tools": [{"id": t.get("id"), "risk": t.get("risk")} for t in listing["tools"]],
        "commands": listing.get("commands", {}),
    }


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
        await runtime.decide(db, session, actor, approval_id, body.decision == "approve")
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
