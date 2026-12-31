"""Several bots in one chat (ADR-087). A group is one shared transcript; each of its bots
answers in a chat of its own behind it, through the two places where every prompt of a bot
begins (cli.py). The run itself: services/bot_groups.py. A bot's question is answered on
the way of today, /agent/sessions/{id}/approvals and /questions. Groups are personal."""

import asyncio
import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_runtime import runtime as agent_runtime
from app.api.deps import DbDep, Principal
from app.api.v1.cli import (
    _AGENT_BUSY,
    _UNFINISHED,
    OperatorDep,
    _agent_of,
    _delete_agent,
    _forget_tasks,
    _owned_workspaces,
    dispatch_prompt,
    start_agent_prompt,
)
from app.db.session import get_runtime_sessionmaker
from app.llm.accounts import Actor
from app.models import (
    Bot,
    BotGroup,
    BotGroupMember,
    BotGroupMessage,
    BotGroupRun,
    CliSession,
    Task,
    TaskStatus,
)
from app.models.agent_session import AgentEvent, AgentSession
from app.schemas.bot_groups import (
    GroupCreate,
    GroupMessageIn,
    GroupMessageOut,
    GroupOut,
    GroupPage,
    GroupPatch,
    GroupQuestion,
    GroupRunOut,
    MemberOut,
    Participant,
)
from app.schemas.cli import CliSettings
from app.services import bot_groups, group_turns
from app.services.audit import audit
from app.services.bot_groups import ACTIVE, Answer, GroupTurn, TurnFailed
from app.services.orchestrator import stop_task

router = APIRouter(prefix="/bots/groups", tags=["bot groups"])
POLL_SECONDS = 0.5
PAGE = 100
_BUSY = "The bots are still answering. Wait for them, or press Stop."


# --- the group ------------------------------------------------------------------------


async def _owned(
    db: AsyncSession, group_id: uuid.UUID, principal: Principal, *, change: bool = False
) -> BotGroup:
    """`change` locks the group: one message, or one change, at a time."""
    mine = (
        BotGroup.id == group_id,
        BotGroup.owner_type == principal.type,
        BotGroup.owner_id == principal.id,
    )
    if change:
        await db.execute(
            update(BotGroup)
            .where(*mine)
            .values(updated_at=func.now())
            .execution_options(synchronize_session=False)
        )
    group = await db.scalar(select(BotGroup).where(*mine).execution_options(populate_existing=True))
    if group is None:
        raise HTTPException(404, "Group not found")
    return group


async def _idle(db: AsyncSession, group_id: uuid.UUID) -> None:
    if await bot_groups.running_in(db, group_id) is not None:
        raise HTTPException(409, _BUSY)


def _state(bot: Bot, run: BotGroupRun | None) -> str:
    if run is not None and run.status in ACTIVE:
        me = str(bot.workspace_id)
        if any(t["bot_id"] == me and t["status"] == "running" for t in run.turns):
            return "waiting" if run.status == "waiting" else "working"
        following = next((t for t in run.turns if t["status"] == "waiting"), None)
        if following is not None and following["bot_id"] == me:
            return "next"
    return "stopped" if bot.stopped else "running"


async def _out(db: AsyncSession, groups: Sequence[BotGroup]) -> list[GroupOut]:
    ids = [g.id for g in groups]
    newest = (
        select(BotGroupRun.group_id, func.max(BotGroupRun.message_id).label("message_id"))
        .where(BotGroupRun.group_id.in_(ids))
        .group_by(BotGroupRun.group_id)
        .subquery()
    )
    runs = {
        run.group_id: run
        for run in await db.scalars(
            select(BotGroupRun).join(
                newest,
                (newest.c.group_id == BotGroupRun.group_id)
                & (newest.c.message_id == BotGroupRun.message_id),
            )
        )
    }
    rows: dict[uuid.UUID, list[bot_groups.Row]] = {i: [] for i in ids}
    for row in await bot_groups.rows_of(db, ids):
        rows[row[0].group_id].append(row)
    return [
        GroupOut(
            id=group.id,
            name=group.name,
            routing_mode=group.routing_mode,
            max_hops=group.max_hops,
            may_ask_each_other=group.may_ask_each_other,
            share_folder_content=group.share_folder_content,
            members=[
                MemberOut(
                    bot_id=member.bot_id,
                    name=workspace.name,
                    description=bot.description,
                    icon=bot.icon,
                    color=bot.color,
                    words=member.words or [],
                    sums_up=member.sums_up,
                    state=_state(bot, runs.get(group.id)),
                )
                for member, workspace, bot in rows[group.id]
            ],
            run=GroupRunOut.model_validate(runs[group.id]) if group.id in runs else None,
            created_at=group.created_at,
            updated_at=group.updated_at,
        )
        for group in groups
    ]


