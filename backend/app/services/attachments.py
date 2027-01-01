"""Long pasted texts of a message (ADR-088): where they are kept.

The message's own text has `[name]` where the user put one. How a model gets them:
`chat_history.pasted_part`.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attachment
from app.schemas.attachments import PastedText


@dataclass(frozen=True)
class Pasted:
    name: str
    text: str
    info: dict[str, Any]  # what the message keeps of it (AttachmentInfo)


def _pasted(row: Attachment) -> Pasted:
    info = {"id": str(row.id), "name": row.name, "chars": row.chars, "lines": row.lines}
    return Pasted(row.name, row.text, info)


async def keep(
    db: AsyncSession, principal: Any, place_id: uuid.UUID, given: Iterable[PastedText]
) -> list[Pasted]:
    rows = [
        Attachment(
            owner_type=principal.type,
            owner_id=principal.id,
            place_id=place_id,
            name=item.name,
            chars=len(item.text),
            lines=item.text.count("\n") + 1,
            text=item.text,
        )
        for item in given
    ]
    db.add_all(rows)
    await db.flush()
    return [_pasted(row) for row in rows]


async def find(db: AsyncSession, attachment_id: uuid.UUID, principal: Any) -> Attachment | None:
    return await db.scalar(
        select(Attachment).where(
            Attachment.id == attachment_id,
            Attachment.owner_type == principal.type,
            Attachment.owner_id == principal.id,
        )
    )


async def of(db: AsyncSession, messages: Iterable[Mapping[str, Any] | None]) -> dict[str, Pasted]:
    """By their number, those that these messages name and that are still there."""
    ids = {uuid.UUID(info["id"]) for m in messages for info in (m or {}).get("attachments") or []}
    if not ids:
        return {}
    rows = await db.scalars(select(Attachment).where(Attachment.id.in_(ids)))
    return {str(row.id): _pasted(row) for row in rows}


def named_in(message: Mapping[str, Any] | None, known: Mapping[str, Pasted]) -> list[Pasted]:
    infos = (message or {}).get("attachments") or []
    return [known[info["id"]] for info in infos if info["id"] in known]


async def drop(db: AsyncSession, message: Mapping[str, Any]) -> None:
    """Those of one message that isn't there any more."""
    ids = [uuid.UUID(info["id"]) for info in message.get("attachments") or []]
    await db.execute(
        delete(Attachment)
        .where(Attachment.id.in_(ids))
        .execution_options(synchronize_session=False)
    )


async def forget(db: AsyncSession, place_ids: Sequence[uuid.UUID]) -> None:
    await db.execute(
        delete(Attachment)
        .where(Attachment.place_id.in_(place_ids))
        .execution_options(synchronize_session=False)
    )


def infos(pasted: Sequence[Pasted]) -> dict[str, Any]:
    """For the payload of a message; nothing when it has none."""
    return {"attachments": [p.info for p in pasted]} if pasted else {}


def in_place(text: str, pasted: Sequence[Pasted]) -> str:
    """The message as it would be without attachments, for what isn't a model: an If block
    that looks for a word, or a web address that gets the text."""
    for item in pasted:
        mark = f"[{item.name}]"
        text = text.replace(mark, item.text, 1) if mark in text else f"{text}\n{item.text}"
    return text
