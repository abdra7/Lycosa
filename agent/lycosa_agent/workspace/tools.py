"""Universal workspace tools (playbook Phase F, ADR-042).

Each tool has a stable id, a JSON schema, a risk class and a timeout, and
returns a structured result. Destructive tools (delete, overwrite, recursive
removal) run only with an approval the controller signed for exactly that
call; they take a checkpoint first so the change can be rolled back.
Terminal commands (shell.py) and the tools of the owner's MCP servers
(mcp_client.py) need that signature for every call; nothing they do can be
rolled back, and neither runs in a sandbox.
"""

import fnmatch
import glob
import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lycosa_agent.workspace.fs import (
    FsError,
    PathRefused,
    Workspace,
    display,
    parts_of,
    sha256_bytes,
)
from lycosa_agent.workspace.mcp_client import PREFIX as MCP_PREFIX
from lycosa_agent.workspace.mcp_client import McpError, McpServers
from lycosa_agent.workspace.shell import CommandRunner, _strip_verbatim
from lycosa_agent.workspace.worktrees import Worktrees

MAX_READ_BYTES = 1024 * 1024
MAX_WRITE_BYTES = 5 * 1024 * 1024
MAX_RESULT_CHARS = 200_000
MAX_LIST_ENTRIES = 2000
MAX_SEARCH_FILES = 5000
MAX_SEARCH_MATCHES = 500
MAX_CHECKPOINT_BYTES = 50 * 1024 * 1024
MAX_CHECKPOINT_FILES = 5000
APPROVAL_TTL_SECONDS = 600

READ, WRITE, DESTRUCTIVE = "read", "write", "destructive"
# terminal commands (ADR-049): every command carries the controller's
# signature; "control" reads or stops the agent's own background commands
COMMAND, CONTROL = "command", "control"
# tools of the owner's MCP servers (ADR-059): what one does isn't known, so
# every call carries the controller's signature
EXTERNAL = "external"


@dataclass(frozen=True)
class ToolDef:
    id: str
    description: str
    schema: dict[str, Any]
    risk: str
    timeout_s: int = 30
    idempotent: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "parameters": self.schema,
            "risk": self.risk,
            "timeout_s": self.timeout_s,
            "idempotent": self.idempotent,
        }


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


_PATH = {"type": "string", "description": "Path relative to the workspace root"}

TOOLS: dict[str, ToolDef] = {
    t.id: t
    for t in [
        ToolDef(
            "read_file",
            "Read a UTF-8 text file (bounded).",
            _obj(
                {
                    "path": _PATH,
                    "offset": {"type": "integer", "minimum": 0},
                    "max_bytes": {"type": "integer", "minimum": 1, "maximum": MAX_READ_BYTES},
                },
                ["path"],
            ),
            READ,
            idempotent=True,
        ),
        ToolDef(
            "list_directory",
            "List a folder's entries (links are shown, not followed).",
            _obj({"path": _PATH, "depth": {"type": "integer", "minimum": 1, "maximum": 3}}, []),
            READ,
            idempotent=True,
        ),
        ToolDef(
            "search_files",
            "Find files and folders whose path matches a glob pattern.",
            _obj({"pattern": {"type": "string", "maxLength": 200}, "path": _PATH}, ["pattern"]),
            READ,
            idempotent=True,
        ),
        ToolDef(
            "search_content",
            "Search text files for a literal string or a regular expression.",
            _obj(
                {
                    "query": {"type": "string", "minLength": 1, "maxLength": 200},
                    "regex": {"type": "boolean"},
                    "path": _PATH,
                    "glob": {"type": "string", "maxLength": 100},
                },
                ["query"],
            ),
            READ,
            timeout_s=60,
            idempotent=True,
        ),
        ToolDef(
            "git_status",
            "Read-only git status of the workspace.",
            _obj({}, []),
            READ,
            idempotent=True,
        ),
        ToolDef(
            "git_diff",
            "Read-only git diff of the workspace (bounded).",
            _obj({"path": _PATH, "staged": {"type": "boolean"}}, []),
            READ,
            idempotent=True,
        ),
        ToolDef(
            "get_system_info",
            "Minimal OS and runtime information.",
            _obj({}, []),
            READ,
            idempotent=True,
        ),
        ToolDef(
            "create_file",
            "Create a file. Fails if it exists unless overwrite is true "
            "(overwrite needs approval).",
            _obj(
                {"path": _PATH, "content": {"type": "string"}, "overwrite": {"type": "boolean"}},
                ["path", "content"],
            ),
            WRITE,
        ),
        ToolDef(
            "edit_file",
            "Replace one exact occurrence of old_text with new_text. "
            "Optional expected_sha256 detects concurrent edits.",
            _obj(
                {
                    "path": _PATH,
                    "old_text": {"type": "string", "minLength": 1},
                    "new_text": {"type": "string"},
                    "expected_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                },
                ["path", "old_text", "new_text"],
            ),
            WRITE,
        ),
        ToolDef(
            "create_directory",
            "Create a folder (and missing parents when parents is true).",
            _obj({"path": _PATH, "parents": {"type": "boolean"}}, ["path"]),
            WRITE,
        ),
        ToolDef(
            "move_file",
            "Move or rename a file or folder; never replaces an existing one.",
            _obj({"source": _PATH, "destination": _PATH}, ["source", "destination"]),
            WRITE,
        ),
        ToolDef(
            "copy_file",
            "Copy a file; never replaces an existing one.",
            _obj({"source": _PATH, "destination": _PATH}, ["source", "destination"]),
            WRITE,
        ),
        ToolDef(
            "delete_file",
            "Delete a file (needs approval; a checkpoint allows rollback).",
            _obj({"path": _PATH}, ["path"]),
            DESTRUCTIVE,
        ),
        ToolDef(
            "delete_directory",
            "Delete a folder; recursive deletes need recursive=true "
            "(needs approval; a checkpoint allows rollback).",
            _obj({"path": _PATH, "recursive": {"type": "boolean"}}, ["path"]),
            DESTRUCTIVE,
        ),
    ]
}


COMMAND_TOOLS: dict[str, ToolDef] = {
    t.id: t
    for t in (
        ToolDef(
            "run_command",
            "Run a command in a shell in the workspace, like a terminal. Pipes, && and "
            "redirects work. The working directory persists between commands but stays "
            "inside the workspace. stdin is closed (no interactive programs). Output is "
            "stdout and stderr merged, trimmed to its end when long. Use "
            "run_in_background for servers and long jobs, then read_command_output.",
            _obj(
                {
                    "command": {"type": "string", "minLength": 1, "maxLength": 20000},
                    "description": {
                        "type": "string",
                        "maxLength": 200,
                        "description": "What the command does, in 5-10 words",
                    },
                    "timeout": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Milliseconds; default 120000, max 600000 "
                        "(background: default 1800000, max 7200000)",
                    },
                    "run_in_background": {"type": "boolean"},
                    "cwd": {
                        "type": "string",
                        "maxLength": 1024,
                        "description": "Set by Lycosa: the session's working directory",
                    },
                },
                ["command"],
            ),
            COMMAND,
            timeout_s=620,
        ),
        ToolDef(
            "read_command_output",
            "Read new output and the status of a background command started with run_command.",
            _obj({"task_id": {"type": "string", "pattern": r"bg-[0-9a-f]{12}"}}, ["task_id"]),
            CONTROL,
            idempotent=True,
        ),
        ToolDef(
            "stop_command",
            "Stop a background command started with run_command (kills its process tree).",
            _obj({"task_id": {"type": "string", "pattern": r"bg-[0-9a-f]{12}"}}, ["task_id"]),
            CONTROL,
        ),
    )
}


