"""Bots (ADR-070): made once, talked to in many chats.

A bot is a workspace of the kind "bot" with a row in `bots`, and each chat with it
is a session in that workspace. So a new chat, its messages, answers, approvals,
stop and undo are the routes under /cli and /agent; cli.py gives every prompt the
bot's settings, name and instructions, and refuses it while the bot is stopped.
Here are only the bots themselves. They are personal."""

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_runtime import runtime as agent_runtime
from app.api.deps import DbDep, Principal
from app.api.v1.cli import (
    _AGENT_BUSY,
    _UNFINISHED,
    OperatorDep,
    _delete_agent,
    _ensure_idle,
    _forget_tasks,
    _normalized,
    _owned_workspaces,
    _session_out,
    _tasks,
    _validate_agent,
    _validate_target,
    in_a_group,
)
from app.llm.accounts import Actor
from app.models import AgentSession, Bot, BotGroupMember, CliSession, CliWorkspace, Task
from app.schemas.bots import BotChat, BotCreate, BotOut, BotPage, BotPatch
from app.schemas.cli import CliSettings, SessionOut
from app.services.audit import audit

router = APIRouter(prefix="/bots", tags=["bots"])
_KIND = "bot"
_NAME_CHARS = 60
# what a copy takes: the model and how much it thinks. Not the folder, the tools,
# the knowledge or the consent to send files to a provider
_MODEL_FIELDS = {
    "provider",
    "route",
    "llm_account_id",
    "model",
    "model_runtime",
    "reasoning_effort",
}


async def _owned(
    db: AsyncSession, bot_id: uuid.UUID, principal: Principal, *, change: bool = False
) -> tuple[CliWorkspace, Bot]:
    """`change` locks the bot: a prompt that already began is saved first, and the
    next one waits (`_follow_bot`)."""
    if change:
        await db.execute(
            update(Bot)
            .where(Bot.workspace_id == bot_id, Bot.workspace_id.in_(_owned_workspaces(principal)))
            .values(updated_at=func.now())
            .execution_options(synchronize_session=False)
        )
    row = (
        await db.execute(
            select(CliWorkspace, Bot)
            .join(Bot, Bot.workspace_id == CliWorkspace.id)
            .where(CliWorkspace.id == bot_id, CliWorkspace.id.in_(_owned_workspaces(principal)))
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Bot not found")
    return row[0], row[1]


async def _chat_ids(db: AsyncSession, bot_id: uuid.UUID) -> list[uuid.UUID]:
    return list(await db.scalars(select(CliSession.id).where(CliSession.workspace_id == bot_id)))


async def _last_chats(
    db: AsyncSession, bot_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, SessionOut]]:
    """{bot: (how many chats it has, the one used last)}, in three queries
    however many bots there are. Its chats in groups are on the groups' page."""
    newest = (
        select(
            CliSession.id,
            func.count().over(partition_by=CliSession.workspace_id).label("count"),
            func.row_number()
            .over(
                partition_by=CliSession.workspace_id,
                order_by=(CliSession.updated_at.desc(), CliSession.id),
            )
            .label("place"),
        )
        .where(CliSession.workspace_id.in_(bot_ids), ~in_a_group())
        .subquery()
    )
    rows = (
        await db.execute(
            select(CliSession, newest.c.count)
            .join(newest, newest.c.id == CliSession.id)
            .where(newest.c.place == 1)
        )
    ).all()
    ids = [session.id for session, _ in rows]
    asked = (
        select(
            Task.id,
            func.row_number()
            .over(partition_by=Task.cli_session_id, order_by=(Task.queued_at.desc(), Task.id))
            .label("place"),
        )
        .where(Task.cli_session_id.in_(ids))
        .subquery()
    )
    tasks = {
        t.cli_session_id: t
        for t in await db.scalars(
            select(Task).join(asked, asked.c.id == Task.id).where(asked.c.place == 1)
        )
    }
    agents = {
        a.cli_session_id: a
        for a in await db.scalars(select(AgentSession).where(AgentSession.cli_session_id.in_(ids)))
    }
    return {
        session.workspace_id: (
            count,
            _session_out(
                session,
                [task] if (task := tasks.get(session.id)) else [],
                agents.get(session.id),
            ),
        )
        for session, count in rows
    }


async def _out(db: AsyncSession, bots: list[tuple[CliWorkspace, Bot]]) -> list[BotOut]:
    chats = await _last_chats(db, [w.id for w, _ in bots]) if bots else {}
    return [
        BotOut(
            id=workspace.id,
            name=workspace.name,
            description=bot.description,
            icon=bot.icon,
            color=bot.color,
            instructions=bot.instructions,
            settings=CliSettings.model_validate(bot.settings),
            node_id=bot.node_id,
            stopped=bot.stopped,
            created_at=workspace.created_at,
            chat_count=(chats.get(workspace.id) or (0, None))[0],
            last_chat=(chats.get(workspace.id) or (0, None))[1],
        )
        for workspace, bot in bots
    ]


async def _saved(
    db: AsyncSession, principal: Principal, workspace: CliWorkspace, bot: Bot, what: str
) -> BotOut:
    await audit(
        db,
        action=f"bot.{what}",
        **principal.audit_actor(),
        resource_type="bot",
        resource_id=str(workspace.id),
    )
    await db.commit()
    await db.refresh(workspace)
    await db.refresh(bot)
    return (await _out(db, [(workspace, bot)]))[0]


async def _name(db: AsyncSession, workspace: CliWorkspace, name: str) -> None:
    workspace.name, workspace.normalized_name = name, _normalized(name, _KIND)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "You already have a bot with this name.") from None


