"""Workspace-confined file operations (ADR-042).

Every path a tool receives is relative to a workspace root that the node's
owner allowed (LYCOSA_WORKSPACE_ROOTS). This module refuses anything that
could reach outside it:

- absolute paths, drive letters, UNC and device paths, `..`, NUL bytes,
  Windows alternate data streams and reserved device names;
- symlinks, junctions and other reparse points anywhere on the path (they
  are never followed, created or written through);
- destinations whose parent is not an existing directory inside the root.

On POSIX (Linux, macOS) operations walk the path with `openat`-style
directory file descriptors opened with O_NOFOLLOW, so a component swapped for
a symlink between check and use (TOCTOU) fails instead of escaping. Windows
has no dir_fd support in Python: there each component is checked with lstat
(including the reparse-point attribute) immediately before use, which narrows
but cannot fully close that race; this is a documented limitation.
"""

import hashlib
import os
import stat
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

MAX_PATH_CHARS = 1024
MAX_DEPTH = 64
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "CONIN$",
    "CONOUT$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
IS_WINDOWS = os.name == "nt"
POSIX_DIR_FD = (
    not IS_WINDOWS
    and os.open in os.supports_dir_fd
    and os.unlink in os.supports_dir_fd
    and os.rename in os.supports_dir_fd
    and hasattr(os, "O_NOFOLLOW")
    and hasattr(os, "O_DIRECTORY")
)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class PathRefused(Exception):
    """The path is outside the workspace or otherwise not allowed."""

    code = "path_refused"


