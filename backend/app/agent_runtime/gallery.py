"""The pictures that the user sees in the chat (ADR-084): what the agent's model saw, and
the part of a page that a question is about (ADR-082).

They are in this process's memory and nowhere else, like the model's own (looks.py): not in
the database, a log or on a disk. Each session keeps its newest ones, so an old picture and
one from before a restart is only its line. A picture has a random name, and only the owner
of its session gets it.
"""

import uuid

PER_SESSION = 20
MAX_CHARS = 200 * 1024 * 1024  # of all sessions together, as base64

_kept: dict[tuple[uuid.UUID, str], str] = {}  # the oldest first


def keep(session_id: uuid.UUID, picture: str) -> str:
    """The name under which the app gets this picture (PNG, base64)."""
    name = uuid.uuid4().hex
    _kept[session_id, name] = picture
    mine = names(session_id)
    for old in mine[:-PER_SESSION]:
        del _kept[session_id, old]
    while sum(map(len, _kept.values())) > MAX_CHARS and len(_kept) > 1:
        del _kept[next(iter(_kept))]
    return name


def names(session_id: uuid.UUID) -> list[str]:
    return [name for owner, name in _kept if owner == session_id]


def get(session_id: uuid.UUID, name: str) -> str | None:
    return _kept.get((session_id, name))


def forget(session_id: uuid.UUID) -> None:
    for name in names(session_id):
        del _kept[session_id, name]
