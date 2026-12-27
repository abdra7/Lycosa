"""Terminal commands like Claude Code's Bash tool (ADR-049).

A command string runs in a real shell (Git Bash on Windows, PowerShell when
Git Bash is missing; bash or sh elsewhere), so pipes, `&&` and redirects
work. The working directory persists between commands, but only inside the
workspace: the controller passes it in, the shell reports where it ended up,
and a directory outside the workspace resets to the root. Environment
changes do not persist.

Boundaries:
- A minimal environment: no Lycosa tokens, no API keys, nothing secret-like.
- stdin closed; stdout and stderr merged; output bounded, keeping the end.
- Foreground timeout: 2 min by default, 10 min max. Background: 30 min by
  default, 2 h max.
- On timeout, Stop or cancel, the whole process tree is killed.
- The controller signs every command (tools.py checks the signature).

This is not a sandbox: an approved command runs with the account's
permissions. The controller decides what may run (read-only set, the user's
allow rules, or the user's explicit yes).
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Any

DEFAULT_TIMEOUT_MS = 120_000
MAX_TIMEOUT_MS = 600_000
BACKGROUND_DEFAULT_MS = 1_800_000
BACKGROUND_MAX_MS = 7_200_000
MAX_OUTPUT_CHARS = 30_000
_KEEP_BYTES = MAX_OUTPUT_CHARS * 4
MAX_BACKGROUND_RUNNING = 8
MAX_COMMAND_CHARS = 20_000

_WINDOWS = sys.platform == "win32"

# what a command may see of this process's environment
_SAFE_ENV = {
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP",
    "TMPDIR", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "COMMONPROGRAMFILES",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "COMPUTERNAME", "USERNAME",
    "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "XDG_RUNTIME_DIR",
    "NVM_DIR", "NVM_HOME", "NVM_SYMLINK", "JAVA_HOME", "GOPATH", "GOROOT", "CARGO_HOME",
    "RUSTUP_HOME", "PYENV", "PYENV_ROOT", "CONDA_PREFIX", "VIRTUAL_ENV",
}  # fmt: skip
_SECRET = re.compile(r"TOKEN|SECRET|PASSW|API_?KEY|CREDENTIAL|PRIVATE|AUTH", re.I)


def clean_environment() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in _SAFE_ENV and not _SECRET.search(k) and not k.upper().startswith("LYCOSA")
    }
    env.update(
        {
            "TERM": "dumb",
            "NO_COLOR": "1",
            "PAGER": "cat",
            "GIT_PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
            "CI": "1",
        }
    )
    return env


# --- which shell ------------------------------------------------------------------


@dataclass(frozen=True)
class Shell:
    kind: str  # bash | sh | powershell
    path: str


def _inside(path: Path, roots: list[Path]) -> bool:
    return any(path == r or r in path.parents for r in roots)


def find_shell(workspaces: list[Path] | None = None) -> Shell | None:
    """Like Claude Code: Git Bash on Windows (default install locations, then the
    git on PATH, never one inside a workspace), else PowerShell."""
    roots = [p.resolve() for p in workspaces or []]
    if _WINDOWS:
        candidates = [os.environ.get("LYCOSA_GIT_BASH_PATH", "")]
        default_base = os.environ.get("SYSTEMDRIVE", "C:") + "\\Program Files"
        program_files = os.environ.get("PROGRAMFILES") or default_base
        bases = (program_files, os.environ.get("PROGRAMFILES(X86)"))
        for base in bases:
            if base:
                candidates.append(str(Path(base) / "Git" / "bin" / "bash.exe"))
        git = shutil.which("git")
        if git:
            candidates.append(str(Path(git).resolve().parent.parent / "bin" / "bash.exe"))
        for candidate in candidates:
            if not candidate:
                continue
            path = Path(candidate)
            if path.name.lower() in ("bash.exe", "sh.exe") and path.is_file():
                if not _inside(path.resolve(), roots):
                    return Shell("bash", str(path))
        for name in ("pwsh", "powershell"):
            found = shutil.which(name)
            if found:
                return Shell("powershell", found)
        return None
    for name in ("bash", "sh"):
        found = shutil.which(name) or (f"/bin/{name}" if Path(f"/bin/{name}").exists() else None)
        if found:
            return Shell(name, found)
    return None


# --- running ----------------------------------------------------------------------


class _Tail:
    """Merged output: the total size and the last part of it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.data = bytearray()
        self.total = 0
        self.read_upto = 0  # for background: how much was already reported

    def feed(self, chunk: bytes) -> None:
        with self.lock:
            self.total += len(chunk)
            self.data += chunk
            if len(self.data) > _KEEP_BYTES:
                del self.data[: len(self.data) - _KEEP_BYTES]

    def text(self, since: int = 0) -> tuple[str, bool]:
        with self.lock:
            start_of_kept = self.total - len(self.data)
            start = max(since, start_of_kept)
            chunk = bytes(self.data[start - start_of_kept :])
            lost = since < start_of_kept
        text = chunk.decode("utf-8", "replace").replace("\r\n", "\n")
        truncated = lost or len(text) > MAX_OUTPUT_CHARS
        return (text[-MAX_OUTPUT_CHARS:] if len(text) > MAX_OUTPUT_CHARS else text), truncated


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None and not _WINDOWS:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # children may outlive the shell
        except (ProcessLookupError, PermissionError):
            pass
        return
    if _WINDOWS:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=15,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        pass


