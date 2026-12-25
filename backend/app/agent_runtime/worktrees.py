"""An agent's own copy of its project (ADR-061), as the controller drives it.

The copy is made and kept by the Local Agent of the computer with the folder.
Here is when: it is brought up to date before a turn, its work is saved after
one, and it goes back to the folder only when the user says so. Which copy an
agent works in is part of its session's state; the folder the user chose stays
the session's workspace, and what was answered with "don't ask again" counts
for that folder.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_runtime import runtime
from app.agent_runtime.runtime import RuntimeError_
from app.models.agent_session import AgentSession
from app.services import node_link
from app.services.node_link import NodeLinkError

ANSWER_SECONDS = 180.0  # a big project takes a while to copy


def branch_name(workflow: str, agent: str, session_id: uuid.UUID) -> str:
    """Readable, and never the same for two agents."""
    return f"lycosa/{_slug(workflow)}/{_slug(agent)}-{session_id.hex[:6]}"


def _slug(name: str) -> str:
    return re.sub(r"[\W_]+", "-", name.casefold()).strip("-")[:40] or "agent"


async def _ask(db: AsyncSession, agent: AgentSession, action: str, **fields: Any) -> dict[str, Any]:
    # looking at a copy and removing it stay possible on every computer (ADR-067)
    node = await runtime._node_target(db, agent.node_id, ending=action in ("status", "remove"))
    copy_of = str(agent.cli_session_id)
    body: dict[str, Any] = {
        "call_id": f"worktree-{uuid.uuid4().hex}",
        "action": action,
        "workspace": agent.workspace,
        "agent": copy_of,
        **fields,
    }
    if action == "merge" or fields.get("discard"):
        # these change the user's folder or throw work away: signed like a delete
        expires = int((datetime.now(UTC) + timedelta(minutes=5)).timestamp())
        signature = runtime.sign_approval(
            node.token,
            call_id=body["call_id"],
            tool=f"worktree_{action}",
            arguments={"agent": copy_of, **fields},
            workspace=agent.workspace,
            expires_at=expires,
        )
        body["approval"] = {"signature": signature, "expires_at": expires}
    try:
        answer = await node_link.call(
            node, "POST", "/tools/worktree", json=body, answer_seconds=ANSWER_SECONDS
        )
    except NodeLinkError as exc:
        if exc.status == 404:
            raise RuntimeError_(
                409,
                f"{node.name}'s agent can't make copies of a project yet. Update Lycosa there, "
                "or let this agent work in the folder itself.",
            ) from None
        if exc.status == 409:  # a reason for the user, in full sentences
            raise RuntimeError_(409, str(exc).removeprefix(f"{node.name}'s agent: ")) from None
        raise RuntimeError_(502, str(exc)) from None
    if not isinstance(answer, dict):
        raise RuntimeError_(502, f"{node.name}'s agent gave an answer that can't be read")
    return answer


async def prepare(
    db: AsyncSession, agent: AgentSession, branch: str, builds_on: list[uuid.UUID]
) -> str | None:
    """Before a turn: the copy, with what is new in the folder and in the copies
    of the agents this one builds on. Returns what its model must know."""
    copy = await _ask(db, agent, "open", branch=branch, builds_on=[str(i) for i in builds_on])
    conflicts = [str(f) for f in copy.get("conflicts") or []]
    runtime._set_state(agent, worktree={"path": copy["path"], "branch": copy["branch"]})
    if copy.get("created") or copy.get("took") or conflicts:
        await runtime.emit(
            db,
            agent,
            "worktree",
            action="opened" if copy.get("created") else "updated",
            branch=copy["branch"],
            took=copy.get("took") or [],
            conflicts=conflicts,
        )
    if not conflicts:
        return None
    return (
        "The newest work of others was brought into your copy, and these files were changed "
        f"on both sides: {', '.join(conflicts[:50])}. Where they hold conflict marks (<<<<<<<, "
        "=======, >>>>>>>), first join both versions so that nothing is lost, and remove the marks."
    )


async def save(db: AsyncSession, agent: AgentSession) -> None:
    """After a turn: its work as a commit on the agent's branch. A problem is
    told in the chat; the turn itself is done."""
    if not agent.state.get("worktree"):
        return
    try:
        await _ask(db, agent, "save", message=_message(agent))
    except RuntimeError_ as exc:
        await runtime.emit(db, agent, "worktree", action="not_saved", error=str(exc))


def _message(agent: AgentSession) -> str:
    text = " ".join(str(agent.state.get("turn_text") or "").split())
    return f"{agent.title}: {text[:72]}" if text else agent.title


async def status(db: AsyncSession, agent: AgentSession) -> dict[str, Any]:
    return await _ask(db, agent, "status")


async def merge(db: AsyncSession, agent: AgentSession) -> dict[str, Any]:
    done = await _ask(db, agent, "merge", message=_message(agent))
    if done.get("merged"):
        await runtime.emit(
            db,
            agent,
            "worktree",
            action="merged",
            into=done.get("into"),
            files=done.get("files"),
        )
    return done


async def remove(db: AsyncSession, agent: AgentSession, *, discard: bool = False) -> str | None:
    """Returns the branch that keeps work which isn't in the folder yet."""
    done = await _ask(db, agent, "remove", discard=discard)
    state = {k: v for k, v in agent.state.items() if k not in ("worktree", "cwd")}
    agent.state = state
    kept = done.get("kept_branch")
    action = "discarded" if discard else "removed"
    await runtime.emit(db, agent, "worktree", action=action, kept_branch=kept)
    return kept