def risk_of(tool_id: str, arguments: dict[str, Any]) -> str:
    if tool_id in COMMAND_TOOLS:
        return COMMAND_TOOLS[tool_id].risk
    tool = TOOLS[tool_id]
    if tool_id == "create_file" and arguments.get("overwrite"):
        return DESTRUCTIVE
    return tool.risk


# --- arguments --------------------------------------------------------------------


class ToolInputError(Exception):
    code = "invalid_arguments"


_TYPES = {"string": str, "boolean": bool, "integer": int}


def validate(tool: ToolDef, arguments: Any) -> dict[str, Any]:
    """Strict check against the tool's (flat) schema: no unknown keys, right types."""
    if not isinstance(arguments, dict):
        raise ToolInputError("arguments must be an object")
    if tool.id == "search_files" and "glob" in arguments and "pattern" not in arguments:
        # what models call it, as search_content and other agents' tools do
        arguments = {("pattern" if k == "glob" else k): v for k, v in arguments.items()}
    props = tool.schema["properties"]
    unknown = set(arguments) - set(props)
    if unknown:
        raise ToolInputError(f"unknown arguments: {', '.join(sorted(unknown))}")
    for name in tool.schema["required"]:
        if name not in arguments:
            raise ToolInputError(f"missing argument: {name}")
    for name, value in arguments.items():
        spec = props[name]
        expected = _TYPES[spec["type"]]
        if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
            raise ToolInputError(f"{name} must be a {spec['type']}")
        if isinstance(value, str):
            if len(value) < spec.get("minLength", 0) or len(value) > spec.get("maxLength", 10**9):
                raise ToolInputError(f"{name} has an invalid length")
            if "pattern" in spec and not re.fullmatch(spec["pattern"], value):
                raise ToolInputError(f"{name} has an invalid format")
        if isinstance(value, int) and not isinstance(value, bool):
            if value < spec.get("minimum", -(10**18)) or value > spec.get("maximum", 10**18):
                raise ToolInputError(f"{name} is out of range")
    return arguments


def canonical(arguments: dict[str, Any]) -> str:
    return json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


# --- approvals --------------------------------------------------------------------


