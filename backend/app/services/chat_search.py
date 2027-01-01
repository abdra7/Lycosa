"""Words in the user's own chats (ADR-091): the CLI, bots, groups of bots and workflows."""

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import Select, and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    BotGroup,
    BotGroupMember,
    BotGroupMessage,
    CliSession,
    CliWorkspace,
    Task,
)
from app.models.agent_session import AgentEvent, AgentSession
from app.models.bot import Bot
from app.services.chat_history import aware

MOST = 30
MAX_WORDS = 8
_BEFORE, _AFTER = 50, 110


class Found(BaseModel):
    """A message that has all the words."""

    kind: Literal["session", "bot", "agent", "group"]
    place_id: uuid.UUID  # the workspace, the bot, the workflow or the group
    place: str  # its name
    session_id: uuid.UUID | None  # the chat in it; a group is one itself
    chat: str
    archived: bool = False
    mine: bool  # the user wrote it, not a model
    text: str  # around the first word
    at: datetime


async def find(db: AsyncSession, owned: Select[Any], owner: tuple[str, uuid.UUID], words: str):
    """The newest first. `owned`: the numbers of the user's workspaces."""
    wanted = words.split()[:MAX_WORDS]
    found = [
        *await _said(db, owned, wanted),
        *await _by_agents(db, owned, wanted),
        *await _in_groups(db, owner, wanted),
    ]
    return sorted(found, key=lambda f: f.at, reverse=True)[:MOST]


def _has(column: Any, words: list[str]) -> Any:
    return and_(*(column.icontains(word, autoescape=True) for word in words))


def _around(text: str, word: str) -> str:
    """One line, with the word in it."""
    line = re.sub(r"\s+", " ", text).strip()
    at = max(0, line.lower().find(word.lower()) - _BEFORE)
    piece = line[at : at + _BEFORE + _AFTER]
    return ("… " if at else "") + piece + (" …" if at + len(piece) < len(line) else "")


def _chats(owned: Select[Any]) -> Select[Any]:
    """A bot's chat in a group shows what the group says, so it is found there."""
    return (
        select(CliSession, CliWorkspace, Bot.workspace_id)
        .join(CliWorkspace, CliWorkspace.id == CliSession.workspace_id)
        .outerjoin(Bot, Bot.workspace_id == CliWorkspace.id)
        .where(
            CliSession.workspace_id.in_(owned),
            CliSession.id.not_in(select(BotGroupMember.session_id)),
        )
    )


def _found(
    chat: CliSession, place: CliWorkspace, bot: Any, mine: bool, text: str, word: str, at: datetime
) -> Found:
    return Found(
        kind="bot" if bot else "agent" if place.kind == "workflow" else "session",
        place_id=place.id,
        place=place.name,
        session_id=chat.id,
        chat=chat.name,
        archived=chat.archived,
        mine=mine,
        text=_around(text, word),
        at=aware(at),
    )


async def _said(db: AsyncSession, owned: Select[Any], words: list[str]) -> list[Found]:
    found = []
    for mine, column in (
        (True, Task.payload["prompt"].as_string()),
        (False, Task.result["output"].as_string()),
    ):
        rows = await db.execute(
            _chats(owned)
            .add_columns(column, Task.queued_at)
            .join(Task, Task.cli_session_id == CliSession.id)
            .where(_has(column, words))
            .order_by(Task.queued_at.desc())
            .limit(MOST)
        )
        found += [_found(c, p, b, mine, text, words[0], at) for c, p, b, text, at in rows]
    return found


async def _by_agents(db: AsyncSession, owned: Select[Any], words: list[str]) -> list[Found]:
    text = AgentEvent.payload["text"].as_string()
    rows = await db.execute(
        _chats(owned)
        .add_columns(AgentEvent.kind, text, AgentEvent.created_at)
        .join(AgentSession, AgentSession.cli_session_id == CliSession.id)
        .join(AgentEvent, AgentEvent.session_id == AgentSession.id)
        .where(AgentEvent.kind.in_(("user", "assistant")), _has(text, words))
        .order_by(AgentEvent.created_at.desc())
        .limit(MOST)
    )
    return [_found(c, p, b, kind == "user", t, words[0], at) for c, p, b, kind, t, at in rows]


async def _in_groups(
    db: AsyncSession, owner: tuple[str, uuid.UUID], words: list[str]
) -> list[Found]:
    rows = await db.execute(
        select(BotGroup, BotGroupMessage)
        .join(BotGroupMessage, BotGroupMessage.group_id == BotGroup.id)
        .where(
            BotGroup.owner_type == owner[0],
            BotGroup.owner_id == owner[1],
            BotGroupMessage.kind != "note",
            _has(BotGroupMessage.text, words),
        )
        .order_by(BotGroupMessage.created_at.desc())
        .limit(MOST)
    )
    return [
        Found(
            kind="group",
            place_id=group.id,
            place=group.name,
            session_id=None,
            chat=group.name,
            mine=message.kind == "user",
            text=_around(message.text, words[0]),
            at=aware(message.created_at),
        )
        for group, message in rows
    ]
