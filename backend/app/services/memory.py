"""What the model of a chat remembers, and when it starts new (ADR-092).

Clearing deletes nothing: the chat keeps its tasks, events, pictures and files, and the user
still sees all of it. From its mark on, the model gets only what was said after it.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm.adapters.base import as_count
from app.llm.spent import held
from app.llm.types import TokenTotals, Usage
from app.models import CliSession, CliWorkspace, Task, TaskStatus
from app.models.agent_session import AgentSession

_COUNTS = ("prompt_tokens", "completion_tokens", "total_tokens")
MAX_MARKS = 50  # in the chat's history; the older ones are only lines in it
# what an agent keeps of a conversation. All else in its state is about where and how it works
_CONVERSATION = (
    "messages",
    "context",
    "short",
    "plan",
    "answers_seen",
    "ran",
    "proposed",
    "pending",
    "feedback",
    "answer",
    "retry",
)


def _mark(session: CliSession) -> dict[str, Any]:
    return (session.clears or [{}])[-1]


def cleared_at(session: CliSession) -> datetime | None:
    at = _mark(session).get("at")
    return datetime.fromisoformat(at) if at else None


def first_event(session: CliSession) -> int:
    """Of its agent's timeline, the first that its model still knows."""
    return int(_mark(session).get("agent_seq") or 0)


def since(session: CliSession, tasks: Sequence[Task]) -> list[Task]:
    """The plain answers that its model still knows."""
    at = cleared_at(session)
    return [t for t in tasks if at is None or _aware(t.queued_at) > at]


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _of_agent(agent: AgentSession | None) -> TokenTotals:
    return TokenTotals.model_validate((agent.state or {}).get("usage") or {} if agent else {})


def tokens(tasks: Sequence[Task], agent: AgentSession | None) -> TokenTotals | None:
    """The whole chat's tokens. A turn whose provider gave no count is
    counted as such, so that a partial sum never looks complete."""
    totals = _of_agent(agent)
    for task in tasks:
        result = task.result or {}
        if task.status != TaskStatus.SUCCEEDED or not result.get("model"):
            continue  # no model answered
        counts = result.get("usage")
        counts = counts if isinstance(counts, dict) else {}
        known = Usage(
            prompt_tokens=as_count(counts.get("prompt_tokens")),
            completion_tokens=as_count(counts.get("completion_tokens")),
            total_tokens=as_count(counts.get("total_tokens")),
            estimated=counts.get("estimated") is True,
        )
        if not totals.add(known):
            totals.uncounted_turns += 1
    return totals if totals.total or totals.uncounted_turns else None


def used(session: CliSession, tasks: Sequence[Task], agent: AgentSession | None) -> TokenTotals:
    """The same since its last mark: what the limit counts."""
    totals = tokens(since(session, tasks), agent) or TokenTotals()
    totals.total = max(0, totals.total - int(_mark(session).get("agent_tokens") or 0))
    return totals


def context(
    session: CliSession, tasks: Sequence[Task], agent: AgentSession | None
) -> dict[str, Any] | None:
    """How full its model's memory is: by its last answer, plain or with tools."""
    of_agent = (agent.state or {}).get("context") if agent else None
    last = next(
        (t for t in reversed(since(session, tasks)) if t.status == TaskStatus.SUCCEEDED), None
    )
    result = (last.result or {}) if last else {}
    counts, model = result.get("usage"), str(result.get("model") or "")
    if last is None or last.finished_at is None or not model or not isinstance(counts, dict):
        return of_agent
    # a computer's own model has its plain name there, and an account's its provider before it
    of_node = "node_name" in result
    provider, _, name = ("", "", model) if of_node else model.partition(":")
    if of_agent and datetime.fromisoformat(of_agent["at"]) > _aware(last.finished_at):
        return of_agent
    used = held(Usage(**{k: as_count(counts.get(k)) for k in _COUNTS}))
    if used is None:
        return of_agent
    return {
        "used": used,
        "estimated": counts.get("estimated") is True,
        "provider": provider,
        "model": name,
        "node": result.get("node"),
    }


def limit_of(session: CliSession, place: CliWorkspace | None) -> int | None:
    own = session.token_limit
    return (own if own is not None else place.token_limit if place else None) or None


def clear(
    session: CliSession,
    agent: AgentSession | None,
    by: Literal["user", "limit"],
    limit: int | None = None,
) -> None:
    """Only while nothing works in this chat."""
    from app.agent_runtime import looks

    now = datetime.now(UTC)
    mark = {
        "at": now.isoformat(),
        "by": by,
        "limit": limit,
        "agent_tokens": _of_agent(agent).total,
        "agent_seq": agent.next_seq if agent else 0,
    }
    session.clears = [*(session.clears or []), mark][-MAX_MARKS:]
    if agent is not None:
        kept = {k: v for k, v in (agent.state or {}).items() if k not in _CONVERSATION}
        # the plain answers from before don't come back with its next message (F-06)
        agent.state = {**kept, "heard_until": now.isoformat()}
        if agent.status in ("stopped", "failed"):
            agent.status, agent.last_error = "idle", None  # nothing is left to go on with
        looks.forget(agent.id)


async def clear_if_full(db: AsyncSession, session_id: uuid.UUID | None) -> bool:
    """Between two turns, never in one. The caller holds the chat, and saves it."""
    session = await db.get(CliSession, session_id) if session_id else None
    if session is None:
        return False
    limit = limit_of(session, await db.get(CliWorkspace, session.workspace_id))
    if limit is None:
        return False
    agent = await db.scalar(select(AgentSession).where(AgentSession.cli_session_id == session.id))
    tasks = list(await db.scalars(select(Task).where(Task.cli_session_id == session.id)))
    if used(session, tasks, agent).total < limit:
        return False
    clear(session, agent, "limit", limit)
    return True
