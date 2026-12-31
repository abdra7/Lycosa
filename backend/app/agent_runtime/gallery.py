"""The pictures that the user sees in the chat (ADR-086): what the agent's model saw, and
the part of a page that a question is about (ADR-082).

They stay with their chat, as text does: one file each in the data folder of this
controller, in a folder of its session, and gone when the chat is deleted. Nothing of them
is in the database or a log. A picture has a random name, only the owner of its session
gets it, and neither name is ever a path that somebody else chose.
"""

import base64
import binascii
import logging
import re
import shutil
import time
import uuid
from pathlib import Path

from app.core.config import get_settings

PER_SESSION = 300
MAX_BYTES = 2 * 1024 * 1024 * 1024  # of all chats together; the oldest make room

logger = logging.getLogger("lycosa.pictures")
_NAME = re.compile(r"[0-9a-f]{48}")  # when it was taken, then 32 random digits
# a full or broken disk never stops an agent: then the newest are only here
_unsaved: dict[tuple[uuid.UUID, str], str] = {}


def root() -> Path:
    return Path(get_settings().data_dir) / "pictures"


def _folder(session_id: uuid.UUID) -> Path:
    return root() / str(session_id)


def keep(session_id: uuid.UUID, picture: str) -> str:
    """The name under which the app gets this picture (PNG, base64)."""
    name = f"{time.time_ns():016x}{uuid.uuid4().hex}"
    try:
        folder = _folder(session_id)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        part = folder / f"{name}.part"
        part.write_bytes(base64.b64decode(picture))
        part.replace(folder / f"{name}.png")
        _make_room(session_id)
    except (OSError, binascii.Error) as exc:
        logger.warning("a picture of a web page was not saved: %s", exc)
        _unsaved[session_id, name] = picture
        while len(_unsaved) > 20:
            del _unsaved[next(iter(_unsaved))]
    return name


def _make_room(session_id: uuid.UUID) -> None:
    for old in names(session_id)[:-PER_SESSION]:
        (_folder(session_id) / f"{old}.png").unlink(missing_ok=True)
    files = sorted((f.name, f.stat().st_size, f) for f in root().glob("*/*.png"))
    total = sum(size for _, size, _ in files)
    for _, size, file in files[:-1]:
        if total <= MAX_BYTES:
            return
        file.unlink(missing_ok=True)
        total -= size


def names(session_id: uuid.UUID) -> list[str]:
    """The oldest first."""
    saved = [f.stem for f in _folder(session_id).glob("*.png") if _NAME.fullmatch(f.stem)]
    return sorted(saved + [name for owner, name in _unsaved if owner == session_id])


def get(session_id: uuid.UUID, name: str) -> str | None:
    if not _NAME.fullmatch(name):
        return None
    try:
        return base64.b64encode((_folder(session_id) / f"{name}.png").read_bytes()).decode()
    except OSError:
        return _unsaved.get((session_id, name))


def forget(session_id: uuid.UUID) -> None:
    """Its chat was deleted."""
    shutil.rmtree(_folder(session_id), ignore_errors=True)
    for owner, name in list(_unsaved):
        if owner == session_id:
            del _unsaved[owner, name]
