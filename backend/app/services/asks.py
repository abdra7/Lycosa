"""All that waits for a yes or an answer of its user, wherever it works (ADR-093): sessions of
the CLI, bots, bots in a group, agents of a workflow, and the voice assistant."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import get_event_bus
from app.models import (
    Bot,
    BotGroup,
    BotGroupMember,
    CliSession,
    CliWorkspace,
    Node,
)
from app.models.agent_session import AgentApproval, AgentEvent, AgentSession
from app.services.chat_history import aware

EVENT = "asks.changed"


class Ask(BaseModel):
    session_id: uuid.UUID  # of the agent, for its answer
    # the chat it stands in, as the app opens it
    kind: Literal["session", "bot", "agent", "group", "voice"]
    place_id: uuid.UUID
    chat_id: uuid.UUID | None
    who: str  # the agent, the bot or the session
    place: str  # its workflow, group or workspace
    folder: str
    computer: str | None
    event: dict[str, Any]  # of its timeline: what it asks
    expires_at: datetime | None  # a yes after it counts as no; a question has no end


def changed() -> None:
    """Something waits now, or doesn't any more. Every signed-in user gets every event, so
    it says nothing else."""
    get_event_bus().publish(EVENT)


async def event_of(db: AsyncSession, agent: AgentSession) -> dict[str, Any] | None:
    """What an agent that waits asks, as it stands in its timeline."""
    event = await db.scalar(
        select(AgentEvent)
        .where(
            AgentEvent.session_id == agent.id,
            AgentEvent.kind.in_(("approval_requested", "question")),
        )
        .order_by(AgentEvent.seq.desc())
        .limit(1)
    )
    return event and {
        "seq": event.seq,
        "kind": event.kind,
        "payload": event.payload,
        "created_at": event.created_at,
    }


async def of(db: AsyncSession, user_id: uuid.UUID) -> list[Ask]:
    """The one that waits longest comes first."""
    rows = await db.execute(
        select(AgentSession, CliSession, CliWorkspace, Bot.workspace_id, BotGroup, Node.name)
        .outerjoin(CliSession, CliSession.id == AgentSession.cli_session_id)
        .outerjoin(CliWorkspace, CliWorkspace.id == CliSession.workspace_id)
        .outerjoin(Bot, Bot.workspace_id == CliWorkspace.id)
        .outerjoin(BotGroupMember, BotGroupMember.session_id == CliSession.id)
        .outerjoin(BotGroup, BotGroup.id == BotGroupMember.group_id)
        .outerjoin(Node, Node.id == AgentSession.node_id)
        .where(AgentSession.owner_user_id == user_id, AgentSession.status == "awaiting_approval")
    )
    asks = []
    for agent, chat, place, bot, group, computer in rows.all():
        talk = chat is None and bool((agent.state or {}).get("voice"))
        if chat is None and not talk:
            continue
        event = await event_of(db, agent)
        if event is None:
            continue
        expires = None
        if event["kind"] == "approval_requested":
            number = uuid.UUID(event["payload"]["approval_id"])
            approval = await db.get(AgentApproval, number)
            if approval is None or approval.status != "pending":
                continue
            expires = aware(approval.expires_at)
        kind = "voice" if talk else "group" if group else "bot" if bot else "agent"
        if kind == "agent" and place.kind != "workflow":
            kind = "session"
        asks.append(
            Ask(
                session_id=agent.id,
                kind=kind,
                place_id=agent.id if talk else group.id if group else place.id,
                chat_id=None if group or talk else chat.id,
                who=agent.title if talk else place.name if bot else chat.name,
                place=group.name if group else "" if bot or talk else place.name,
                folder=agent.workspace,
                computer=computer,
                event=event,
                expires_at=expires,
            )
        )
    return sorted(asks, key=lambda a: aware(a.event["created_at"]))