async def _question(db: AsyncSession, run: GroupRunOut | None, group_id: uuid.UUID) -> Any:
    """What the bot whose turn it is waits for, if it does."""
    turn = next((t for t in run.turns if t.status == "running"), None) if run else None
    if run is None or run.status not in ACTIVE or turn is None:
        return None
    agent = await db.scalar(
        select(AgentSession)
        .join(BotGroupMember, BotGroupMember.session_id == AgentSession.cli_session_id)
        .where(BotGroupMember.group_id == group_id, BotGroupMember.bot_id == turn.bot_id)
    )
    if agent is None or agent.status != "awaiting_approval":
        return None
    event = await db.scalar(
        select(AgentEvent)
        .where(
            AgentEvent.session_id == agent.id,
            AgentEvent.kind.in_(("approval_requested", "question")),
        )
        .order_by(AgentEvent.seq.desc())
        .limit(1)
    )
    if event is None:
        return None
    return GroupQuestion(
        bot_id=turn.bot_id,
        session_id=agent.id,
        folder=agent.workspace,
        event={
            "seq": event.seq,
            "kind": event.kind,
            "payload": event.payload,
            "created_at": event.created_at,
        },
    )


async def _page(
    db: AsyncSession, group: BotGroup, after: int | None = None, before: int | None = None
) -> GroupPage:
    out = (await _out(db, [group]))[0]
    wanted = select(BotGroupMessage).where(BotGroupMessage.group_id == group.id)
    if after is not None:
        order = wanted.where(BotGroupMessage.message_id > after).order_by(
            BotGroupMessage.message_id
        )
        messages = list(await db.scalars(order.limit(PAGE * 5)))
    else:
        if before is not None:
            wanted = wanted.where(BotGroupMessage.message_id < before)
        order = wanted.order_by(BotGroupMessage.message_id.desc()).limit(PAGE)
        messages = list(await db.scalars(order))[::-1]
    return GroupPage(
        group=out,
        messages=[GroupMessageOut.model_validate(m) for m in messages],
        older=bool(messages) and messages[0].message_id > 1 and after is None,
        question=await _question(db, out.run, group.id),
    )


async def _drop_chats(db: AsyncSession, session_ids: list[uuid.UUID]) -> None:
    for session_id in session_ids:
        await _delete_agent(db, session_id)
    await _forget_tasks(db, session_ids)
    gone = BotGroupMember.session_id.in_(session_ids)
    await db.execute(delete(BotGroupMember).where(gone))
    await db.execute(delete(CliSession).where(CliSession.id.in_(session_ids)))


async def _seat(
    db: AsyncSession, principal: Principal, group: BotGroup, participants: list[Participant]
) -> None:
    """These bots, in this order. A new one gets a chat of its own behind the group; the
    chat of one that leaves goes."""
    ids = [p.bot_id for p in participants]
    bots = {
        bot.workspace_id: bot
        for bot in await db.scalars(
            select(Bot).where(
                Bot.workspace_id.in_(ids), Bot.workspace_id.in_(_owned_workspaces(principal))
            )
        )
    }
    if len(bots) != len(ids):
        raise HTTPException(422, "One of these bots doesn't exist any more.")
    seated = {
        m.bot_id: m
        for m in await db.scalars(select(BotGroupMember).where(BotGroupMember.group_id == group.id))
    }
    await _drop_chats(db, [m.session_id for i, m in seated.items() if i not in bots])
    for place, wanted in enumerate(participants):
        member = seated.get(wanted.bot_id)
        if member is None:
            bot = bots[wanted.bot_id]
            session = CliSession(
                workspace_id=wanted.bot_id,
                name=group.name,
                node_id=bot.node_id,
                settings=bot.settings,
            )
            db.add(session)
            await db.flush()
            member = BotGroupMember(group_id=group.id, bot_id=wanted.bot_id, session_id=session.id)
            db.add(member)
        member.place, member.words, member.sums_up = place, wanted.words, wanted.sums_up
    await db.flush()


async def _saved(db: AsyncSession, principal: Principal, group: BotGroup, what: str) -> GroupPage:
    await audit(
        db,
        action=f"bot_group.{what}",
        **principal.audit_actor(),
        resource_type="bot_group",
        resource_id=str(group.id),
    )
    await db.commit()
    bot_groups.changed(group.id)
    return await _page(db, await _owned(db, group.id, principal))


