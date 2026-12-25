"""An agent's own copy of a Git project (ADR-061).

Agents that work in one folder at the same time can overwrite each other. With
a copy of its own, a Git worktree on a branch of its own, each one works alone,
and its work comes back to the folder when the user merges it.

- The copies are kept in this computer's Lycosa folder, never in the project.
  The tools treat a copy like the allowed folder it was made from, and only
  while that folder is still allowed.
- A copy starts from the folder's last commit. Before each turn it takes over
  what is new there, and the work of the agents this one builds on. Where both
  changed the same lines, Git's conflict marks stay in the copy for the agent
  to solve; the user's folder never gets them.
- Lycosa commits an agent's work to its branch. Nothing is pushed.

Git runs without anything the repository could make it start: no hooks, no
filter or merge programs, no signing. Its folder for the copy is remembered
here and not read from the copy, where an agent could change it.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from lycosa_agent.workspace.fs import FsError, Workspace
from lycosa_agent.workspace.shell import _strip_verbatim

GIT_SECONDS = 100
MAX_NEW_FILES = 5000
MAX_NEW_BYTES = 200 * 1024 * 1024
MAX_FILES_SHOWN = 500
MAX_DIFF_CHARS, MAX_DIFFS_CHARS = 20_000, 200_000  # of one file, of all together
MAX_MARK_SCAN_BYTES = 5 * 1024 * 1024
BRANCH = re.compile(r"lycosa/[\w-]{1,80}/[\w-]{1,80}")
_MARKS = re.compile(rb"^(<{7}|>{7}) ", re.M)
_CHANGES = {"A": "created", "D": "deleted", "M": "modified", "R": "renamed", "T": "modified"}


@dataclass
class Copy:
    """One agent's copy, as remembered in `<key>.json` next to it."""

    id: str  # of the agent, on the controller
    root: str  # the allowed folder it was made from
    path: str
    branch: str
    git_dir: str
    created_at: int


class _GitFailed(Exception):
    def __init__(self, code: int, output: str) -> None:
        super().__init__(output)
        self.code, self.output = code, output

    def last_line(self) -> str:
        lines = [line for line in self.output.strip().splitlines() if line.strip()]
        return lines[-1].removeprefix("fatal: ").removeprefix("error: ") if lines else "Git failed"


def git_path(path: str | Path) -> str:
    """Git doesn't take Windows' `\\\\?\\` form."""
    return _strip_verbatim(str(path))