def _posix(path: Path) -> str:
    return str(path).replace("\\", "/")


def _script(shell: Shell, command: str, start: Path, cwd_file: Path) -> list[str]:
    if shell.kind == "powershell":
        body = (
            "$ErrorActionPreference = 'Continue'\n"
            "Set-Location -LiteralPath $env:LYC_START\n"
            "$__lyc_code = 0\n"
            "try {\n"
            f"{command}\n"
            "  $__lyc_code = if ($LASTEXITCODE) { $LASTEXITCODE } elseif ($?) { 0 } else { 1 }\n"
            "} finally {\n"
            "  (Get-Location).ProviderPath | Set-Content -LiteralPath $env:LYC_CWD "
            "-Encoding utf8 -NoNewline\n"
            "}\n"
            "exit $__lyc_code\n"
        )
        encoded = base64.b64encode(body.encode("utf-16-le")).decode()
        return [shell.path, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    report = '{ pwd -W 2>/dev/null || pwd -P; } > "$LYC_CWD"'
    body = f"trap '{report}' EXIT\ncd -- \"$LYC_START\" || exit 97\n{command}\n"
    return (
        [shell.path, "--noprofile", "--norc", "-c", body]
        if shell.kind == "bash"
        else [
            shell.path,
            "-c",
            body,
        ]
    )


def _popen(argv: list[str], env: dict[str, str], start: Path) -> subprocess.Popen:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "env": env,
        "cwd": str(start),
    }
    if _WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)  # noqa: S603 — the controller signed this command


def _pump(proc: subprocess.Popen, tail: _Tail) -> threading.Thread:
    def read() -> None:
        assert proc.stdout is not None
        for chunk in iter(lambda: proc.stdout.read1(65536), b""):  # type: ignore[union-attr]
            tail.feed(chunk)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    return thread


def _strip_verbatim(text: str) -> str:
    """Windows `\\\\?\\` long-path prefix off: the workspace roots carry it,
    the shell reports the plain form, and they must compare equal."""
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _relative_cwd(
    root: Path, reported: str | None, pure: type[PurePath] | None = None
) -> tuple[str, bool]:
    """Where the shell ended up, relative to the root; '.' and reset outside.
    `pure` compares without touching the disk (tests of other platforms)."""
    if not reported or not reported.strip():
        return ".", False
    text = _strip_verbatim(reported.strip())
    base = _strip_verbatim(str(root))
    try:
        if pure is not None:
            path, top = pure(text), pure(base)
        else:
            path, top = Path(text).resolve(), Path(base).resolve()
    except OSError:
        return ".", True
    if path == top:
        return ".", False
    if top in path.parents:
        return path.relative_to(top).as_posix(), False
    return ".", True


