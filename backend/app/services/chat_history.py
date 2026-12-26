"""What was said in a chat, whichever mode it was said in (F-06).

A plain answer is a task, and an agent with tools keeps a conversation of its
own. The page shows both as one chat, so each gets what was said in the other:
the user's messages and the answers, never what an agent read or ran.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Task, TaskStatus
from app.models.agent_session import AgentEvent, AgentSession

MAX_TURNS, MAX_CHARS = 20, 48_000
_MAX_EVENTS = 400  # an agent says something between its steps, too

NOT_SENT = (
    "(Lycosa: an agent that works in a folder of the user also answered in this chat. Its part "
    "is not included, because the user has not allowed content of that folder to be sent to the "
    "provider of this model. If they ask about it, say so. They can allow it in the settings of "
    "this chat, in the mode Plan or Agent.)"
)


@dataclass(frozen=True)
class Turn:
    at: datetime
    question: str
    answer: str


def aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)  # SQLite drops the zone


def of_tasks(tasks: Iterable[Task]) -> list[Turn]:
    """The plain answers that came to their end."""
    turns = []
    for task in tasks:
        question = (task.payload or {}).get("prompt")
        answer = (task.result or {}).get("output")
        if task.status != TaskStatus.SUCCEEDED:
            continue
        if isinstance(question, str) and isinstance(answer, str) and answer:
            turns.append(Turn(aware(task.queued_at), question, answer))
    return turns


async def of_agent(db: AsyncSession, agent: AgentSession | None) -> list[Turn]:
    """The user's messages to the agent, each with the last thing it said."""
    if agent is None:
        return []
    events = await db.scalars(
        select(AgentEvent)
        .where(AgentEvent.session_id == agent.id, AgentEvent.kind.in_(("user", "assistant")))
        .order_by(AgentEvent.seq.desc())
        .limit(_MAX_EVENTS)
    )
    turns: list[Turn] = []
    said = ""
    for event in events:  # the newest first
        text = str(event.payload.get("text") or "")
        if event.kind == "assistant":
            said = said or text
        elif said:
            turns.append(Turn(aware(event.created_at), text, said))
            said = ""
    return turns[::-1]


def newest(turns: Iterable[Turn]) -> list[Turn]:
    """The last turns, in their order, as many as a model is given."""
    kept: list[Turn] = []
    left = MAX_CHARS
    for turn in sorted(turns, key=lambda t: t.at, reverse=True):
        size = len(turn.question) + len(turn.answer)
        if size > left or len(kept) == MAX_TURNS:
            break
        kept.append(turn)
        left -= size
    return kept[::-1]


def as_prompt(turns: Sequence[Turn], prompt: str, note: str | None = None) -> str:
    """The prompt of a plain answer: the program that runs it may know no turns."""
    if not turns:
        return f"{note}\n\n{prompt}" if note else prompt
    history = "\n\n".join(f"User: {t.question}\nAssistant: {t.answer}" for t in turns)
    parts = [
        "Continue this conversation. Earlier messages are conversation context.",
        *([note] if note else []),
        history,
        f"User: {prompt}\nAssistant:",
    ]
    return "\n\n".join(parts)