class _Git:
    """Git in one folder. Everything the repository's own configuration could
    make it run is off."""

    def __init__(self, folder: str | Path, git_dir: str | None = None) -> None:
        if shutil.which("git") is None:
            raise FsError("unavailable", "Git is not installed on this computer")
        self.folder = git_path(folder)
        home = str(Path.home())
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": home,  # the user's own name, email and settings
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "LC_ALL": "C",
        }
        for name in ("SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "USERPROFILE"):
            if name in os.environ:
                self.env[name] = os.environ[name]
        if git_dir is not None:
            self.env |= {"GIT_DIR": git_dir, "GIT_WORK_TREE": self.folder}
        settings = self._settings()
        self.has_user = "user.name" in settings and "user.email" in settings
        self.options = [
            *("-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull),
            *("-c", "commit.gpgsign=false", "-c", "submodule.recurse=false"),
            *("-c", "core.longpaths=true", "-c", "core.quotepath=false"),
            *("-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "rerere.enabled=false"),
            *("-c", "merge.conflictStyle=merge", "-c", "core.pager=cat"),
            *_without_programs(settings),
        ]

    def _start(self, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                ["git", "-C", self.folder, *args],
                capture_output=True,
                timeout=GIT_SECONDS,
                env=env,
                check=False,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise FsError("timeout", "Git took too long") from None

    def _settings(self) -> dict[str, str]:
        """The user's and the project's settings, in one call. Of the system's
        file only the line endings count: Git for Windows keeps them there, and
        its other settings name programs."""
        env = {k: v for k, v in self.env.items() if k != "GIT_CONFIG_NOSYSTEM"}
        listed = self._start(["config", "--null", "--show-scope", "--list"], env)
        if listed.returncode != 0:  # Git before 2.26
            listed = self._start(["config", "--null", "--list"], self.env)
            return dict(map(_setting, _records(listed.stdout.decode("utf-8", "replace"))))
        parts = _records(listed.stdout.decode("utf-8", "replace"))
        system: dict[str, str] = {}
        own: dict[str, str] = {}
        for scope, record in zip(parts[::2], parts[1::2], strict=False):
            key, value = _setting(record)
            (system if scope == "system" else own)[key] = value
        endings = {k: system[k] for k in ("core.autocrlf", "core.eol") if k in system}
        return {**endings, **own}

    def run(self, *args: str, index: str | None = None) -> str:
        env = {**self.env, "GIT_INDEX_FILE": index} if index else self.env
        out = self._start([*self.options, *args], env)
        if out.returncode != 0:
            text = (out.stderr or out.stdout).decode("utf-8", "replace")
            raise _GitFailed(out.returncode, text)
        return out.stdout.decode("utf-8", "replace")

    def ok(self, *args: str) -> bool:
        try:
            self.run(*args)
        except _GitFailed:
            return False
        return True

    def line(self, *args: str) -> str | None:
        try:
            return self.run(*args).strip() or None
        except _GitFailed:
            return None

    def _who(self) -> list[str]:
        """A name for the commits of somebody who never told Git theirs."""
        if self.has_user:
            return []
        return ["-c", "user.name=Lycosa", "-c", "user.email=lycosa@localhost"]

    def commit(self, message: str) -> None:
        self.run(
            *self._who(), "commit", "--quiet", "--no-verify", "--allow-empty-message", "-m", message
        )

    def merge(self, commit: str, message: str, *options: str) -> None:
        self.run(*self._who(), "merge", "--quiet", "--no-verify", *options, "-m", message, commit)


def _records(text: str) -> list[str]:
    return [r for r in text.split("\0") if r]


def _setting(record: str) -> tuple[str, str]:
    key, _, value = record.partition("\n")
    return key, value


def _without_programs(settings: dict[str, str]) -> list[str]:
    """Filters and merge drivers are programs that a repository names. The line
    endings are said again, because the system's file is not read later."""
    options: list[str] = []
    for key in ("core.autocrlf", "core.eol"):
        if key in settings:
            options += ["-c", f"{key}={settings[key]}"]
    for name in sorted({k.rsplit(".", 1)[0] for k in settings if k.count(".") >= 2}):
        if name.startswith("filter."):
            for kind in ("clean", "smudge", "process"):
                options += ["-c", f"{name}.{kind}="]
            options += ["-c", f"{name}.required=false"]
        elif name.startswith("merge."):
            # Git's own way to merge a text file, with marks where it can't
            own = "git merge-file --marker-size=%L %A %O %B"
            options += ["-c", f"{name}.driver={own}"]
    return options


def _names(files: list[str], most: int = 5) -> str:
    more = f" and {len(files) - most} more" if len(files) > most else ""
    return ", ".join(files[:most]) + more


class Worktrees:
    def __init__(self, base: Path, workspace: Callable[[str], Workspace]) -> None:
        self.base = base
        self._workspace = workspace  # an allowed folder, or it refuses
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # --- which copies there are ------------------------------------------------------

    def _file(self, root: Path, agent: str) -> Path:
        key = hashlib.sha256(f"{root}|{agent}".encode()).hexdigest()[:12]
        return self.base / f"{key}.json"

    def _find(self, root: Path, agent: str) -> Copy | None:
        try:
            copy = Copy(**json.loads(self._file(root, agent).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None
        if not Path(copy.path).is_dir() or not Path(copy.git_dir).is_dir():
            return None  # removed by hand
        return copy

    def path_of(self, workspace: str, agent: str) -> Path | None:
        copy = self._find(self._workspace(workspace).root, agent)
        return Path(copy.path) if copy else None

    def folder(self, path: str) -> Workspace | None:
        """The copy at this path, while the folder it came from is allowed."""
        file = self.base / f"{Path(path).name}.json"
        try:
            copy = Copy(**json.loads(file.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None
        if copy.path != path:
            return None
        self._workspace(copy.root)
        try:
            return Workspace(copy.path)
        except (OSError, ValueError):
            raise FsError("not_found", "this agent's copy of the project is gone") from None

    @contextmanager
    def _alone(self, root: Path):
        """One change at a time in a project: its copies share one repository."""
        with self._guard:
            lock = self._locks.setdefault(str(root), threading.Lock())
        with lock:
            try:
                yield
            except _GitFailed as exc:
                raise FsError("git_failed", f"Git: {exc.last_line()}") from None

    def _copy(self, root: Path, agent: str) -> Copy:
        copy = self._find(root, agent)
        if copy is None:
            raise FsError("no_copy", "This agent has no copy of the project yet")
        return copy

    # --- the user's folder -----------------------------------------------------------

    def _project(self, root: Path) -> _Git:
        git = _Git(root)
        top = git.line("rev-parse", "--show-toplevel")
        if top is None:
            raise FsError(
                "not_a_project",
                "This folder is not a Git project, so an agent can't have its own copy of it. "
                "Run git init in it and make a first commit, or let the agent work in the folder.",
            )
        if not os.path.samefile(top, git.folder):
            raise FsError(
                "inside_a_project",
                f"This folder is only a part of the Git project {top}. To give an agent its own "
                "copy, allow the project's main folder.",
            )
        if git.line("rev-parse", "--verify", "--quiet", "HEAD^{commit}") is None:
            raise FsError(
                "no_commit",
                "This Git project has no commit yet. Make a first commit, then try again.",
            )
        return git

    # --- one agent's copy --------------------------------------------------------------

    def open(self, workspace: str, agent: str, branch: str, builds_on: list[str]) -> dict[str, Any]:
        """The agent's copy, made if needed, with what is new in the folder and
        in the copies of the agents it builds on."""
        root = self._workspace(workspace).root
        if not BRANCH.fullmatch(branch):
            raise FsError("invalid_arguments", "invalid branch name")
        with self._alone(root):
            project = self._project(root)
            copy, created = self._find(root, agent), False
            if copy is None:
                copy, created = self._make(root, project, agent, branch), True
            git = _Git(copy.path, copy.git_dir)
            self._save(git, "Work in progress")
            sources = [("the folder", project.run("rev-parse", "HEAD").strip())]
            for other in builds_on:
                if (theirs := self._find(root, other)) is not None:
                    their_git = _Git(theirs.path, theirs.git_dir)
                    self._save(their_git, "Work in progress")
                    sources.append((theirs.branch, their_git.run("rev-parse", "HEAD").strip()))
            took, conflicts = [], []
            for name, commit in sources:
                if git.ok("merge-base", "--is-ancestor", commit, "HEAD"):
                    continue
                conflicts += self._take(git, name, commit)
                took.append(name)
            return {
                "path": copy.path,
                "branch": copy.branch,
                "created": created,
                "took": took,
                "conflicts": sorted(set(conflicts) | set(self._marked(project, git))),
            }

    def _make(self, root: Path, project: _Git, agent: str, branch: str) -> Copy:
        self.base.mkdir(parents=True, exist_ok=True, mode=0o700)
        file = self._file(root, agent)
        path = self.base.resolve() / file.stem
        if path.exists():  # left over, and Git doesn't know it: keep it, out of the way
            path.rename(path.with_name(f"{path.name}-old-{int(time.time())}"))
        project.run("worktree", "prune")
        target = git_path(path)
        if project.ok("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
            project.run("worktree", "add", "--quiet", target, branch)  # its earlier work
        else:
            project.run("worktree", "add", "--quiet", "-b", branch, target, "HEAD")
        git_dir = _Git(path).run("rev-parse", "--absolute-git-dir").strip()
        copy = Copy(agent, str(root), str(path), branch, git_dir, int(time.time()))
        file.write_text(json.dumps(asdict(copy)), encoding="utf-8")
        return copy

    def _save(self, git: _Git, message: str) -> bool:
        """Commit what changed. False when nothing did."""
        if not git.run("status", "--porcelain", "-z").strip("\0"):
            return False
        self._check_new_files(git)
        git.run("add", "--all")
        if git.ok("diff", "--cached", "--quiet"):
            return False
        git.commit(message)
        return True

    def _check_new_files(self, git: _Git) -> None:
        new = _records(git.run("ls-files", "--others", "--exclude-standard", "-z"))
        size = 0
        for name in new[: MAX_NEW_FILES + 1]:
            try:
                size += os.lstat(os.path.join(git.folder, name)).st_size
            except OSError:
                continue
        if len(new) > MAX_NEW_FILES or size > MAX_NEW_BYTES:
            folders = [n.split("/", 1)[0] for n in new if "/" in n]
            most = max(set(folders), key=folders.count) if folders else new[0]
            raise FsError(
                "too_large",
                f"The agent's copy has {len(new):,} new files ({size // 2**20:,} MB), most of them "
                f"in {most}. Add that folder to .gitignore, or they would all go into the project.",
            )

    def _take(self, git: _Git, name: str, commit: str) -> list[str]:
        """Bring another commit into the copy. Returns the files where both
        changed the same lines; the marks in them are committed too, so that
        the next one can still be brought in."""
        try:
            git.merge(commit, f"Take over {name}")
            return []
        except _GitFailed:
            files = _records(git.run("diff", "--name-only", "--diff-filter=U", "-z"))
            if not files:
                if git.line("rev-parse", "--verify", "--quiet", "MERGE_HEAD"):
                    git.run("merge", "--abort")
                raise
        git.run("add", "--all")
        git.commit(f"Take over {name}, with conflicts to solve")
        return files

    def _marked(self, project: _Git, git: _Git) -> list[str]:
        """The changed files that still have Git's conflict marks in them."""
        base = git.line("merge-base", project.run("rev-parse", "HEAD").strip(), "HEAD")
        if base is None:
            return []
        marked = []
        for name in _records(git.run("diff", "--name-only", "--diff-filter=d", "-z", base)):
            path = os.path.join(git.folder, name)
            try:
                if os.path.islink(path) or os.path.getsize(path) > MAX_MARK_SCAN_BYTES:
                    continue
                with open(path, "rb") as f:
                    if len(set(_MARKS.findall(f.read()))) == 2:
                        marked.append(name)
            except OSError:
                continue
        return marked

    def save(self, workspace: str, agent: str, message: str) -> dict[str, Any]:
        root = self._workspace(workspace).root
        with self._alone(root):
            copy = self._copy(root, agent)
            return {"saved": self._save(_Git(copy.path, copy.git_dir), message)}

    def status(self, workspace: str, agent: str) -> dict[str, Any]:
        """What the agent changed since the folder's last commit it knows."""
        root = self._workspace(workspace).root
        with self._alone(root):
            copy = self._copy(root, agent)
            project, git = self._project(root), _Git(copy.path, copy.git_dir)
            head = project.run("rev-parse", "HEAD").strip()
            base = git.run("merge-base", head, "HEAD").strip()
            self._check_new_files(git)
            with tempfile.TemporaryDirectory(prefix="lycosa-index-") as tmp:
                # its work as it is now, without touching what it has staged
                index = os.path.join(tmp, "index")
                # with its time: Git trusts a file of the same size and second only
                # when the index is newer than the file
                shutil.copy2(os.path.join(copy.git_dir, "index"), index)
                git.run("add", "--all", index=index)
                now = git.run("write-tree", index=index).strip()
            files = self._files(git, base, now)
            return {
                "path": copy.path,
                "branch": copy.branch,
                "into": project.line("symbolic-ref", "--quiet", "--short", "HEAD"),
                "files": files[:MAX_FILES_SHOWN],
                "file_count": len(files),
                "conflicts": self._marked(project, git),
                # changes in the user's folder that no commit has: the copy misses them
                "uncommitted": len(
                    _records(project.run("status", "--porcelain", "-z", "--no-renames"))
                ),
            }

    def _files(self, git: _Git, base: str, now: str) -> list[dict[str, Any]]:
        between = ["--no-ext-diff", "--no-textconv", "--find-renames", base, now]
        names = _records(git.run("diff", "--name-status", "-z", *between))
        files: list[dict[str, Any]] = []
        while names:
            kind = names.pop(0)
            old = names.pop(0)
            new = names.pop(0) if kind[0] in "RC" else old
            files.append({"path": new, "change": _CHANGES.get(kind[0], "modified")})
            if new != old:
                files[-1]["from"] = old
        text = git.run("diff", "--no-color", *between)
        parts = re.split(r"^diff --git .*\n", text, flags=re.M)[1:]
        left = MAX_DIFFS_CHARS
        for file, part in zip(files, parts, strict=False):
            start = part.find("@@")
            lines = part[start:].splitlines() if start >= 0 else []
            file["added"] = sum(1 for x in lines if x.startswith("+"))
            file["removed"] = sum(1 for x in lines if x.startswith("-"))
            shown = "\n".join(lines)[: min(MAX_DIFF_CHARS, max(left, 0))]
            left -= len(shown)
            file["diff"] = shown  # empty for a picture or another binary file
        return files

    def merge(self, workspace: str, agent: str, message: str) -> dict[str, Any]:
        """Bring the agent's work into the user's folder, as one merge commit on
        the branch that is open there. What is new in the folder goes into the
        copy first, so a conflict shows up in the copy and never in the folder."""
        root = self._workspace(workspace).root
        with self._alone(root):
            copy = self._copy(root, agent)
            project, git = self._project(root), _Git(copy.path, copy.git_dir)
            into = project.line("symbolic-ref", "--quiet", "--short", "HEAD")
            if into is None:
                raise FsError("no_branch", "Your folder is not on a branch. Switch to one first.")
            if self._in_between(project):
                raise FsError(
                    "in_between", "Your folder is in the middle of a merge or rebase. Finish it."
                )
            self._save(git, message)
            head = project.run("rev-parse", "HEAD").strip()
            both: list[str] = []
            if not git.ok("merge-base", "--is-ancestor", head, "HEAD"):
                both = self._take(git, "the folder", head)
            marked = self._marked(project, git)
            if whole := sorted(set(both) - set(marked)):
                raise FsError(
                    "conflict",
                    f"Both your folder and this agent changed {_names(whole)}, and Git can't join "
                    "the two versions. Your folder is unchanged; look at the version in the "
                    "agent's copy, then merge again to use that one.",
                )
            if marked:
                raise FsError(
                    "conflict",
                    f"Both your folder and this agent changed the same lines in {_names(marked)}. "
                    "Your folder is unchanged. Ask the agent to solve the conflicts in its copy, "
                    "then merge again.",
                )
            work = git.run("rev-parse", "HEAD").strip()
            files = _records(git.run("diff", "--name-only", "-z", head, work))
            if not files:
                return {"merged": False, "into": into, "files": 0}
            try:
                project.merge(work, message, "--no-ff")
            except _GitFailed as exc:
                if project.line("rev-parse", "--verify", "--quiet", "MERGE_HEAD"):
                    project.run("merge", "--abort")
                mine = [x.strip() for x in exc.output.splitlines() if x.startswith("\t")]
                if not mine:
                    raise
                raise FsError(
                    "uncommitted",
                    f"Your folder has changes in {_names(mine)} that are not committed, and this "
                    "agent changed the same files. Commit or undo yours, then merge again.",
                ) from None
            commit = project.run("rev-parse", "HEAD").strip()
            return {"merged": True, "into": into, "files": len(files), "commit": commit}

    @staticmethod
    def _in_between(project: _Git) -> bool:
        folder = Path(project.run("rev-parse", "--absolute-git-dir").strip())
        return any((folder / x).exists() for x in ("MERGE_HEAD", "rebase-merge", "rebase-apply"))

    def remove(self, workspace: str, agent: str, discard: bool) -> dict[str, Any]:
        """Remove the copy. Work that isn't in the folder yet stays on its
        branch, unless the user throws it away (`discard`)."""
        root = self._workspace(workspace).root
        with self._alone(root):
            copy = self._find(root, agent)
            if copy is None:
                self._file(root, agent).unlink(missing_ok=True)
                return {"removed": False, "kept_branch": None}
            project, git = _Git(root), _Git(copy.path, copy.git_dir)
            if not discard:
                self._save(git, "Work in progress")
            work = git.run("rev-parse", "HEAD").strip()
            # forgotten first: a copy that is only half removed must not look
            # like an agent that deleted files
            self._file(root, agent).unlink(missing_ok=True)
            try:
                project.run("worktree", "remove", "--force", "--force", git_path(copy.path))
            except _GitFailed:  # Windows: a program still has a file open
                shutil.rmtree(copy.path, ignore_errors=True)
                project.run("worktree", "prune")
            if discard or project.ok("merge-base", "--is-ancestor", work, "HEAD"):
                project.ok("branch", "--quiet", "-D", copy.branch)
                return {"removed": True, "kept_branch": None}
            return {"removed": True, "kept_branch": self._keep(project, copy.branch, work)}

    @staticmethod
    def _keep(project: _Git, branch: str, work: str) -> str:
        """The branch that holds this work. Usually it does already; an agent
        may have switched its copy to another one."""
        if project.ok("merge-base", "--is-ancestor", work, f"refs/heads/{branch}"):
            return branch
        if project.ok("merge-base", "--is-ancestor", f"refs/heads/{branch}", work):
            project.run("update-ref", f"refs/heads/{branch}", work)
            return branch
        branch = f"{branch}-{work[:7]}"
        project.run("branch", "--quiet", "--force", branch, work)
        return branch