@router.get("", response_model=list[GroupOut])
async def list_groups(db: DbDep, principal: OperatorDep) -> list[GroupOut]:
    """The one that was used last comes first."""
    groups = await db.scalars(
        select(BotGroup)
        .where(BotGroup.owner_type == principal.type, BotGroup.owner_id == principal.id)
        .order_by(BotGroup.updated_at.desc(), BotGroup.id)
    )
    return await _out(db, list(groups))


@router.post("", response_model=GroupPage, status_code=status.HTTP_201_CREATED)
async def create_group(body: GroupCreate, db: DbDep, principal: OperatorDep) -> GroupPage:
    fields = body.model_dump(exclude={"participants"})
    group = BotGroup(owner_type=principal.type, owner_id=principal.id, **fields)
    db.add(group)
    await db.flush()
    await _seat(db, principal, group, body.participants)
    return await _saved(db, principal, group, "create")


@router.get("/{group_id}", response_model=GroupPage)
async def get_group(
    group_id: uuid.UUID,
    db: DbDep,
    principal: OperatorDep,
    after: Annotated[int | None, Query(ge=0)] = None,
    before: Annotated[int | None, Query(ge=1)] = None,
) -> GroupPage:
    """The newest messages, those `after` a number, or the ones `before` one."""
    return await _page(db, await _owned(db, group_id, principal), after, before)


@router.patch("/{group_id}", response_model=GroupPage)
async def change_group(
    group_id: uuid.UUID, body: GroupPatch, db: DbDep, principal: OperatorDep
) -> GroupPage:
    """Counts from the next message on; the switches from the next turn on."""
    group = await _owned(db, group_id, principal, change=True)
    if body.participants is not None:
        await _idle(db, group_id)
        await _seat(db, principal, group, body.participants)
    for field in body.model_fields_set - {"participants"}:
        setattr(group, field, getattr(body, field))
    return await _saved(db, principal, group, "update")


