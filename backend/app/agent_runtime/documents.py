"""Word, Excel and PDF files for an agent (ADR-077).

The agent's `read_document` gives the file as it is, and its text is made here with
the reader of the knowledge base: the only one, and the one that has its packages.
It runs in a process of its own, with a time limit and without Lycosa's settings,
because the file can come from anywhere. The text is kept in memory for the next
part, never on the disk.
"""

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import app

TOOL = "read_document"
SECONDS = 60.0
AT_ONCE = 2
PART_CHARS = 17_000  # as JSON: a model gets 20,000 of an answer (runtime.py)
KEPT_FILES, KEPT_CHARS = 8, 20_000_000
# what a program needs on each system; Lycosa's own settings and keys are not among it
_ENV = (
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
    "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL", "LD_LIBRARY_PATH",
)  # fmt: skip


class NotRead(Exception):
    """Why there is no text, in a sentence for the model."""


@dataclass
class _Document:
    parts: list[str]
    note: str | None


_kept: OrderedDict[str, _Document] = OrderedDict()
_running: dict[uuid.UUID, set[subprocess.Popen[bytes]]] = {}
_places = threading.BoundedSemaphore(AT_ONCE)


def _command(name: str) -> list[str]:
    return [sys.executable, "-m", "app.services.knowledge.reader", name]


def _read(session_id: uuid.UUID, name: str, data: bytes) -> _Document:
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV or k.startswith("PYTHON")}
    with _places:
        process = subprocess.Popen(
            _command(name),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=Path(app.__file__).parent.parent,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _running.setdefault(session_id, set()).add(process)
        try:
            out, _ = process.communicate(data, timeout=SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise NotRead(
                f"{name} took too long to read ({SECONDS:.0f} seconds). Nothing of it was read"
            ) from None
        finally:
            _running[session_id].discard(process)
            if not _running[session_id]:
                _running.pop(session_id)
    try:
        found = json.loads(out)
    except ValueError:  # ended by Stop, or it broke
        raise NotRead(f"The reading of {name} was ended. Nothing of it was read") from None
    if "error" in found:
        raise NotRead(str(found["error"]))
    return _Document(_parts(str(found["text"])), found.get("note"))


def stop(session_id: uuid.UUID) -> None:
    for process in list(_running.get(session_id, ())):
        with contextlib.suppress(OSError):
            process.kill()


def _size(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False))


def _parts(text: str) -> list[str]:
    """Cut between paragraphs; one that is too long, at a line, a word or anywhere."""
    parts: list[str] = []
    now: list[str] = []
    used = 0
    for block in text.split("\n\n"):
        while len(block) > PART_CHARS or _size(block) > PART_CHARS:
            most = PART_CHARS  # and less where JSON writes one character as two
            while _size(block[:most]) > PART_CHARS:
                most = most * 9 // 10
            cut = max(block.rfind("\n", 1, most), block.rfind(" ", 1, most))
            cut = cut if cut > most // 2 else most
            if now:
                parts.append("\n\n".join(now))
                now, used = [], 0
            parts.append(block[:cut])
            block = block[cut:]
        size = _size(block)
        if now and used + size + 4 > PART_CHARS:
            parts.append("\n\n".join(now))
            now, used = [], 0
        now.append(block)
        used += size + 4
    return [*parts, "\n\n".join(now)]


def _keep(key: str, document: _Document) -> None:
    _kept[key] = document
    _kept.move_to_end(key)
    while len(_kept) > 1 and (
        len(_kept) > KEPT_FILES or sum(len(p) for d in _kept.values() for p in d.parts) > KEPT_CHARS
    ):
        _kept.popitem(last=False)


async def answer(session_id: uuid.UUID, result: dict[str, Any], part: Any) -> dict[str, Any]:
    """The agent's answer, with one part of the text in the place of the file."""
    if result.get("status") != "succeeded":
        return result
    given = result.get("result") if isinstance(result.get("result"), dict) else {}
    path = str(given.get("path") or "the file")
    name = path.rsplit("/", 1)[-1][:200]
    try:
        try:
            data = base64.b64decode(given["base64"], validate=True)
        except (KeyError, TypeError, ValueError, binascii.Error):
            raise NotRead(f"This computer's agent didn't send {name}") from None
        key = hashlib.sha256(name.lower().encode() + b"\0" + data).hexdigest()
        document = _kept.get(key)
        if document is None:
            document = await asyncio.to_thread(_read, session_id, name, data)
        _keep(key, document)
        number = part if isinstance(part, int) else 1
        count = len(document.parts)
        if not 1 <= number <= count:
            raise NotRead(f"{name} has {count} part{'' if count == 1 else 's'}, no part {number}")
    except NotRead as exc:
        return {**result, "status": "failed", "result": None, "error": str(exc)}
    value = {"path": path, "text": document.parts[number - 1], "part": number, "parts": count}
    if number < count:
        value["next"] = number + 1
    if document.note:
        value["note"] = document.note
    return {**result, "result": value}
