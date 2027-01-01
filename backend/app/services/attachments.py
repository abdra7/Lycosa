"""What a message has beside its text, long pasted texts (ADR-088) and pictures (ADR-090):
where they are kept.

The message's own text has `[name]` where the user put a pasted text. How a model gets them:
`chat_history.pasted_part`.
"""

import base64
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attachment
from app.schemas.attachments import Given, PastedText, Picture, kind_of
from app.services import message_pictures


@dataclass(frozen=True)
class Pasted:
    name: str
    text: str
    info: dict[str, Any]  # what the message keeps of it (AttachmentInfo)
    place_id: uuid.UUID | None = None

    @property
    def picture(self) -> bool:
        return "media_type" in self.info


def _pasted(row: Attachment) -> Pasted:
    info = {"id": str(row.id), "name": row.name, "chars": row.chars, "lines": row.lines}
    if row.media_type is not None:
        info |= {"media_type": row.media_type, "size": row.size}
    return Pasted(row.name, row.text, info, row.place_id)


async def keep(
    db: AsyncSession, principal: Any, place_id: uuid.UUID, given: Iterable[Given]
) -> list[Pasted]:
    rows = []
    for item in given:
        row = Attachment(
            id=uuid.uuid4(),
            owner_type=principal.type,
            owner_id=principal.id,
            place_id=place_id,
            name=item.name,
            chars=0,
            lines=0,
            text="",
        )
        if isinstance(item, Picture):
            picture = base64.b64decode(item.data)
            row.media_type, row.size = kind_of(picture), len(picture)
            message_pictures.put(place_id, row.id, picture)
        else:
            row.text, row.chars = item.text, len(item.text)
            row.lines = item.text.count("\n") + 1
        rows.append(row)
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
    which = select(Attachment.place_id, Attachment.id).where(
        Attachment.id.in_(ids), Attachment.media_type.is_not(None)
    )
    places = [(place, number) for place, number in await db.execute(which)]
    await db.execute(
        delete(Attachment)
        .where(Attachment.id.in_(ids))
        .execution_options(synchronize_session=False)
    )
    message_pictures.drop(places)


async def forget(db: AsyncSession, place_ids: Sequence[uuid.UUID]) -> None:
    await db.execute(
        delete(Attachment)
        .where(Attachment.place_id.in_(place_ids))
        .execution_options(synchronize_session=False)
    )
    message_pictures.forget(place_ids)


def again(pasted: Iterable[Pasted]) -> list[Given]:
    """As they were sent, for a message that goes back into the box. Before `drop`."""
    given: list[Given] = []
    for item in pasted:
        if not item.picture:
            given.append(PastedText(name=item.name, text=item.text))
        elif item.place_id and (
            data := message_pictures.get(item.place_id, uuid.UUID(item.info["id"]))
        ):
            given.append(Picture(name=item.name, data=data))
    return given


def infos(pasted: Sequence[Pasted]) -> dict[str, Any]:
    """For the payload of a message; nothing when it has none."""
    return {"attachments": [p.info for p in pasted]} if pasted else {}


def in_place(text: str, pasted: Sequence[Pasted]) -> str:
    """The message as it would be without attachments, for what isn't a model: an If block
    that looks for a word, or a web address that gets the text. Of a picture they get nothing."""
    for item in pasted:
        if item.picture:
            continue
        mark = f"[{item.name}]"
        text = text.replace(mark, item.text, 1) if mark in text else f"{text}\n{item.text}"
    return text
