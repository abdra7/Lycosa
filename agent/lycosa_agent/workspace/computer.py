"""This computer itself: its programs, windows, sound, screen, mouse and keyboard (ADR-096).

Python can't be trusted with the many calls into Windows that this takes, so Lycosa's own
program does it: started with `--pc` it reads one request, does it, and answers. A wrong call
there doesn't compile. Only Windows for now; elsewhere, and without the program, there are no
such tools.
"""

import base64
import binascii
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

SECONDS = 40
MAX_ANSWER = 12 * 1024 * 1024
_SECRET = re.compile(r"TOKEN|SECRET|PASSWORD|API_?KEY|CREDENTIAL", re.I)


class ComputerError(Exception):
    code = "computer"


class Computer:
    def __init__(self, program: str) -> None:
        self.program = Path(program) if program else None

    def available(self) -> bool:
        return sys.platform == "win32" and self.program is not None and self.program.is_file()

    def show(self, process: int) -> None:
        """Bring the window of Lycosa's own browser to the front. Windows lets nothing that
        runs in the background do it alone."""
        self.act("show_program", {"process": process})

    def act(
        self, tool: str, arguments: dict[str, Any], own: Sequence[int] = ()
    ) -> tuple[Any, dict[str, Any] | None]:
        """(what it says, a picture of the screen or None). `own`: the browsers that Lycosa
        leads, so that none of them is taken for the user's."""
        asked = {"tool": tool, "arguments": arguments, **({"own": list(own)} if own else {})}
        request = json.dumps(asked, ensure_ascii=True)
        # a program that is opened gets this environment too
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith("LYCOSA") and not _SECRET.search(k)
        }
        quiet = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # Windows ends all that belongs to Lycosa when Lycosa ends. What is opened for the user
        # has to stay, so the helper leaves that job first, where it may
        alone = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)

        def run(flags: int) -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(
                [str(self.program), "--pc"],
                input=request.encode(),
                capture_output=True,
                timeout=SECONDS,
                env=env,
                check=False,
                creationflags=flags,
            )

        try:
            try:
                done = run(quiet | alone)
            except PermissionError:
                done = run(quiet)
        except subprocess.TimeoutExpired:
            raise ComputerError("This took too long, and was stopped") from None
        try:
            if len(done.stdout) > MAX_ANSWER:
                raise ValueError
            said = json.loads(done.stdout)
            error = said.get("error")
            value, picture = said.get("result"), said.get("picture")
        except (ValueError, AttributeError):
            raise ComputerError("Lycosa's helper for this computer gave no answer") from None
        if error:
            raise ComputerError(str(error)[:2000])
        return value, _checked(picture)


def _checked(picture: Any) -> dict[str, Any] | None:
    if not isinstance(picture, dict):
        return None
    try:
        base64.b64decode(str(picture["base64"]), validate=True)
        return {k: str(picture[k]) for k in ("media_type", "base64", "sha256")}
    except (KeyError, binascii.Error):
        return None
