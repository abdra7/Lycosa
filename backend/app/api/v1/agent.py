"""Agent sessions API (ADR-047): create a session, talk to it, approve or reject
its actions, stop it, and roll back a change. Sessions are personal."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.agent_runtime import runtime
from app.api.deps import DbDep, Principal, require_roles
from app.llm.accounts import AccountError, Actor, require_account
from app.llm.catalog import spec as provider_spec
from app.llm.routing import is_local_target
from app.models.agent_session import AgentSession
from app.models.user import ROLE_ADMIN, ROLE_OPERATOR
from app.services.audit import audit

router = APIRouter(prefix="/agent", tags=["agent"])
OperatorDep = Annotated[Principal, Depends(require_roles(ROLE_ADMIN, ROLE_OPERATOR))]
MAX_SESSIONS_PER_USER = 100


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="Agent session", min_length=1, max_length=80)
    mode: Literal["chat", "plan", "agent", "autonomous"] = "agent"
    account_id: uuid.UUID
    model: str = Field(min_length=1, max_length=200)
    node_id: uuid.UUID
    workspace: str = Field(min_length=1, max_length=1024)
    # sending workspace content to a cloud model needs the user's explicit yes
    cloud_consent: bool = False


class SessionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["chat", "plan", "agent", "autonomous"] | None = None
    title: str | None = Field(default=None, min_length=1, max_length=80)


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=20_000)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]


class RollbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checkpoint_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class SessionOut(BaseModel):
    id: uuid.UUID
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


@router.post("/sessions", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
async def create_session(body: SessionCreate, principal: OperatorDep, db: DbDep) -> SessionOut:
    actor = _actor(principal)
    try:
        account = await require_account(db, actor, body.account_id, "use")
    except AccountError as exc:
        raise HTTPException(exc.status, exc.message) from None
    if body.mode != "chat" and provider_spec(account.provider).capabilities.tool_calling is False:
        raise HTTPException(422, "This provider does not support tool calling; use chat mode")
    if not is_local_target(account) and not body.cloud_consent:
        raise HTTPException(
            422,
            "This model runs in the cloud: confirm that workspace files you let the agent "
            "read may be sent to the provider (cloud_consent)",
        )
    if await runtime.count_sessions(db, actor.user_id) >= MAX_SESSIONS_PER_USER:
        raise HTTPException(409, "Too many agent sessions; delete some first")
    if body.mode != "chat":
        try:
            listing = await runtime.node_tools(db, body.node_id)
        except runtime.RuntimeError_ as exc:
            raise _http(exc) from None
        if body.workspace not in listing.get("workspaces", []):
            raise HTTPException(422, "That folder is not an allowed workspace on this computer")
    session = AgentSession(
        owner_user_id=actor.user_id,
        title=body.title,
        mode=body.mode,
        account_id=account.id,
        model=body.model,
        node_id=body.node_id,
        workspace=body.workspace,
        status="idle",
        state={},
        next_seq=1,
    )
    db.add(session)
    await db.flush()
    await audit(
        db,
        action="agent.session.create",
        actor_user_id=actor.user_id,
        resource_type="agent_session",
        resource_id=str(session.id),
        detail={
            "mode": body.mode,
            "provider": account.provider,
            "node_id": str(body.node_id),
            "workspace": body.workspace,
        },
    )
    await db.commit()
    await db.refresh(session)
    return _out(session)


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(principal: OperatorDep, db: DbDep) -> list[SessionOut]:
    actor = _actor(principal)
    rows = (
        await db.execute(
            select(AgentSession)
            .where(AgentSession.owner_user_id == actor.user_id)
            .order_by(AgentSession.updated_at.desc())
        )
    ).scalars()
    return [_out(s) for s in rows]


@router.get("/sessions/{session_id}", response_model=SessionOut)
async def get_session(session_id: uuid.UUID, principal: OperatorDep, db: DbDep) -> SessionOut:
    return _out(await _owned(db, session_id, _actor(principal)))


@router.patch("/sessions/{session_id}", response_model=SessionOut)
async def patch_session(
    session_id: uuid.UUID, body: SessionPatch, principal: OperatorDep, db: DbDep
) -> SessionOut:
    session = await _owned(db, session_id, _actor(principal))
    if session.status in ("running", "awaiting_approval"):
        raise HTTPException(409, "Stop the agent before changing the session")
    if body.mode is not None:
        session.mode = body.mode
    if body.title is not None:
        session.title = body.title
    await db.commit()
    await db.refresh(session)
    return _out(session)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(session_id: uuid.UUID, principal: OperatorDep, db: DbDep) -> None:
    session = await _owned(db, session_id, _actor(principal))
    if session.status in ("running", "awaiting_approval"):
        raise HTTPException(409, "Stop the agent before deleting the session")
    await db.delete(session)
    await db.commit()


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


@router.post(
    "/sessions/{session_id}/messages",
    response_model=SessionOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def send_message(
    session_id: uuid.UUID, body: MessageIn, principal: OperatorDep, db: DbDep
) -> SessionOut:
    actor = _actor(principal)
    session = await _owned(db, session_id, actor)
    if not body.text.strip():
        raise HTTPException(422, "Write a message")
    try:
        await runtime.start_turn(db, session, actor, body.text.strip())
    except runtime.RuntimeError_ as exc:
        raise _http(exc) from None
    await db.refresh(session)
    return _out(session)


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