@router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_group(group_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> None:
    """The group with all that was said in it, and its bots' chats behind it. The bots
    stay, and so do files that they made."""
    group = await _owned(db, group_id, principal, change=True)
    await _idle(db, group_id)
    chats = select(BotGroupMember.session_id).where(BotGroupMember.group_id == group_id)
    await _drop_chats(db, list(await db.scalars(chats)))
    await db.execute(delete(BotGroupMessage).where(BotGroupMessage.group_id == group_id))
    await db.execute(delete(BotGroupRun).where(BotGroupRun.group_id == group_id))
    await db.delete(group)
    await audit(
        db,
        action="bot_group.delete",
        **principal.audit_actor(),
        resource_type="bot_group",
        resource_id=str(group_id),
        detail={"name": group.name},
    )
    await db.commit()


# --- a message, and its answers -------------------------------------------------------


@router.post("/{group_id}/messages", response_model=GroupPage, status_code=202)
async def send_message(
    group_id: uuid.UUID, body: GroupMessageIn, db: DbDep, principal: OperatorDep
) -> GroupPage:
    """Saves the message and answers at once; the bots work in the background."""
    group = await _owned(db, group_id, principal, change=True)
    await _idle(db, group_id)
    rows = await bot_groups.rows_of(db, [group_id])
    members = bot_groups.as_members(rows)
    text = body.text.strip()
    choice = group_turns.who_answers(text, members, group.routing_mode)
    message = await bot_groups.add_message(db, group_id, "user", text)
    number = message.message_id
    for note in _why_silent(choice, rows, group):
        await bot_groups.add_message(db, group_id, "note", note)
    if choice.turns:
        await audit(
            db,
            action="bot_group.run.start",
            **principal.audit_actor(),
            resource_type="bot_group",
            resource_id=str(group_id),
        )

        async def ask(run_id: uuid.UUID, bot_id: uuid.UUID, why: group_turns.Why) -> Answer:
            return await _ask(principal, GroupTurn(run_id, group_id, bot_id, why), text)

        await bot_groups.start(db, group, message, rows, choice.turns, ask)
    else:
        await db.commit()
        bot_groups.changed(group_id)
    return await _page(db, await _owned(db, group_id, principal), after=number - 1)


def _why_silent(
    choice: group_turns.Choice, rows: Sequence[bot_groups.Row], group: BotGroup
) -> list[str]:
    """What the chat says about bots that don't answer."""
    notes = []
    if choice.left_out:
        names = [workspace.name for m, workspace, _ in rows if m.bot_id in choice.left_out]
        one = len(names) == 1
        notes.append(
            f"{' and '.join(names)} {'is' if one else 'are'} switched off, so "
            f"{'it doesn’t' if one else 'they don’t'} answer. You can start "
            f"{'it' if one else 'them'} under My Bots."
        )
    elif not rows:
        notes.append("No bot is in this group any more. Add one to get an answer.")
    elif not choice.turns:
        notes.append(
            "Nobody answers: in this group only the bots that you name with @ do. You can change "
            "that in Group Settings."
        )
    return notes


async def _ask(principal: Principal, turn: GroupTurn, prompt: str) -> Answer:
    """One bot's turn, from its prompt to its last answer, through as many questions to the
    user as it has."""
    async with get_runtime_sessionmaker()() as db:
        member = await db.get(BotGroupMember, (turn.group_id, turn.bot_id))
        bot = await db.get(Bot, turn.bot_id)
        if member is None or bot is None:
            raise TurnFailed("it isn't in this group any more.")
        session_id = member.session_id
        tools = CliSettings.model_validate(bot.settings).agent.mode != "chat"
        try:
            if tools:
                known = await _agent_of(db, session_id)
                begins = known.next_seq if known is not None else 1
                await db.commit()
                _, agent = await start_agent_prompt(db, principal, session_id, prompt, group=turn)
                agent_id = agent.id
        except HTTPException as exc:
            raise TurnFailed(str(exc.detail)) from None
    if not tools:
        try:
            task = await dispatch_prompt(principal, session_id, prompt, group=turn)
        except HTTPException as exc:
            raise TurnFailed(str(exc.detail)) from None
        if task.status != TaskStatus.SUCCEEDED:
            raise TurnFailed(task.error or "its model gave no answer.")
        return Answer(
            text=str((task.result or {}).get("output") or ""),
            did={"documents": len(turn.documents)} if turn.documents else {},
            from_folder=turn.heard_folder,
        )
    waiting = False
    while True:
        await asyncio.sleep(POLL_SECONDS)
        async with get_runtime_sessionmaker()() as db:
            agent_now = await db.get(AgentSession, agent_id)
            if agent_now is None:
                raise TurnFailed("it was deleted.")
            asks = agent_now.status == "awaiting_approval"
            if agent_now.status in _AGENT_BUSY:
                if asks != waiting:
                    waiting = asks
                    await bot_groups.set_waiting(turn.run_id, turn.group_id, waiting)
                continue
            if agent_now.status != "idle":
                raise TurnFailed(agent_now.last_error or "it was stopped.")
            return await _answer_of(db, agent_now, begins, turn)


async def _answer_of(db: AsyncSession, agent: AgentSession, begins: int, turn: GroupTurn) -> Answer:
    events = list(
        await db.scalars(
            select(AgentEvent)
            .where(AgentEvent.session_id == agent.id, AgentEvent.seq >= begins)
            .order_by(AgentEvent.seq)
        )
    )
    said = [str(e.payload.get("text") or "") for e in events if e.kind == "assistant"]
    member = await db.get(BotGroupMember, (turn.group_id, turn.bot_id))
    knows = member is not None and member.knows_folder
    return Answer(
        text=said[-1] if said else "",
        did=bot_groups.what_it_did(events),
        steps={
            "session_id": str(agent.id),
            "after": begins - 1,
            "until": events[-1].seq if events else begins - 1,
        },
        from_folder=knows or await bot_groups.reached_the_folder(db, agent.id),
    )


@router.post("/{group_id}/stop", response_model=GroupPage)
async def stop_group(group_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> GroupPage:
    """End everything the group does: first its run, so that no turn slips through, then
    the bot at work, with an open question of it."""
    await _owned(db, group_id, principal)
    run_id = await bot_groups.running_in(db, group_id)
    if run_id is not None and await bot_groups.stop(db, run_id, group_id):
        chats = select(BotGroupMember.session_id).where(BotGroupMember.group_id == group_id)
        for session_id in list(await db.scalars(chats)):
            writing = select(Task.id).where(
                Task.cli_session_id == session_id, Task.status.in_(_UNFINISHED)
            )
            for task_id in list(await db.scalars(writing)):
                await stop_task(db, task_id, principal.id if principal.type == "user" else None)
            agent = await _agent_of(db, session_id)
            if agent is not None and agent.status in _AGENT_BUSY:
                await agent_runtime.stop(db, agent, Actor.from_principal(principal))
        await bot_groups.let_go(run_id)
        await audit(
            db,
            action="bot_group.stop",
            **principal.audit_actor(),
            resource_type="bot_group",
            resource_id=str(group_id),
        )
        await db.commit()
        bot_groups.changed(group_id)
    return await _page(db, await _owned(db, group_id, principal))