async def _add(db: AsyncSession, principal: Principal, name: str, **fields) -> tuple:
    workspace = CliWorkspace(kind=_KIND, owner_type=principal.type, owner_id=principal.id)
    db.add(workspace)
    await _name(db, workspace, name)
    bot = Bot(workspace_id=workspace.id, stopped=False, **fields)
    db.add(bot)
    return workspace, bot


@router.get("", response_model=list[BotOut])
async def list_bots(db: DbDep, principal: OperatorDep) -> list[BotOut]:
    """The newest first."""
    rows = await db.execute(
        select(CliWorkspace, Bot)
        .join(Bot, Bot.workspace_id == CliWorkspace.id)
        .where(CliWorkspace.id.in_(_owned_workspaces(principal)))
        .order_by(CliWorkspace.created_at.desc(), CliWorkspace.id)
    )
    return await _out(db, [(workspace, bot) for workspace, bot in rows])


@router.post("", response_model=BotOut, status_code=status.HTTP_201_CREATED)
async def create_bot(body: BotCreate, db: DbDep, principal: OperatorDep) -> BotOut:
    await _validate_target(db, body.node_id, body.settings)
    await _validate_agent(db, principal, body.node_id, body.settings)
    fields = body.model_dump(include={"description", "icon", "color", "instructions", "node_id"})
    settings = body.settings.model_dump(mode="json")
    workspace, bot = await _add(db, principal, body.name, settings=settings, **fields)
    return await _saved(db, principal, workspace, bot, "create")


@router.get("/{bot_id}", response_model=BotPage)
async def get_bot(
    bot_id: uuid.UUID,
    db: DbDep,
    principal: OperatorDep,
    chat: Annotated[uuid.UUID | None, Query()] = None,
) -> BotPage:
    """The bot, the list of its chats, and `chat`, the open one."""
    found = await _owned(db, bot_id, principal)
    sessions = list(
        await db.scalars(
            select(CliSession)
            .where(CliSession.workspace_id == bot_id, ~in_a_group())
            .order_by(CliSession.updated_at.desc(), CliSession.id)
        )
    )
    agents = {
        a.cli_session_id: a
        for a in await db.scalars(
            select(AgentSession)
            .join(CliSession, CliSession.id == AgentSession.cli_session_id)
            .where(CliSession.workspace_id == bot_id)
        )
    }
    answering = set(
        await db.scalars(
            select(Task.cli_session_id)
            .join(CliSession, CliSession.id == Task.cli_session_id)
            .where(CliSession.workspace_id == bot_id, Task.status.in_(_UNFINISHED))
        )
    )
    status_of = {s.id: agents[s.id].status if s.id in agents else "idle" for s in sessions}
    opened = next((s for s in sessions if s.id == chat), None)
    if chat is not None and opened is None:
        raise HTTPException(404, "Chat not found")
    return BotPage(
        bot=(await _out(db, [found]))[0],
        chats=[
            BotChat(
                id=s.id,
                name=s.name,
                used_at=s.updated_at,
                working=s.id in answering or status_of[s.id] == "running",
                waiting=status_of[s.id] == "awaiting_approval",
            )
            for s in sessions
        ],
        chat=opened and _session_out(opened, await _tasks(db, opened.id), agents.get(opened.id)),
    )