def resolve_start(root: Path, cwd: str | None) -> tuple[Path, bool]:
    """The folder to start in: the given one if it is inside the workspace and
    exists, else the root (reset)."""
    if not cwd or cwd in (".", ""):
        return root, False
    candidate = Path(cwd)
    if candidate.is_absolute() or candidate.drive:
        return root, True
    try:
        path = (root / candidate).resolve()
    except OSError:
        return root, True
    if (path == root or root in path.parents) and path.is_dir():
        return path, False
    return root, True


@dataclass
class _Background:
    task_id: str
    workspace: str
    command: str
    proc: subprocess.Popen
    tail: _Tail
    started: float
    deadline: float
    state: str = "running"  # running | exited | killed | timed_out
    timer: threading.Timer | None = field(default=None, repr=False)


class CommandRunner:
    def __init__(self, workspaces: list[Path]) -> None:
        self.shell = find_shell(workspaces)
        self._foreground: dict[str, tuple[subprocess.Popen, dict[str, bool]]] = {}
        self._background: dict[str, _Background] = {}
        self._lock = threading.Lock()

    def info(self) -> dict[str, Any]:
        if self.shell is None:
            return {"available": False, "reason": "No shell was found on this computer"}
        return {
            "available": True,
            "shell": self.shell.kind,
            "shell_path": self.shell.path,
            "default_timeout_ms": DEFAULT_TIMEOUT_MS,
            "max_timeout_ms": MAX_TIMEOUT_MS,
            "sandboxed": False,
        }

    # --- foreground ------------------------------------------------------------------

    def run(
        self,
        *,
        call_id: str,
        root: Path,
        command: str,
        cwd: str | None,
        timeout_ms: int | None,
        background: bool,
    ) -> dict[str, Any]:
        if self.shell is None:
            raise RuntimeError("No shell was found on this computer")
        start, reset = resolve_start(root, cwd)
        if background:
            return self._start_background(root, start, reset, command, timeout_ms)
        timeout = min(max(int(timeout_ms or DEFAULT_TIMEOUT_MS), 1000), MAX_TIMEOUT_MS)
        with tempfile.TemporaryDirectory(prefix="lycosa-cmd-") as tmp:
            cwd_file = Path(tmp) / "cwd"
            env = {**clean_environment(), "LYC_START": _posix(start), "LYC_CWD": _posix(cwd_file)}
            if self.shell.kind == "powershell":
                env["LYC_START"], env["LYC_CWD"] = str(start), str(cwd_file)
            tail, flags = _Tail(), {"cancelled": False}
            started = time.monotonic()
            proc = _popen(_script(self.shell, command, start, cwd_file), env, start)
            with self._lock:
                self._foreground[call_id] = (proc, flags)
            reader = _pump(proc, tail)
            timed_out = False
            try:
                proc.wait(timeout / 1000)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                with self._lock:
                    self._foreground.pop(call_id, None)
            if timed_out or flags["cancelled"]:
                _kill_tree(proc)
            elif not _WINDOWS:
                _kill_tree(proc)  # the shell is done; end anything it left behind
            reader.join(5)
            try:
                reported = cwd_file.read_text(encoding="utf-8-sig")
            except OSError:
                reported = None
        if timed_out or flags["cancelled"]:
            # an interrupted shell keeps the folder it started in
            new_cwd, moved_out = _relative_cwd(root, str(start))[0], False
        else:
            new_cwd, moved_out = _relative_cwd(root, reported)
        output, truncated = tail.text()
        return {
            "exit_code": proc.returncode,
            "output": output,
            "truncated": truncated,
            "output_bytes": tail.total,
            "timed_out": timed_out,
            "cancelled": flags["cancelled"],
            "timeout_ms": timeout,
            "cwd": new_cwd,
            "cwd_reset": reset or moved_out,
            "shell": self.shell.kind,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    def cancel(self, call_id: str) -> bool:
        with self._lock:
            entry = self._foreground.get(call_id)
        if entry is None:
            return False
        proc, flags = entry
        flags["cancelled"] = True
        _kill_tree(proc)
        return True

    # --- background ------------------------------------------------------------------

    def _start_background(
        self, root: Path, start: Path, reset: bool, command: str, timeout_ms: int | None
    ) -> dict[str, Any]:
        assert self.shell is not None
        with self._lock:
            running = sum(1 for t in self._background.values() if t.state == "running")
        if running >= MAX_BACKGROUND_RUNNING:
            raise RuntimeError(
                f"{MAX_BACKGROUND_RUNNING} background commands are already running; stop one first"
            )
        limit = min(max(int(timeout_ms or BACKGROUND_DEFAULT_MS), 1000), BACKGROUND_MAX_MS)
        env = {**clean_environment(), "LYC_START": _posix(start), "LYC_CWD": os.devnull}
        # Python keeps what it prints until its end when no person watches (F-14)
        env["PYTHONUNBUFFERED"] = "1"
        if self.shell.kind == "powershell":
            env["LYC_START"] = str(start)
            env["LYC_CWD"] = str(Path(tempfile.gettempdir()) / f"lycosa-bg-{uuid.uuid4().hex}")
        proc = _popen(_script(self.shell, command, start, Path(os.devnull)), env, start)
        tail = _Tail()
        _pump(proc, tail)
        task = _Background(
            task_id=f"bg-{uuid.uuid4().hex[:12]}",
            workspace=str(root),
            command=command,
            proc=proc,
            tail=tail,
            started=time.time(),
            deadline=time.time() + limit / 1000,
        )
        task.timer = threading.Timer(limit / 1000, self._expire, args=(task.task_id,))
        task.timer.daemon = True
        task.timer.start()
        with self._lock:
            self._background[task.task_id] = task
        return {
            "task_id": task.task_id,
            "status": "running",
            "time_limit_ms": limit,
            "cwd_reset": reset,
            "shell": self.shell.kind,
        }

    def _expire(self, task_id: str) -> None:
        task = self._background.get(task_id)
        if task is not None and task.proc.poll() is None:
            task.state = "timed_out"
            _kill_tree(task.proc)

    def _task(self, root: Path, task_id: str) -> _Background:
        task = self._background.get(task_id)
        if task is None or task.workspace != str(root):
            raise LookupError(task_id)
        return task

    def _refresh(self, task: _Background) -> None:
        if task.state == "running" and task.proc.poll() is not None:
            task.state = "exited"
            if task.timer:
                task.timer.cancel()

    def read(self, root: Path, task_id: str) -> dict[str, Any]:
        task = self._task(root, task_id)
        self._refresh(task)
        if task.state != "running":
            time.sleep(0.05)  # let the reader drain the last bytes
        output, truncated = task.tail.text(task.tail.read_upto)
        task.tail.read_upto = task.tail.total
        return {
            "task_id": task.task_id,
            "status": task.state,
            "exit_code": task.proc.returncode if task.state != "running" else None,
            "output": output,
            "truncated": truncated,
            "command": task.command,
        }

    def stop(self, root: Path, task_id: str) -> dict[str, Any]:
        task = self._task(root, task_id)
        self._refresh(task)
        if task.state == "running":
            task.state = "killed"
            if task.timer:
                task.timer.cancel()
            _kill_tree(task.proc)
        output, truncated = task.tail.text(task.tail.read_upto)
        task.tail.read_upto = task.tail.total
        return {
            "task_id": task.task_id,
            "status": task.state,
            "exit_code": task.proc.returncode,
            "output": output,
            "truncated": truncated,
        }

    def list(self, root: str) -> list[dict[str, Any]]:
        with self._lock:
            tasks = [t for t in self._background.values() if t.workspace == root]
        for task in tasks:
            self._refresh(task)
        return [
            {
                "task_id": t.task_id,
                "command": t.command,
                "status": t.state,
                "exit_code": t.proc.returncode if t.state != "running" else None,
                "started_at": int(t.started),
            }
            for t in tasks
        ]

    def shutdown(self) -> None:
        with self._lock:
            tasks = list(self._background.values())
            foreground = [p for p, _ in self._foreground.values()]
        for task in tasks:
            if task.timer:
                task.timer.cancel()
            if task.proc.poll() is None:
                _kill_tree(task.proc)
        for proc in foreground:
            _kill_tree(proc)
