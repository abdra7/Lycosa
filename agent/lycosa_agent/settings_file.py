"""The settings `lycosa-agent run` remembers, so a restart needs no retyping.

Only what was given as command line flags is saved, and only after the
controller accepted this computer. The file holds the node key, so it is
readable by this user alone. Environment variables win over it.
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from lycosa_agent.netcheck import Problem

PATH_VARIABLE = "LYCOSA_SETTINGS_FILE"
SECRETS = {"api_key"}


def settings_path() -> Path | None:
    """Where settings are saved; None when saving is turned off."""
    chosen = os.environ.get(PATH_VARIABLE)
    if chosen is None:
        return Path.home() / ".lycosa-agent" / "settings.json"
    return None if chosen.strip().lower() in ("", "none", "off") else Path(chosen)


def load() -> dict[str, Any]:
    path = settings_path()
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        reason = "it isn't valid JSON" if isinstance(exc, ValueError) else exc.strerror
        raise _unreadable(path, str(reason)) from None
    if not isinstance(data, dict):
        raise _unreadable(path, "it doesn't hold a list of settings")
    return data


def _unreadable(path: Path, reason: str) -> Problem:
    return Problem(
        "bad_settings",
        f"The saved settings in {path} can't be read: {reason}.",
        "Correct the file, or delete it and give the settings again.",
    )


def save(values: dict[str, Any]) -> Path | None:
    """Merge `values` into the saved settings; the file, or None if off."""
    path = settings_path()
    if path is None or not values:
        return None
    merged = {**load(), **values}
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=".settings-", dir=path.parent)  # 0600 on POSIX
    temporary = Path(name)
    try:
        os.close(handle)
        _only_this_user(temporary)  # before the key is in it
        temporary.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _only_this_user(path: Path) -> None:
    if os.name != "nt":
        path.chmod(0o600)
        return
    system = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
    options: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": 20,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }
    try:
        # the account's SID: names can be localized or hold special characters
        who = subprocess.run([str(system / "whoami.exe"), "/user", "/fo", "csv", "/nh"], **options)
        sid = next(csv.reader([who.stdout.strip()]))[1]
        # Windows can give a new file entries of its own, for SYSTEM and the
        # administrators; without the reset only inherited ones would go
        for change in (["/reset"], ["/inheritance:r", "/grant:r", f"*{sid}:F"]):
            done = subprocess.run([str(system / "icacls.exe"), str(path), *change], **options)
            if done.returncode != 0:
                raise OSError("icacls refused")
    except (OSError, subprocess.SubprocessError, StopIteration, IndexError) as exc:
        raise OSError("the file's permissions couldn't be limited to this user") from exc


def describe() -> str:
    """The saved settings for a person to read; a key is never shown."""
    path = settings_path()
    if path is None:
        return "Saving settings is turned off (LYCOSA_SETTINGS_FILE)."
    values = load()
    if not values:
        return f"Nothing is saved yet. Settings go to {path}"
    lines = [f"Saved in {path}:"]
    for key, value in sorted(values.items()):
        shown = _hidden(value) if key in SECRETS else json.dumps(_without_keys(value))
        lines.append(f"  {key} = {shown}")
    return "\n".join(lines)


def _hidden(value: Any) -> str:
    return f"saved, {len(str(value))} characters"


def _without_keys(value: Any) -> Any:
    """A model program's key is as secret as the node key."""
    if isinstance(value, list):
        return [_without_keys(v) for v in value]
    if isinstance(value, dict):
        return {k: _hidden(v) if k == "key" and v else _without_keys(v) for k, v in value.items()}
    return value