class FsError(Exception):
    def __init__(self, code: str, message: str, detail: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail  # more for the model, not shown to the user


def parts_of(relative: str) -> tuple[str, ...]:
    """Validated components of a workspace-relative path ('' or '.' = root)."""
    if not isinstance(relative, str) or len(relative) > MAX_PATH_CHARS or "\x00" in relative:
        raise PathRefused("invalid path")
    text = relative.replace("\\", "/")
    if text.startswith("/") or (len(text) >= 2 and text[1] == ":") or text.startswith("//"):
        raise PathRefused("absolute paths are not allowed; use a path inside the workspace")
    parts = tuple(p for p in text.split("/") if p not in ("", "."))
    if len(parts) > MAX_DEPTH:
        raise PathRefused("path is too deep")
    for part in parts:
        if part == "..":
            raise PathRefused("'..' is not allowed")
        if ":" in part:
            raise PathRefused("':' is not allowed in a path (drives, streams)")
        stem = part.split(".")[0].upper()
        if stem in _WINDOWS_RESERVED or part.endswith((" ", ".")):
            raise PathRefused(f"{part!r} is not a valid file name")
        if min(part) < " ":
            raise PathRefused("control characters are not allowed in a path")
    return parts


def display(parts: tuple[str, ...]) -> str:
    return "/".join(parts) or "."


def _is_link(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Survey:
    """What a walk through a folder didn't look at, so that a search can say it."""

    skip: frozenset[str] = frozenset()  # names of folders that aren't entered
    deadline: float = float("inf")
    skipped: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    stopped: str | None = None  # "entries" or "time": the walk ended before the folder did


class Workspace:
    """One allowed root. All methods take workspace-relative paths."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        path = Path(root)
        if not path.is_absolute():
            raise ValueError("workspace roots must be absolute paths")
        resolved = path.resolve(strict=True)
        if not resolved.is_dir():
            raise ValueError(f"workspace root is not a directory: {root}")
        self.root = resolved

    # --- low-level, race-resistant access ------------------------------------------

    @contextmanager
    def _parent(self, parts: tuple[str, ...]) -> Iterator[tuple[int | None, Path]]:
        """Yield (dir_fd or None, parent path) for the parent of `parts`; every
        component must be a real directory (never a link)."""
        parent_parts = parts[:-1]
        if POSIX_DIR_FD:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
            fd = os.open(self.root, flags)
            try:
                for name in parent_parts:
                    try:
                        nxt = os.open(name, flags, dir_fd=fd)
                    except FileNotFoundError:
                        raise FsError("not_found", f"folder not found: {name}") from None
                    except (NotADirectoryError, OSError) as exc:
                        if isinstance(exc, OSError) and exc.errno not in (20, 40, 62):
                            raise
                        raise PathRefused(
                            f"{name!r} is not a folder (links are not followed)"
                        ) from None
                    os.close(fd)
                    fd = nxt
                yield fd, self.root.joinpath(*parent_parts)
            finally:
                os.close(fd)
        else:
            current = self.root
            for name in parent_parts:
                current = current / name
                try:
                    st = os.lstat(current)
                except FileNotFoundError:
                    raise FsError("not_found", f"folder not found: {name}") from None
                if _is_link(st) or not stat.S_ISDIR(st.st_mode):
                    raise PathRefused(f"{name!r} is not a folder (links are not followed)")
            yield None, current

    @contextmanager
    def _folder(self, parts: tuple[str, ...]) -> Iterator[int | Path]:
        """What `os.scandir` takes to list exactly this folder: on POSIX an open
        descriptor, reached without following a link that replaced it."""
        # as if there were one more part: its parent is the folder itself
        with self._parent((*parts, ".")) as (fd, path):
            yield fd if fd is not None else path

    def _lstat(self, dir_fd: int | None, parent: Path, name: str) -> os.stat_result | None:
        try:
            if dir_fd is not None:
                return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            return os.lstat(parent / name)
        except FileNotFoundError:
            return None

    def _target(self, relative: str, *, allow_root: bool = False) -> tuple[str, ...]:
        parts = parts_of(relative)
        if not parts and not allow_root:
            raise PathRefused("the workspace root itself cannot be used here")
        return parts

    # --- queries ------------------------------------------------------------------

    def kind(self, relative: str) -> str:
        """'file', 'dir', 'absent' (links/other are refused)."""
        parts = self._target(relative, allow_root=True)
        if not parts:
            return "dir"
        with self._parent(parts) as (fd, parent):
            st = self._lstat(fd, parent, parts[-1])
        if st is None:
            return "absent"
        if _is_link(st):
            raise PathRefused("links are not followed")
        if stat.S_ISDIR(st.st_mode):
            return "dir"
        if stat.S_ISREG(st.st_mode):
            return "file"
        raise PathRefused("only regular files and folders are supported")

    def is_dir(self, relative: str) -> bool:
        """False too when a folder above it isn't there."""
        try:
            return self.kind(relative) == "dir"
        except FsError as exc:
            if exc.code != "not_found":
                raise
            return False

    @contextmanager
    def open_file(
        self, relative: str, checked: dict[str, str] | None = None
    ) -> Iterator[tuple[BinaryIO, int]]:
        """A regular file, opened for reading, and its size. `checked`: for reading
        many files at once on Windows, the folders that were looked at just now and
        where they are; the file itself is looked at every time."""
        folder, _, name = relative.rpartition("/")
        if checked is not None and not POSIX_DIR_FD and folder in checked:
            parts = parts_of(name)
            if len(parts) != 1:
                raise PathRefused("not a file of this folder")
            place = checked[folder] + os.sep + parts[0]
            try:
                f, size = self._open_here(None, place)
            except FileNotFoundError:
                raise FsError("not_found", f"file not found: {relative}") from None
        else:
            parts = self._target(relative)
            with self._parent(parts) as (fd, parent):
                if checked is not None and fd is None:
                    checked[folder] = str(parent)
                place = parts[-1] if fd is not None else str(parent / parts[-1])
                try:
                    f, size = self._open_here(fd, place)
                except FileNotFoundError:
                    raise FsError("not_found", f"file not found: {display(parts)}") from None
        with f:
            yield f, size

    @staticmethod
    def _open_here(fd: int | None, place: str) -> tuple[BinaryIO, int]:
        st = os.lstat(place) if fd is None else os.stat(place, dir_fd=fd, follow_symlinks=False)
        if _is_link(st) or not stat.S_ISREG(st.st_mode):
            raise PathRefused("not a regular file (links are not followed)")
        if fd is None:
            return open(place, "rb"), st.st_size
        return os.fdopen(os.open(place, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), "rb"), st.st_size

    def read_bytes(self, relative: str, limit: int) -> bytes:
        with self.open_file(relative) as (f, size):
            if size > limit:
                raise FsError("too_large", f"file is larger than {limit} bytes")
            return f.read(limit + 1)[:limit]

    def iter_dir(self, relative: str) -> list[tuple[str, str, int | None]]:
        """(name, kind, size) for entries of a folder; links reported, not followed."""
        parts = self._target(relative, allow_root=True)
        if self.kind(relative) != "dir":
            raise FsError("not_a_folder", f"not a folder: {display(parts)}")
        out: list[tuple[str, str, int | None]] = []
        with self._folder(parts) as folder, os.scandir(folder) as it:
            for entry in it:
                st = entry.stat(follow_symlinks=False)
                if _is_link(st):
                    out.append((entry.name, "link", None))
                elif stat.S_ISDIR(st.st_mode):
                    out.append((entry.name, "dir", None))
                elif stat.S_ISREG(st.st_mode):
                    out.append((entry.name, "file", st.st_size))
                else:
                    out.append((entry.name, "other", None))
        return sorted(out)

    # --- mutations ----------------------------------------------------------------

    def write_bytes(self, relative: str, data: bytes, *, overwrite: bool) -> None:
        """Atomic write: a temporary file in the same folder, then rename."""
        parts = self._target(relative)
        name = parts[-1]
        with self._parent(parts) as (fd, parent):
            st = self._lstat(fd, parent, name)
            if st is not None:
                if _is_link(st) or not stat.S_ISREG(st.st_mode):
                    raise PathRefused("can only overwrite a regular file")
                if not overwrite:
                    raise FsError("exists", f"already exists: {display(parts)}")
            tmp = f".{name}.lycosa-{os.urandom(6).hex()}.tmp"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            mode = stat.S_IMODE(st.st_mode) if st is not None else 0o644
            if fd is not None:
                tfd = os.open(tmp, flags, mode, dir_fd=fd)
            else:
                tfd = os.open(parent / tmp, flags | getattr(os, "O_BINARY", 0), mode)
            try:
                with os.fdopen(tfd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                if fd is not None:
                    os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
                else:
                    os.replace(parent / tmp, parent / name)
            except BaseException:
                try:
                    if fd is not None:
                        os.unlink(tmp, dir_fd=fd)
                    else:
                        os.unlink(parent / tmp)
                except OSError:
                    pass
                raise

    def make_dir(self, relative: str, *, parents: bool) -> list[str]:
        """Create a folder (and missing parents when asked). Returns created paths."""
        parts = self._target(relative)
        created: list[str] = []
        for i in range(1, len(parts) + 1):
            sub = parts[:i]
            current = self.kind(display(sub))
            if current == "dir":
                continue
            if current == "file":
                raise FsError("exists", f"a file is in the way: {display(sub)}")
            if i < len(parts) and not parents:
                raise FsError("not_found", f"folder not found: {display(sub)}")
            with self._parent(sub) as (fd, parent):
                if fd is not None:
                    os.mkdir(sub[-1], 0o755, dir_fd=fd)
                else:
                    os.mkdir(parent / sub[-1], 0o755)
            created.append(display(sub))
        if not created:
            raise FsError("exists", f"already exists: {display(parts)}")
        return created

    def remove_file(self, relative: str) -> None:
        parts = self._target(relative)
        with self._parent(parts) as (fd, parent):
            st = self._lstat(fd, parent, parts[-1])
            if st is None:
                raise FsError("not_found", f"file not found: {display(parts)}")
            if _is_link(st) or not stat.S_ISREG(st.st_mode):
                raise PathRefused("not a regular file")
            if fd is not None:
                os.unlink(parts[-1], dir_fd=fd)
            else:
                os.unlink(parent / parts[-1])

    def remove_empty_dir(self, relative: str) -> None:
        parts = self._target(relative)
        with self._parent(parts) as (fd, parent):
            st = self._lstat(fd, parent, parts[-1])
            if st is None:
                raise FsError("not_found", f"folder not found: {display(parts)}")
            if _is_link(st) or not stat.S_ISDIR(st.st_mode):
                raise PathRefused("not a folder")
            try:
                if fd is not None:
                    os.rmdir(parts[-1], dir_fd=fd)
                else:
                    os.rmdir(parent / parts[-1])
            except OSError:
                raise FsError("not_empty", f"folder is not empty: {display(parts)}") from None

    def rename(self, source: str, destination: str) -> None:
        src, dst = self._target(source), self._target(destination)
        if dst[: len(src)] == src:
            raise FsError("invalid", "cannot move a folder into itself")
        if self.kind(destination) != "absent":
            raise FsError("exists", f"already exists: {display(dst)}")
        if self.kind(source) == "absent":
            raise FsError("not_found", f"not found: {display(src)}")
        with self._parent(src) as (sfd, sparent), self._parent(dst) as (dfd, dparent):
            if sfd is not None and dfd is not None:
                os.rename(src[-1], dst[-1], src_dir_fd=sfd, dst_dir_fd=dfd)
            else:
                os.rename(sparent / src[-1], dparent / dst[-1])

    def walk(
        self, relative: str, max_entries: int, survey: Survey | None = None
    ) -> Iterator[tuple[str, str, int | None]]:
        """Breadth-first (relative path, kind, size); links listed, never entered.
        With a `survey`, a folder that can't be read doesn't end the walk, and what
        wasn't looked at is written down there."""
        start = self._target(relative, allow_root=True)
        queue = deque([start])
        seen = 0
        while queue:
            current = queue.popleft()
            if survey is not None and time.monotonic() > survey.deadline:
                survey.stopped = "time"
                return
            try:
                entries = self.iter_dir(display(current))
            except (FsError, PathRefused, OSError):
                if survey is None or current == start:
                    raise
                survey.unread.append(display(current))
                continue
            for name, kind, size in entries:
                seen += 1
                if seen > max_entries:
                    if survey is not None:
                        survey.stopped = "entries"
                    return
                path = (*current, name)
                yield display(path), kind, size
                if kind != "dir":
                    continue
                if survey is not None and name in survey.skip:
                    survey.skipped.append(display(path))
                elif len(path) < MAX_DEPTH:
                    queue.append(path)
                elif survey is not None:
                    survey.unread.append(display(path))