@router.patch("/{bot_id}", response_model=BotOut)
async def change_bot(
    bot_id: uuid.UUID, body: BotPatch, db: DbDep, principal: OperatorDep
) -> BotOut:
    """Counts from the next message on, in open chats too."""
    workspace, bot = await _owned(db, bot_id, principal, change=True)
    fields = body.model_fields_set
    if {"settings", "node_id"} & fields:
        settings = body.settings or CliSettings.model_validate(bot.settings)
        node_id = body.node_id if "node_id" in fields else bot.node_id
        await _validate_target(db, node_id, settings)
        await _validate_agent(db, principal, node_id, settings)
        bot.settings, bot.node_id = settings.model_dump(mode="json"), node_id
    for field in {"description", "icon", "color", "instructions"} & fields:
        setattr(bot, field, getattr(body, field))
    if body.name is not None:
        await _name(db, workspace, body.name)
    return await _saved(db, principal, workspace, bot, "update")


@router.post("/{bot_id}/start", response_model=BotOut)
async def start_bot(bot_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> BotOut:
    workspace, bot = await _owned(db, bot_id, principal, change=True)
    bot.stopped = False
    return await _saved(db, principal, workspace, bot, "start")


@router.post("/{bot_id}/stop", response_model=BotOut)
async def stop_bot(bot_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> BotOut:
    """First no new message, then the end of what works with tools or waits for an
    approval. A plain answer that is being written comes to its end."""
    workspace, bot = await _owned(db, bot_id, principal, change=True)
    bot.stopped = True
    await _saved(db, principal, workspace, bot, "stop")
    working = await db.scalars(
        select(AgentSession.id)
        .join(CliSession, CliSession.id == AgentSession.cli_session_id)
        .where(CliSession.workspace_id == bot_id, AgentSession.status.in_(_AGENT_BUSY))
    )
    for agent_id in list(working):
        if (agent := await db.get(AgentSession, agent_id)) is not None:
            await agent_runtime.stop(db, agent, Actor.from_principal(principal))
    # a chat that rests can still have its browser open
    resting = await db.scalars(
        select(AgentSession)
        .join(CliSession, CliSession.id == AgentSession.cli_session_id)
        .where(CliSession.workspace_id == bot_id)
    )
    for agent in list(resting):
        await agent_runtime.close_browser(db, agent)
    await db.commit()
    workspace, bot = await _owned(db, bot_id, principal)
    return (await _out(db, [(workspace, bot)]))[0]


@router.post("/{bot_id}/duplicate", response_model=BotOut, status_code=status.HTTP_201_CREATED)
async def duplicate_bot(bot_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> BotOut:
    workspace, bot = await _owned(db, bot_id, principal)
    taken = set(
        await db.scalars(
            select(CliWorkspace.normalized_name).where(
                CliWorkspace.id.in_(_owned_workspaces(principal)), CliWorkspace.kind == _KIND
            )
        )
    )
    number = 1
    while True:
        ending = " copy" if number == 1 else f" copy {number}"
        name = workspace.name[: _NAME_CHARS - len(ending)].rstrip() + ending
        if _normalized(name, _KIND) not in taken:
            break
        number += 1
    model = {k: v for k, v in bot.settings.items() if k in _MODEL_FIELDS}
    copy = await _add(
        db,
        principal,
        name,
        description=bot.description,
        icon=bot.icon,
        color=bot.color,
        instructions=bot.instructions,
        settings=CliSettings.model_validate(model).model_dump(mode="json"),
        node_id=bot.node_id,  # the computer that runs the model
    )
    return await _saved(db, principal, *copy, "duplicate")


@router.delete("/{bot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bot(bot_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> None:
    """The bot and all its chats, those in groups too. None of them may be working. What it
    said in a group stays there."""
    # the chats before the bot, in the order in which a prompt locks them
    await db.execute(
        update(CliSession)
        .where(
            CliSession.workspace_id == bot_id,
            CliSession.workspace_id.in_(_owned_workspaces(principal)),
        )
        .values(updated_at=func.now())
        .execution_options(synchronize_session=False)
    )
    workspace, bot = await _owned(db, bot_id, principal, change=True)
    ids = await _chat_ids(db, bot_id)
    try:
        for session_id in ids:
            await _ensure_idle(db, session_id)
    except HTTPException:
        raise HTTPException(409, "This bot is working. Stop it first, or wait.") from None
    for session_id in ids:
        await _delete_agent(db, session_id)
    await _forget_tasks(db, ids)
    await db.execute(delete(BotGroupMember).where(BotGroupMember.bot_id == bot_id))
    await db.execute(delete(CliSession).where(CliSession.workspace_id == bot_id))
    await db.delete(bot)
    await db.flush()  # before its workspace, which the row points to
    await db.delete(workspace)
    await audit(
        db,
        action="bot.delete",
        **principal.audit_actor(),
        resource_type="bot",
        resource_id=str(bot_id),
        detail={"name": workspace.name, "chats": len(ids)},
    )
    await db.commit()
