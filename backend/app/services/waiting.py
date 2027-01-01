"""Messages that the user wrote while something worked (ADR-089).

They are for one place: a session, or a group of bots. One kind is sent when the work is
done, the other (`steer`) is read by the agent before its next step. What a place does with
them: `api/v1/waiting.py` sends the next one, `agent_runtime` and `bot_groups` read.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import WaitingMessage
from app.schemas.attachments import Given
from app.services import attachments
from app.services.attachments import Pasted


@dataclass(frozen=True)
class Waited:
    text: str
    pasted: list[Pasted]


async def add(
    db: AsyncSession,
    principal: Any,
    place_id: uuid.UUID,
    text: str,
    given: Iterable[Given],
    *,
    steer: bool,
) -> WaitingMessage:
    pasted = await attachments.keep(db, principal, place_id, given)
    now = datetime.now(UTC)
    row = WaitingMessage(
        owner_type=principal.type,
        owner_id=principal.id,
        place_id=place_id,
        text=text.strip(),
        steer=steer,
        held=False,
        created_at=now,  # their order: the database's own clock can be coarse
        updated_at=now,
        **attachments.infos(pasted),
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def count(db: AsyncSession, place_id: uuid.UUID) -> int:
    wanted = select(func.count()).where(WaitingMessage.place_id == place_id)
    return int(await db.scalar(wanted) or 0)


async def of(
    db: AsyncSession, place_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[WaitingMessage]]:
    found: dict[uuid.UUID, list[WaitingMessage]] = {}
    rows = await db.scalars(
        select(WaitingMessage)
        .where(WaitingMessage.place_id.in_(place_ids))
        .order_by(WaitingMessage.created_at, WaitingMessage.id)
    )
    for row in rows:
        found.setdefault(row.place_id, []).append(row)
    return found


async def whole(db: AsyncSession, row: WaitingMessage) -> Waited:
    message = {"attachments": row.attachments}
    return Waited(row.text, attachments.named_in(message, await attachments.of(db, [message])))


async def gone(db: AsyncSession, waiting_id: uuid.UUID) -> bool:
    """Take it out, in the transaction that saves what became of it. False: another one
    was faster."""
    done = await db.execute(
        delete(WaitingMessage)
        .where(WaitingMessage.id == waiting_id)
        .execution_options(synchronize_session=False)
    )
    return bool(getattr(done, "rowcount", 0))


async def read_now(db: AsyncSession, place_id: uuid.UUID) -> list[Waited]:
    """What the user wrote to an agent at work. The caller saves it in the conversation
    with the same commit, so that nothing is read twice or lost."""
    rows = await db.scalars(
        select(WaitingMessage)
        .where(
            WaitingMessage.place_id == place_id,
            WaitingMessage.steer.is_(True),
            WaitingMessage.held.is_(False),
        )
        .order_by(WaitingMessage.created_at, WaitingMessage.id)
    )
    return [await whole(db, row) for row in rows.all() if await gone(db, row.id)]


async def hold(db: AsyncSession, place_id: uuid.UUID, problem: str | None = None) -> None:
    """Nothing of it starts by itself any more: after Stop, or when something went wrong."""
    await db.execute(
        update(WaitingMessage)
        .where(WaitingMessage.place_id == place_id, WaitingMessage.held.is_(False))
        .values(held=True, steer=False, problem=problem)
        .execution_options(synchronize_session=False)
    )


async def take(db: AsyncSession, row: WaitingMessage) -> tuple[str, list[Given]]:
    """Out again, before anybody read it."""
    message = await whole(db, row)
    given = attachments.again(message.pasted)
    await attachments.drop(db, {"attachments": row.attachments})
    await db.delete(row)
    return message.text, given


async def forget(db: AsyncSession, place_ids: Sequence[uuid.UUID]) -> None:
    """These places are deleted: what waits for them goes, and the texts of all messages."""
    await attachments.forget(db, place_ids)
    await db.execute(
        delete(WaitingMessage)
        .where(WaitingMessage.place_id.in_(place_ids))
        .execution_options(synchronize_session=False)
    )
