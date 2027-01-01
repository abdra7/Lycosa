"""Messages that wait while something works (ADR-089): the routes, and the sending of the
next one. It is sent by the controller, so it also goes when the app is closed."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import Text, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbDep, Principal
from app.api.v1 import bot_groups as groups
from app.api.v1 import cli
from app.api.v1.cli import OperatorDep
from app.db.session import get_runtime_sessionmaker
from app.models import BotGroup, BotGroupRun, CliSession, CliWorkspace, Task, User, WaitingMessage
from app.models.task import TaskStatus
from app.models.user import ROLE_ADMIN, ROLE_OPERATOR
from app.schemas.cli import CliSettings
from app.schemas.waiting import MAX_WAITING, WaitingIn, WaitingOut, WaitingTaken
from app.services import bot_groups, waiting
from app.services.chat_history import aware

logger = logging.getLogger("lycosa.waiting")
router = APIRouter(prefix="/waiting", tags=["waiting"])

_sending: dict[uuid.UUID, asyncio.Task[None]] = {}

FAILED = "The answer before it failed, so this wasn't sent."


async def _owned(db: AsyncSession, waiting_id: uuid.UUID, principal: Principal) -> WaitingMessage:
    row = await db.scalar(
        select(WaitingMessage)
        .where(
            WaitingMessage.id == waiting_id,
            WaitingMessage.owner_type == principal.type,
            WaitingMessage.owner_id == principal.id,
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "This message was sent already, or it is gone.")
    return row


@router.post("", response_model=WaitingOut, status_code=status.HTTP_202_ACCEPTED)
async def wait(body: WaitingIn, db: DbDep, principal: OperatorDep) -> WaitingOut:
    """It is sent when the work of this place is done. `steer`: an agent reads it before its
    next step. When nothing works any more it goes out at once."""
    if principal.type != "user":
        raise HTTPException(403, "Only a user's message can wait")
    steer = body.steer
    if body.group_id is not None:
        place = (await groups._owned(db, body.group_id, principal)).id
    else:
        assert body.session_id is not None
        session = await cli._locked_session(db, body.session_id, principal)
        place = session.id
        if session.archived:
            raise HTTPException(409, "Restore this session before sending a prompt.")
        await cli._not_a_block(db, place)
        await cli._only_its_group_writes(db, place)
        # a plain answer has no steps in which something could be read
        steer = steer and CliSettings.model_validate(session.settings).agent.mode != "chat"
    if await waiting.count(db, place) >= MAX_WAITING:
        raise HTTPException(409, f"{MAX_WAITING} messages wait here already.")
    row = await waiting.add(db, principal, place, body.text, body.attachments, steer=steer)
    out = WaitingOut.model_validate(row)
    await db.commit()
    if body.group_id is not None:
        bot_groups.changed(place)
    return out


@router.post("/{waiting_id}/send", response_model=WaitingOut, status_code=202)
async def send_now(waiting_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> WaitingOut:
    """After a Stop or a failure nothing starts by itself. This lets it go again."""
    row = await _owned(db, waiting_id, principal)
    # newer than the failure, or it would be held again
    row.held, row.problem, row.updated_at = False, None, datetime.now(UTC)
    await db.flush()
    await db.refresh(row)
    out = WaitingOut.model_validate(row)
    await db.commit()
    return out


@router.delete("/{waiting_id}", response_model=WaitingTaken)
async def take_out(waiting_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> WaitingTaken:
    """Deleted, and given back whole: to change it, it goes into the box again."""
    row = await _owned(db, waiting_id, principal)
    place = row.place_id
    text, given = await waiting.take(db, row)
    await db.commit()
    bot_groups.changed(place)
    return WaitingTaken(text=text, attachments=given)


# --- the next one -----------------------------------------------------------------------


async def look() -> None:
    """Begin what can be sent now. Called every second; nearly always nothing waits."""
    await _take_models()
    async with get_runtime_sessionmaker()() as db:
        ready = select(WaitingMessage.place_id).where(WaitingMessage.held.is_(False)).distinct()
        places = list(await db.scalars(ready))
    for place in places:
        if place not in _sending:
            task = asyncio.get_running_loop().create_task(_next(place))
            _sending[place] = task
            task.add_done_callback(lambda _, place=place: _sending.pop(place, None))


async def _take_models() -> None:
    """A model and mode for an agent that worked when the user chose them (ADR-092)."""
    async with get_runtime_sessionmaker()() as db:
        # one that was taken is JSON's null
        wanted = select(CliSession.id).where(
            CliSession.next_model.is_not(None), cast(CliSession.next_model, Text) != "null"
        )
        for session_id in list(await db.scalars(wanted)):
            session = await db.get(CliSession, session_id)
            place = await db.get(CliWorkspace, session.workspace_id) if session else None
            if session is None or place is None or await _works(db, session_id, False):
                continue
            owner = await _owner(db, place.owner_type, place.owner_id)
            if owner is None:
                session.next_model = None
            else:
                await cli._locked_session(db, session_id, owner)
                await cli.take_next_model(db, owner, session)
            await db.commit()


async def _owner(db: AsyncSession, kind: str, owner_id: uuid.UUID) -> Principal | None:
    """While this user may send messages."""
    owner = await db.get(User, owner_id) if kind == "user" else None
    if owner is None or not owner.is_active:
        return None
    if owner.role.name not in (ROLE_ADMIN, ROLE_OPERATOR):
        return None
    return Principal(type="user", id=owner.id, role=owner.role.name, email=owner.email)


async def settled() -> None:
    """Until all that is being sent has begun or ended (tests)."""
    while _sending:
        await asyncio.wait(set(_sending.values()))


async def _next(place: uuid.UUID) -> None:
    waiting_id = None
    try:
        async with get_runtime_sessionmaker()() as db:
            session = await db.get(CliSession, place)
            group = await db.get(BotGroup, place) if session is None else None
            if session is None and group is None:
                await waiting.forget(db, [place])
                await db.commit()
                return
            if await _works(db, place, group is not None):
                return
            row = await db.scalar(
                select(WaitingMessage)
                .where(WaitingMessage.place_id == place, WaitingMessage.held.is_(False))
                .order_by(WaitingMessage.created_at, WaitingMessage.id)
                .limit(1)
            )
            if row is None:
                return
            waiting_id = row.id
            if await _failed(db, place, group is not None, row):
                await waiting.hold(db, place, FAILED)
                await db.commit()
                return
            principal = await _owner(db, row.owner_type, row.owner_id)
            if principal is None:
                raise HTTPException(409, "Its user may not send messages any more.")
            message = await waiting.whole(db, row)
            tools = (
                session is not None
                and CliSettings.model_validate(session.settings).agent.mode != "chat"
            )
            await db.commit()
            if group is not None:
                await groups.say(
                    db, principal, place, message.text, pasted=message.pasted, waited=waiting_id
                )
                return
            if tools:
                await cli.start_agent_prompt(
                    db, principal, place, message.text, pasted=message.pasted, waited=waiting_id
                )
                return
        await cli.dispatch_prompt(
            principal, place, message.text, pasted=message.pasted, waited=waiting_id
        )
    except HTTPException as exc:
        await _keep(place, waiting_id, str(exc.detail))
    except Exception:
        logger.exception("a waiting message of %s couldn't be sent", place)
        await _keep(place, waiting_id, "Lycosa couldn't send this. Try it again.")


async def _keep(place: uuid.UUID, waiting_id: uuid.UUID | None, problem: str) -> None:
    """It stays, and says why. What only came too early waits on: something began meanwhile."""
    async with get_runtime_sessionmaker()() as db:
        group = await db.get(BotGroup, place) is not None
        if waiting_id is None or await _works(db, place, group):
            return
        row = await db.get(WaitingMessage, waiting_id)
        if row is not None:
            await waiting.hold(db, place, problem)
            await db.commit()
    bot_groups.changed(place)


async def _works(db: AsyncSession, place: uuid.UUID, group: bool) -> bool:
    if group:
        return await bot_groups.running_in(db, place) is not None
    try:
        await cli._ensure_idle(db, place)
    except HTTPException:
        return True
    return False


async def _failed(db: AsyncSession, place: uuid.UUID, group: bool, row: WaitingMessage) -> bool:
    """Did the work that it waited for fail? Then the next one would most likely too: an
    account without money, a computer that is off."""
    if group:
        run = await db.scalar(
            select(BotGroupRun)
            .where(BotGroupRun.group_id == place)
            .order_by(BotGroupRun.started_at.desc())
            .limit(1)
        )
        ended = run and run.status == "failed" and run.finished_at
    else:
        agent = await cli._agent_of(db, place)
        task = await db.scalar(
            select(Task)
            .where(Task.cli_session_id == place)
            .order_by(Task.queued_at.desc())
            .limit(1)
        )
        ended = agent and agent.status == "failed" and agent.updated_at
        if not ended:
            ended = task and task.status == TaskStatus.FAILED and task.finished_at
    # a row that was let go by hand after the failure goes out
    return bool(ended) and aware(ended) >= aware(row.updated_at)
