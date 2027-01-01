"""The pictures that the user sends with a message (ADR-090).

Each is a file in the data folder of this controller, in a folder of the chat it was sent in,
and gone with that chat. The table `attachments` says whose it is.

In a prompt a picture is a mark, `<picture number>name</picture>`, so that everything which
builds, shortens or saves a prompt handles text only. `shown` puts the pictures in when the
prompt goes to a model.
"""

import asyncio
import base64
import re
import shutil
import uuid
from collections.abc import Iterable, Sequence
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.llm.pictures import BLIND
from app.llm.types import MAX_IMAGES_PER_REQUEST, ImagePart, Message, Role, TextPart
from app.models import Attachment
from app.schemas.attachments import MAX_PICTURES_BYTES

_MARK = re.compile(r"<picture ([0-9a-f-]{36})>([^\n]{1,120}?)</picture>")
_OLD = "(Lycosa: it isn't sent again, newer ones took its place. If you need it, ask for it.)"
_GONE = "(Lycosa: it isn't kept any more.)"


def mark(number: str, name: str) -> str:
    return f"<picture {number}>{name}</picture>"


def has_any(prompt: str) -> bool:
    return _MARK.search(prompt) is not None


def root() -> Path:
    return Path(get_settings().data_dir) / "message-pictures"


def _file(place_id: uuid.UUID, picture_id: uuid.UUID) -> Path:
    return root() / str(place_id) / str(picture_id)


def put(place_id: uuid.UUID, picture_id: uuid.UUID, picture: bytes) -> None:
    file = _file(place_id, picture_id)
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = file.with_suffix(".part")
    part.write_bytes(picture)
    part.replace(file)


def get(place_id: uuid.UUID, picture_id: uuid.UUID) -> str | None:
    """Base64. None: the file is gone."""
    try:
        return base64.b64encode(_file(place_id, picture_id).read_bytes()).decode()
    except OSError:
        return None


def drop(rows: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> None:
    """Each with the place it was sent in and its own number."""
    for place_id, picture_id in rows:
        _file(place_id, picture_id).unlink(missing_ok=True)


def forget(place_ids: Iterable[uuid.UUID]) -> None:
    for place_id in place_ids:
        shutil.rmtree(_file(place_id, place_id).parent, ignore_errors=True)


async def shown(
    db: AsyncSession, messages: Sequence[Message], owner_id: uuid.UUID | None, *, blind: bool
) -> list[Message]:
    """The messages as they go to a model: the newest pictures of the user behind their
    message, and a line for each that doesn't go along."""
    marked = {
        i: _MARK.findall(m.content)
        for i, m in enumerate(messages)
        if m.role == Role.USER and isinstance(m.content, str)
    }
    wanted = [uuid.UUID(number) for i in sorted(marked) for number, _ in marked[i]]
    if not wanted:
        return list(messages)
    going: dict[str, ImagePart] = {}
    rows = {}
    if not blind:
        room = MAX_IMAGES_PER_REQUEST - sum(len(m.images()) for m in messages)
        mine = Attachment.id.in_(wanted), Attachment.owner_id == owner_id
        rows = {
            row.id: row
            for row in await db.scalars(select(Attachment).where(*mine))
            if row.media_type is not None
        }
        left = MAX_PICTURES_BYTES
        for number in dict.fromkeys(reversed(wanted)):
            if (row := rows.get(number)) is None or len(going) >= room:
                continue
            left -= row.size or 0
            if left < 0:
                break
            data = await asyncio.to_thread(get, row.place_id, row.id)
            if data is None:
                del rows[number]
                continue
            part = ImagePart.model_validate({"media_type": row.media_type, "data": data})
            going[str(number)] = part
    return [
        _told(m, going, {str(n) for n in rows}, blind) if marked.get(i) else m
        for i, m in enumerate(messages)
    ]


def left_out(prompt: str) -> str:
    """For a way to a model that takes only text."""
    return _told(Message(role="user", content=prompt), {}, set(), True).text()


def _told(message: Message, going: dict[str, ImagePart], kept: set[str], blind: bool) -> Message:
    images: list[ImagePart] = []

    def line(found: re.Match[str]) -> str:
        number, name = found.groups()
        if number in going:
            images.append(going[number])
            return f"(Picture {len(images)} of this message: {name})"
        return f"{name} {BLIND if blind else _OLD if number in kept else _GONE}"

    text = _MARK.sub(line, str(message.content))
    content = [TextPart(text=text), *images] if images else text
    return message.model_copy(update={"content": content})