def approval_message(
    *, call_id: str, tool: str, arguments: dict[str, Any], workspace: str, expires_at: int
) -> bytes:
    """What the controller signs (HMAC-SHA256 with this node's agent token)."""
    args_hash = hashlib.sha256(canonical(arguments).encode()).hexdigest()
    return f"lycosa-approval:v1|{call_id}|{tool}|{args_hash}|{workspace}|{expires_at}".encode()


def sign_approval(token: str, **fields: Any) -> str:
    return hmac.new(token.encode(), approval_message(**fields), hashlib.sha256).hexdigest()


class ApprovalError(Exception):
    code = "approval_required"


class ApprovalLedger:
    """Verifies signed approvals and refuses replays (single use per call id)."""

    def __init__(self, token: str, capacity: int = 10_000) -> None:
        self._token = token
        self._used: dict[str, float] = {}
        self._capacity = capacity

    def check(self, approval: dict[str, Any] | None, **fields: Any) -> None:
        if not isinstance(approval, dict):
            raise ApprovalError("this action needs your approval")
        signature, expires_at = approval.get("signature"), approval.get("expires_at")
        if not isinstance(signature, str) or not isinstance(expires_at, int):
            raise ApprovalError("malformed approval")
        now = time.time()
        if expires_at < now or expires_at > now + APPROVAL_TTL_SECONDS + 60:
            raise ApprovalError("the approval expired; approve again")
        expected = sign_approval(self._token, expires_at=expires_at, **fields)
        if not hmac.compare_digest(signature, expected):
            raise ApprovalError("the approval does not match this exact action")
        call_id = fields["call_id"]
        if call_id in self._used:
            raise ApprovalError("this approval was already used")
        if len(self._used) >= self._capacity:
            for old in sorted(self._used, key=self._used.__getitem__)[: self._capacity // 2]:
                del self._used[old]
        self._used[call_id] = now


# --- checkpoints ------------------------------------------------------------------


class Checkpoints:
    """Copies of what a write is about to change, kept outside the workspace,
    so the change can be rolled back (conflict-aware)."""

    def __init__(self, base: Path) -> None:
        self.base = base

    def _dir(self, ws: Workspace, checkpoint_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", checkpoint_id):
            raise FsError("invalid", "invalid checkpoint id")
        key = hashlib.sha256(str(ws.root).encode()).hexdigest()[:16]
        return self.base / key / checkpoint_id

    def take(self, ws: Workspace, paths: list[str]) -> str:
        checkpoint_id = uuid.uuid4().hex
        folder = self._dir(ws, checkpoint_id)
        (folder / "files").mkdir(parents=True, mode=0o700)
        entries: list[dict[str, Any]] = []
        total = 0
        count = 0
        for rel in paths:
            try:
                kind = ws.kind(rel)
            except FsError as exc:
                if exc.code != "not_found":
                    raise
                kind = "absent"  # a missing parent: the change will create it
            if kind == "file":
                items = [(rel, "file")]
            elif kind == "dir":
                items = [(rel, "dir")] + [
                    (p, k) for p, k, _ in ws.walk(rel, MAX_CHECKPOINT_FILES + 1)
                ]
            else:
                items = [(rel, "absent")]
            for path, item_kind in items:
                count += 1
                if count > MAX_CHECKPOINT_FILES:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise FsError("too_large", "too many files to checkpoint safely")
                if item_kind == "link" or item_kind == "other":
                    shutil.rmtree(folder, ignore_errors=True)
                    raise PathRefused(f"{path} contains a link or special file; not changed")
                entry: dict[str, Any] = {"path": path, "kind": item_kind}
                if item_kind == "file":
                    data = ws.read_bytes(path, MAX_CHECKPOINT_BYTES)
                    total += len(data)
                    if total > MAX_CHECKPOINT_BYTES:
                        shutil.rmtree(folder, ignore_errors=True)
                        raise FsError("too_large", "too much data to checkpoint safely")
                    blob = folder / "files" / f"{len(entries)}.bin"
                    blob.write_bytes(data)
                    entry.update(sha256=sha256_bytes(data), blob=blob.name)
                entries.append(entry)
        (folder / "manifest.json").write_text(json.dumps({"entries": entries}))
        return checkpoint_id

    def record_after(self, ws: Workspace, checkpoint_id: str, created: list[str]) -> None:
        """Remember paths the change created (absent before), and how it left the
        files that were there, with their hashes: Undo keeps what came later."""
        manifest_path = self._dir(ws, checkpoint_id) / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["left"] = {
            e["path"]: self._content(ws, e["path"]) for e in manifest["entries"] if "blob" in e
        }
        after = []
        for rel in created:
            kind = ws.kind(rel)
            item: dict[str, Any] = {"path": rel, "kind": kind}
            if kind == "file":
                item["sha256"] = sha256_bytes(ws.read_bytes(rel, MAX_CHECKPOINT_BYTES))
            after.append(item)
        manifest["after"] = after
        manifest_path.write_text(json.dumps(manifest))

    @staticmethod
    def _content(ws: Workspace, path: str) -> str | None:
        """The hash of a file, None when nothing is there, "" for something else."""
        try:
            kind = ws.kind(path)
            if kind == "file":
                return sha256_bytes(ws.read_bytes(path, MAX_CHECKPOINT_BYTES))
        except FsError as exc:
            return None if exc.code == "not_found" else ""
        return None if kind == "absent" else ""

    def rollback(self, ws: Workspace, checkpoint_id: str) -> dict[str, list[str]]:
        folder = self._dir(ws, checkpoint_id)
        try:
            manifest = json.loads((folder / "manifest.json").read_text())
        except FileNotFoundError:
            raise FsError("not_found", "checkpoint not found") from None
        restored, removed, conflicts = [], [], []
        # what is in the way of a file to restore: only what the change left there
        # may go (F-22). An older checkpoint doesn't say what that was.
        left = manifest.get("left", {})
        now = {e["path"]: self._content(ws, e["path"]) for e in manifest["entries"] if "blob" in e}
        for entry in manifest["entries"]:
            if now.get(entry["path"]) not in (None, entry.get("sha256"), left.get(entry["path"])):
                conflicts.append(entry["path"])
        moved = {a["path"] for a in manifest.get("after", [])} - {
            e["path"] for e in manifest["entries"]
        }
        if conflicts and moved:  # its old place is taken: the only copy stays where it is
            return {"restored": [], "removed": [], "conflicts": conflicts}
        # remove what the change created, only if it is still exactly that
        for item in reversed(manifest.get("after", [])):
            rel, kind = item["path"], ws.kind(item["path"])
            before = next((e for e in manifest["entries"] if e["path"] == rel), None)
            if before is not None and before["kind"] != "absent":
                continue  # existed before; restored below
            if kind == "file" and sha256_bytes(
                ws.read_bytes(rel, MAX_CHECKPOINT_BYTES)
            ) == item.get("sha256"):
                ws.remove_file(rel)
                removed.append(rel)
            elif kind == "dir" and not ws.iter_dir(rel):
                ws.remove_empty_dir(rel)
                removed.append(rel)
            elif kind != "absent":
                conflicts.append(rel)
        # restore what existed (folders first, then files)
        for entry in sorted(manifest["entries"], key=lambda e: (e["kind"] != "dir", e["path"])):
            rel = entry["path"]
            if entry["kind"] == "dir":
                if ws.kind(rel) == "absent":
                    ws.make_dir(rel, parents=True)
                    restored.append(rel)
            elif entry["kind"] == "file":
                if rel in conflicts or now[rel] == entry["sha256"]:
                    continue
                data = (folder / "files" / entry["blob"]).read_bytes()
                ws.write_bytes(rel, data, overwrite=True)
                restored.append(rel)
        return {"restored": restored, "removed": removed, "conflicts": conflicts}


# --- execution --------------------------------------------------------------------


@dataclass
class ToolResult:
    call_id: str
    tool: str
    status: str  # succeeded | failed | denied
    result: Any = None
    error_code: str | None = None
    error: str | None = None
    duration_ms: int = 0
    affected_paths: list[dict[str, Any]] = field(default_factory=list)
    checkpoint_id: str | None = None
    truncated: bool = False

    def public(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _bounded(text: str) -> tuple[str, bool]:
    return (text[:MAX_RESULT_CHARS], True) if len(text) > MAX_RESULT_CHARS else (text, False)


def _crlf(text: str) -> str:
    """`text` with the line ends of Windows. A model writes a plain newline, and an
    edit of two lines was never found in a file of Notepad, Excel or Git (F-26)."""
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def _only_crlf(text: str) -> bool:
    return _crlf(text) == text


def _decode(data: bytes, path: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise FsError("not_text", f"{path} is not UTF-8 text") from None


def _neutralised_filters(base: list[str], env: dict[str, str]) -> list[str]:
    """`-c` overrides that disable every filter driver the repository configures:
    clean/smudge/process filters are programs git would run on diff/status.
    Reading config never executes anything."""
    try:
        out = subprocess.run(
            [*base, "config", "--null", "--get-regexp", r"^filter\."],
            capture_output=True,
            timeout=10,
            env=env,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise FsError("timeout", "git took too long") from None
    names = set()
    for record in out.stdout.split(b"\0"):
        key = record.split(b"\n", 1)[0].decode("utf-8", "replace")
        if key.startswith("filter.") and key.count(".") >= 2:
            names.add(key[len("filter.") : key.rindex(".")])
    overrides: list[str] = []
    for name in sorted(names):
        for var in ("clean", "smudge", "process"):
            overrides += ["-c", f"filter.{name}.{var}="]
        overrides += ["-c", f"filter.{name}.required=false"]
    return overrides


def _git_env(ws: Workspace) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(ws.root)),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
    }
    if os.name == "nt":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
    return env


# settings of a repository that name a program, or a folder that isn't its own
_STARTS = re.compile(
    r"^(core\.(fsmonitor|worktree)|diff\.external|diff\..+\.(command|textconv)"
    r"|filter\..+\.(clean|smudge|process)|gpg\.(.+\.)?program)$"
)

_GIT_SWITCH = ("true", "false", "yes", "no", "on", "off", "1", "0")


def git_starts(ws: Workspace, folder: Path) -> list[str]:
    """What a command like `git status` or `git diff` would start in `folder`
    because the repository says so (F-21). Reading its settings starts nothing."""

    def ask(*args: str) -> bytes:
        try:
            return subprocess.run(
                ["git", "-C", _strip_verbatim(str(folder)), *args],
                capture_output=True,
                timeout=10,
                env=_git_env(ws),
                check=False,
                stdin=subprocess.DEVNULL,
            ).stdout
        except subprocess.TimeoutExpired:
            raise FsError("timeout", "git took too long") from None

    found = []
    for record in ask("config", "--local", "--includes", "--null", "--list").split(b"\0"):
        key, _, value = record.decode("utf-8", "replace").partition("\n")
        if not _STARTS.match(key) or not value.strip():
            continue
        if key == "core.fsmonitor" and value.strip().lower() in _GIT_SWITCH:
            continue  # Git's own
        if key == "core.worktree":
            top = ask("rev-parse", "--show-toplevel").decode("utf-8", "replace").strip()
            if top and _within(Path(top), ws.root):
                continue
        found.append(key)
    hook = ask("rev-parse", "--git-path", "hooks/post-index-change").decode("utf-8", "replace")
    if hook.strip() and (folder / hook.strip()).is_file():
        found.append("the hook post-index-change")
    return found


def _within(path: Path, root: Path) -> bool:
    """Whether a path, with every link followed, is in the folder."""
    real = Path(_strip_verbatim(str(path.resolve())))
    top = Path(_strip_verbatim(str(root)))
    return real == top or top in real.parents


def _git(ws: Workspace, args: list[str]) -> str:
    """Read-only git with repository-supplied executables disabled."""
    if shutil.which("git") is None:
        raise FsError("unavailable", "git is not installed on this computer")
    env = _git_env(ws)
    base = [
        "git",
        "-C",
        _strip_verbatim(str(ws.root)),
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=" + os.devnull,
        "-c",
        "diff.external=",
        "-c",
        "core.pager=cat",
    ]
    command = [*base, *_neutralised_filters(base, env), *args]
    try:
        out = subprocess.run(
            command, capture_output=True, timeout=15, env=env, check=False, stdin=subprocess.DEVNULL
        )
    except subprocess.TimeoutExpired:
        raise FsError("timeout", "git took too long") from None
    if out.returncode != 0:
        message = out.stderr.decode("utf-8", "replace").strip().splitlines()
        raise FsError("git_failed", message[-1] if message else "git failed")
    return out.stdout[: MAX_RESULT_CHARS + 1].decode("utf-8", "replace")


class ToolRunner:
    def __init__(
        self,
        roots: list[str],
        token: str,
        checkpoint_dir: Path,
        *,
        commands: bool = False,
        mcp: McpServers | None = None,
        worktree_dir: Path | None = None,
    ) -> None:
        self.workspaces = {str(Workspace(r).root): Workspace(r) for r in roots}
        # agents' own copies of a Git project (ADR-061)
        self.worktrees = Worktrees(
            worktree_dir or checkpoint_dir.parent / "worktrees", self._allowed_folder
        )
        self.approvals = ApprovalLedger(token)
        self.checkpoints = Checkpoints(checkpoint_dir)
        # terminal commands are off unless this computer's owner enables them
        self.commands = (
            CommandRunner([w.root for w in self.workspaces.values()]) if commands else None
        )
        self.mcp = mcp

    def tool_defs(self) -> list[dict[str, Any]]:
        defs = [t.public() for t in TOOLS.values()]
        if self.commands is not None and self.commands.shell is not None:
            defs += [t.public() for t in COMMAND_TOOLS.values()]
        for tool in self.mcp.tools() if self.mcp is not None else []:
            defs.append(
                ToolDef(
                    tool["id"], tool["description"], tool["schema"], EXTERNAL, timeout_s=120
                ).public()
            )
        return defs

    def mcp_info(self) -> list[dict[str, Any]]:
        return self.mcp.describe() if self.mcp is not None else []

    def commands_info(self) -> dict[str, Any]:
        if self.commands is None:
            return {
                "available": False,
                "reason": "Terminal commands are off on this computer (This computer → Agent)",
            }
        return self.commands.info()

    def cancel(self, call_id: str) -> bool:
        if self.mcp is not None and self.mcp.cancel(call_id):
            return True
        return self.commands.cancel(call_id) if self.commands is not None else False

    def background_tasks(self, workspace: str) -> list[dict[str, Any]]:
        if self.commands is None:
            return []
        return self.commands.list(str(self.workspace(workspace).root))

    def shutdown(self) -> None:
        if self.commands is not None:
            self.commands.shutdown()
        if self.mcp is not None:
            self.mcp.shutdown()

    def look(
        self, workspace: str, folders: list[str], paths: list[str], git: bool
    ) -> dict[str, list[str]]:
        """What the text of a command that only reads can't show. `outside`: those
        of `paths` that a link leads out of the workspace, seen from one of
        `folders`. `starts`: what Git would start there. Nothing is run."""
        ws = self.workspace(workspace)
        outside: list[str] = []
        places = [ws.root / f for f in folders]
        for path in paths:
            for place in places:
                found = [place / path]
                if glob.has_magic(path):
                    found += [place / name for name in glob.glob(path, root_dir=place)]
                if not all(_within(f, ws.root) for f in found):
                    outside.append(path)
                    break
        starts: list[str] = []
        if git and shutil.which("git") is not None:
            here = [*places, *(place / path for place in places for path in paths)]
            for folder in dict.fromkeys(here):
                if folder.is_dir() and _within(folder, ws.root):
                    starts += [s for s in git_starts(ws, folder) if s not in starts]
        return {"outside": outside, "starts": starts}

    def _allowed_folder(self, root: str) -> Workspace:
        ws = self.workspaces.get(root)
        if ws is None:
            raise PathRefused("this folder is not an allowed workspace on this computer")
        return ws

    def workspace(self, root: str) -> Workspace:
        """A folder this computer's owner allowed, or an agent's copy of one."""
        return self.worktrees.folder(root) or self._allowed_folder(root)

    def worktree(
        self,
        action: str,
        *,
        call_id: str,
        workspace: str,
        agent: str,
        arguments: dict[str, Any],
        approval: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """What the controller does with an agent's own copy of a project. The
        two that change the user's folder or throw work away are signed, like a
        destructive tool."""
        discard = action == "remove" and bool(arguments.get("discard"))
        if action == "merge" or discard:
            self.approvals.check(
                approval,
                call_id=call_id,
                tool=f"worktree_{action}",
                arguments={"agent": agent, **arguments},
                workspace=workspace,
            )
        if action == "open":
            return self.worktrees.open(
                workspace, agent, arguments["branch"], arguments.get("builds_on") or []
            )
        if action == "save":
            return self.worktrees.save(workspace, agent, arguments["message"])
        if action == "status":
            return self.worktrees.status(workspace, agent)
        if action == "merge":
            return self.worktrees.merge(workspace, agent, arguments["message"])
        self._end_commands_in_copy(workspace, agent)
        return self.worktrees.remove(workspace, agent, discard)

    def _end_commands_in_copy(self, workspace: str, agent: str) -> None:
        path = self.worktrees.path_of(workspace, agent)
        if self.commands is None or path is None:
            return
        for task in self.commands.list(str(path)):
            if task["status"] == "running":
                self.commands.stop(path, task["task_id"])

    def run(
        self,
        *,
        call_id: str,
        tool: str,
        arguments: Any,
        workspace: str,
        approval: dict[str, Any] | None = None,
    ) -> ToolResult:
        started = time.monotonic()
        result = ToolResult(call_id=call_id, tool=tool, status="failed")
        try:
            if tool in COMMAND_TOOLS:
                return self._run_command_tool(result, started, tool, arguments, workspace, approval)
            if tool.startswith(MCP_PREFIX) and self.mcp is not None:
                self.workspace(workspace)  # an approval belongs to a folder of this computer
                if not isinstance(arguments, dict):
                    raise ToolInputError("arguments must be an object")
                self.approvals.check(
                    approval, call_id=call_id, tool=tool, arguments=arguments, workspace=workspace
                )
                value, failed = self.mcp.call(call_id, tool, arguments)
                value["content"], result.truncated = _bounded(value["content"])
                if failed:
                    result.error_code, result.error = "tool_failed", value["content"][:2000]
                else:
                    result.status, result.result = "succeeded", value
                result.duration_ms = int((time.monotonic() - started) * 1000)
                return result
            definition = TOOLS.get(tool)
            if definition is None:
                raise ToolInputError(f"unknown tool: {tool}")
            args = validate(definition, arguments)
            ws = self.workspace(workspace)
            if risk_of(tool, args) == DESTRUCTIVE:
                self.approvals.check(
                    approval, call_id=call_id, tool=tool, arguments=args, workspace=workspace
                )
            value, affected, checkpoint, truncated = self._dispatch(ws, tool, args)
            result.status, result.result = "succeeded", value
            result.affected_paths, result.checkpoint_id = affected, checkpoint
            result.truncated = truncated
        except ApprovalError as exc:
            result.status, result.error_code, result.error = "denied", exc.code, str(exc)
        except (ToolInputError, PathRefused, FsError, McpError) as exc:
            result.error_code = getattr(exc, "code", "failed")
            result.error = str(exc)
        except OSError as exc:
            result.error_code, result.error = "os_error", exc.strerror or "file system error"
        result.duration_ms = int((time.monotonic() - started) * 1000)
        return result

    def _run_command_tool(
        self,
        result: ToolResult,
        started: float,
        tool: str,
        arguments: Any,
        workspace: str,
        approval: dict[str, Any] | None,
    ) -> ToolResult:
        try:
            if self.commands is None or self.commands.shell is None:
                raise FsError("commands_disabled", self.commands_info()["reason"])
            args = validate(COMMAND_TOOLS[tool], arguments)
            ws = self.workspace(workspace)
            if tool == "run_command":
                # every command, read-only or not, carries the controller's signature
                self.approvals.check(
                    approval, call_id=result.call_id, tool=tool, arguments=args,
                    workspace=workspace,
                )  # fmt: skip
                value = self.commands.run(
                    call_id=result.call_id,
                    root=ws.root,
                    command=args["command"],
                    cwd=args.get("cwd"),
                    timeout_ms=args.get("timeout"),
                    background=bool(args.get("run_in_background")),
                )
                result.truncated = bool(value.get("truncated"))
            elif tool == "read_command_output":
                value = self.commands.read(ws.root, args["task_id"])
                result.truncated = bool(value.get("truncated"))
            else:
                value = self.commands.stop(ws.root, args["task_id"])
            result.status, result.result = "succeeded", value
        except ApprovalError as exc:
            result.status, result.error_code, result.error = "denied", exc.code, str(exc)
        except LookupError:
            result.error_code, result.error = "not_found", "no such background command"
        except (ToolInputError, PathRefused, FsError) as exc:
            result.error_code = getattr(exc, "code", "failed")
            result.error = str(exc)
        except (OSError, RuntimeError) as exc:
            result.error_code, result.error = "command_failed", str(exc)
        result.duration_ms = int((time.monotonic() - started) * 1000)
        return result

    # --- tools ---------------------------------------------------------------------

    def _dispatch(self, ws: Workspace, tool: str, a: dict[str, Any]):
        if tool == "read_file":
            limit = a.get("max_bytes", MAX_READ_BYTES)
            data = ws.read_bytes(a["path"], MAX_READ_BYTES)
            offset = a.get("offset", 0)
            chunk = data[offset : offset + limit]
            text = _decode(chunk, a["path"])
            return (
                {"content": text, "sha256": sha256_bytes(data), "size": len(data)},
                [],
                None,
                offset + limit < len(data),
            )
        if tool == "list_directory":
            depth = a.get("depth", 1)
            base = parts_of(a.get("path", ""))
            entries = []
            truncated = False
            for path, kind, size in ws.walk(a.get("path", ""), MAX_LIST_ENTRIES + 1):
                if len(parts_of(path)) - len(base) > depth:
                    continue
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    break
                entries.append({"path": path, "kind": kind, "size": size})
            return {"entries": entries}, [], None, truncated
        if tool == "search_files":
            pattern = a["pattern"]
            matches, truncated = [], False
            for path, kind, _ in ws.walk(a.get("path", ""), MAX_SEARCH_FILES):
                if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(
                    path.rsplit("/", 1)[-1], pattern
                ):
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        truncated = True
                        break
                    matches.append({"path": path, "kind": kind})
            return {"matches": matches}, [], None, truncated
        if tool == "search_content":
            return self._search_content(ws, a)
        if tool == "git_status":
            text, truncated = _bounded(_git(ws, ["status", "--porcelain=v1", "-b"]))
            return {"status": text}, [], None, truncated
        if tool == "git_diff":
            args = ["diff", "--no-ext-diff", "--no-textconv", "--no-color"]
            if a.get("staged"):
                args.append("--cached")
            if a.get("path"):
                args += ["--", display(parts_of(a["path"]))]
            text, truncated = _bounded(_git(ws, args))
            return {"diff": text}, [], None, truncated
        if tool == "get_system_info":
            return (
                {
                    "os": platform.system(),
                    "os_release": platform.release(),
                    "arch": platform.machine(),
                    "cpu_count": os.cpu_count(),
                },
                [],
                None,
                False,
            )
        if tool == "create_file":
            data = a["content"].encode("utf-8")
            if len(data) > MAX_WRITE_BYTES:
                raise FsError("too_large", f"content is larger than {MAX_WRITE_BYTES} bytes")
            existed = ws.kind(a["path"]) == "file"
            checkpoint = self.checkpoints.take(ws, [a["path"]])
            ws.write_bytes(a["path"], data, overwrite=bool(a.get("overwrite")))
            self.checkpoints.record_after(ws, checkpoint, [] if existed else [a["path"]])
            return (
                {"written": len(data)},
                [
                    {
                        "path": display(parts_of(a["path"])),
                        "after_sha256": sha256_bytes(data),
                        "change": "modified" if existed else "created",
                    }
                ],
                checkpoint,
                False,
            )
        if tool == "edit_file":
            raw = ws.read_bytes(a["path"], MAX_WRITE_BYTES)
            before = sha256_bytes(raw)
            if a.get("expected_sha256") and a["expected_sha256"] != before:
                raise FsError("conflict", "the file changed since it was read; read it again")
            text = _decode(raw, a["path"])
            old_text, new_text = a["old_text"], a["new_text"]
            if "\r\n" in text and (_only_crlf(text) or old_text not in text):
                old_text, new_text = _crlf(old_text), _crlf(new_text)
            count = text.count(old_text)
            if count != 1:
                raise FsError(
                    "no_unique_match",
                    "old_text was not found" if count == 0 else f"old_text occurs {count} times",
                )
            updated = text.replace(old_text, new_text, 1).encode("utf-8")
            if len(updated) > MAX_WRITE_BYTES:
                raise FsError("too_large", "the edited file would be too large")
            checkpoint = self.checkpoints.take(ws, [a["path"]])
            ws.write_bytes(a["path"], updated, overwrite=True)
            self.checkpoints.record_after(ws, checkpoint, [])
            return (
                {"replaced": 1},
                [
                    {
                        "path": display(parts_of(a["path"])),
                        "before_sha256": before,
                        "after_sha256": sha256_bytes(updated),
                        "change": "modified",
                    }
                ],
                checkpoint,
                False,
            )
        if tool == "create_directory":
            checkpoint = self.checkpoints.take(ws, [a["path"]])
            created = ws.make_dir(a["path"], parents=bool(a.get("parents")))
            self.checkpoints.record_after(ws, checkpoint, created)
            return (
                {"created": created},
                [{"path": p, "change": "created"} for p in created],
                checkpoint,
                False,
            )
        if tool == "move_file":
            checkpoint = self.checkpoints.take(ws, [a["source"]])
            ws.rename(a["source"], a["destination"])
            moved = (
                [a["destination"]]
                + [p for p, _, _ in ws.walk(a["destination"], MAX_CHECKPOINT_FILES)]
                if ws.kind(a["destination"]) == "dir"
                else [a["destination"]]
            )
            self.checkpoints.record_after(ws, checkpoint, moved)
            return (
                {"moved": True},
                [
                    {"path": display(parts_of(a["source"])), "change": "moved_from"},
                    {"path": display(parts_of(a["destination"])), "change": "moved_to"},
                ],
                checkpoint,
                False,
            )
        if tool == "copy_file":
            if ws.kind(a["destination"]) != "absent":
                raise FsError("exists", "destination already exists")
            data = ws.read_bytes(a["source"], MAX_WRITE_BYTES)
            checkpoint = self.checkpoints.take(ws, [a["destination"]])
            ws.write_bytes(a["destination"], data, overwrite=False)
            self.checkpoints.record_after(ws, checkpoint, [a["destination"]])
            return (
                {"copied": len(data)},
                [
                    {
                        "path": display(parts_of(a["destination"])),
                        "after_sha256": sha256_bytes(data),
                        "change": "created",
                    }
                ],
                checkpoint,
                False,
            )
        if tool == "delete_file":
            if ws.kind(a["path"]) != "file":
                raise FsError("not_found", "file not found")
            checkpoint = self.checkpoints.take(ws, [a["path"]])
            ws.remove_file(a["path"])
            return (
                {"deleted": True},
                [{"path": display(parts_of(a["path"])), "change": "deleted"}],
                checkpoint,
                False,
            )
        if tool == "delete_directory":
            if ws.kind(a["path"]) != "dir":
                raise FsError("not_found", "folder not found")
            entries = list(ws.walk(a["path"], MAX_CHECKPOINT_FILES + 1))
            if entries and not a.get("recursive"):
                raise FsError("not_empty", "folder is not empty; set recursive=true to delete it")
            if any(kind in ("link", "other") for _, kind, _ in entries):
                raise PathRefused("folder contains a link or special file; not deleted")
            checkpoint = self.checkpoints.take(ws, [a["path"]])
            for path, kind, _ in sorted(entries, key=lambda e: -len(parts_of(e[0]))):
                if kind == "file":
                    ws.remove_file(path)
                else:
                    ws.remove_empty_dir(path)
            ws.remove_empty_dir(a["path"])
            return (
                {"deleted": True, "items": len(entries)},
                [{"path": display(parts_of(a["path"])), "change": "deleted"}],
                checkpoint,
                False,
            )
        raise ToolInputError(f"unknown tool: {tool}")

    def _search_content(self, ws: Workspace, a: dict[str, Any]):
        query = a["query"]
        try:
            pattern = re.compile(query if a.get("regex") else re.escape(query))
        except re.error:
            raise ToolInputError("invalid regular expression") from None
        names = a.get("glob")
        deadline = time.monotonic() + 30
        matches, truncated = [], False
        for path, kind, size in ws.walk(a.get("path", ""), MAX_SEARCH_FILES):
            if kind != "file" or (size or 0) > MAX_READ_BYTES:
                continue
            if names and not fnmatch.fnmatch(path.rsplit("/", 1)[-1], names):
                continue
            if time.monotonic() > deadline:
                truncated = True
                break
            try:
                text = ws.read_bytes(path, MAX_READ_BYTES).decode("utf-8")
            except (UnicodeDecodeError, FsError, PathRefused):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    matches.append({"path": path, "line": number, "text": line[:300]})
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        return {"matches": matches}, [], None, True
        return {"matches": matches}, [], None, truncated

    def rollback(self, workspace: str, checkpoint_id: str) -> dict[str, list[str]]:
        return self.checkpoints.rollback(self.workspace(workspace), checkpoint_id)
