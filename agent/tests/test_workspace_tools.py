"""Workspace tools (ADR-042): confinement, every tool, approvals, checkpoints,
rollback and the agent API. Everything runs in a temporary folder."""

import json
import os
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from lycosa_agent.executor import create_app
from lycosa_agent.workspace.fs import PathRefused, Workspace, parts_of
from lycosa_agent.workspace.tools import (
    TOOLS,
    ToolRunner,
    sign_approval,
)

TOKEN = "agent-token-for-tests-0123456789"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")


@pytest.fixture
def root(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "src").mkdir()
    (ws / "src" / "app.py").write_text("print('hello')\n")
    (ws / "README.md").write_text("# Demo\nline two\n")
    return ws


@pytest.fixture
def outside(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET")
    return secret


@pytest.fixture
def runner(root, tmp_path):
    return ToolRunner([str(root)], TOKEN, tmp_path / "checkpoints")


def call(runner, root, tool, approve=False, call_id=None, **arguments):
    call_id = call_id or f"c-{tool}-{time.monotonic_ns()}"
    approval = None
    if approve:
        expires = int(time.time()) + 300
        approval = {
            "signature": sign_approval(
                TOKEN,
                call_id=call_id,
                tool=tool,
                arguments=arguments,
                workspace=str(root.resolve()),
                expires_at=expires,
            ),
            "expires_at": expires,
        }
    return runner.run(
        call_id=call_id,
        tool=tool,
        arguments=arguments,
        workspace=str(root.resolve()),
        approval=approval,
    )


# --- confinement ------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "../secret.txt",
        "src/../../secret.txt",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "\\\\server\\share\\x",
        "file.txt:stream",
        "CON",
        "nul.txt",
        "a\x00b",
        "trailing. ",
        "x" * 2000,
    ],
)
def test_paths_that_escape_or_are_invalid_are_refused(bad):
    with pytest.raises(PathRefused):
        parts_of(bad)


def test_backslashes_and_dots_are_normalised():
    assert parts_of("src\\app.py") == ("src", "app.py")
    assert parts_of("./src/./app.py") == ("src", "app.py")
    assert parts_of("") == ()


@posix_only
def test_symlinked_file_is_never_read_or_written(runner, root, outside):
    os.symlink(outside, root / "link.txt")
    read = call(runner, root, "read_file", path="link.txt")
    assert read.status == "failed" and read.error_code == "path_refused"
    write = call(
        runner, root, "create_file", approve=True, path="link.txt", content="x", overwrite=True
    )
    assert write.status == "failed"
    assert outside.read_text() == "TOP SECRET"


@posix_only
def test_symlinked_folder_in_the_middle_is_not_followed(runner, root, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, root / "escape")
    result = call(runner, root, "create_file", path="escape/new.txt", content="x")
    assert result.status == "failed" and result.error_code == "path_refused"
    assert not (elsewhere / "new.txt").exists()
    listed = call(runner, root, "list_directory")
    kinds = {e["path"]: e["kind"] for e in listed.result["entries"]}
    assert kinds["escape"] == "link"


def test_only_allowed_workspaces(runner, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    result = runner.run(call_id="c1", tool="list_directory", arguments={}, workspace=str(other))
    assert result.status == "failed" and result.error_code == "path_refused"


def test_relative_roots_are_rejected(tmp_path):
    with pytest.raises(ValueError):
        Workspace("relative/path")


# --- tools ------------------------------------------------------------------------


def test_read_list_and_search(runner, root):
    read = call(runner, root, "read_file", path="README.md")
    assert read.status == "succeeded" and read.result["content"].startswith("# Demo")
    listed = call(runner, root, "list_directory", depth=2)
    paths = {e["path"] for e in listed.result["entries"]}
    assert {"README.md", "src", "src/app.py"} <= paths
    found = call(runner, root, "search_files", pattern="*.py")
    assert [m["path"] for m in found.result["matches"]] == ["src/app.py"]
    grep = call(runner, root, "search_content", query="hello")
    assert grep.result["matches"][0] == {"path": "src/app.py", "line": 1, "text": "print('hello')"}
    bad_regex = call(runner, root, "search_content", query="(", regex=True)
    assert bad_regex.status == "failed" and bad_regex.error_code == "invalid_arguments"


def odd_name(folder, name):
    """A file whose name no tool may use. Windows makes `nul` only by its long path."""
    path = str(folder.resolve() / name)
    with open("\\\\?\\" + path if sys.platform == "win32" else path, "w") as file:
        file.write("hello")


def test_a_file_with_an_odd_name_does_not_hide_the_folder(runner, root):
    """`command > nul` in Git Bash leaves such a file. The whole list failed with it."""
    odd_name(root, "nul")
    odd_name(root / "src", "aux.txt")
    listed = call(runner, root, "list_directory", depth=2)
    assert listed.status == "succeeded", listed.error
    paths = [e["path"] for e in listed.result["entries"]]
    assert sorted(paths) == ["README.md", "nul", "src", "src/app.py", "src/aux.txt"]
    assert call(runner, root, "read_file", path="nul").error_code == "path_refused"
    found = call(runner, root, "search_content", query="hello")
    assert [m["path"] for m in found.result["matches"]] == ["src/app.py"]
    assert "2 that couldn't be read: nul, src/aux.txt" in found.result["left_out"]


def test_a_list_goes_as_deep_as_asked(runner, root):
    (root / "src/a/b").mkdir(parents=True)
    (root / "src/a/b/c.txt").write_text("x")

    def paths(**more):
        listed = call(runner, root, "list_directory", **more).result
        assert "not_read" not in listed
        return sorted(e["path"] for e in listed["entries"])

    assert paths() == ["README.md", "src"]
    assert paths(path="src") == ["src/a", "src/app.py"]
    assert paths(path="src", depth=2) == ["src/a", "src/a/b", "src/app.py"]


@posix_only
def test_a_list_names_a_folder_that_no_tool_may_enter(runner, root):
    (root / "a:b").mkdir()
    (root / "a:b" / "x.txt").write_text("x")
    listed = call(runner, root, "list_directory", depth=2)
    assert listed.status == "succeeded", listed.error
    assert "src/app.py" in {e["path"] for e in listed.result["entries"]}
    assert listed.result["not_read"] == ["a:b"]
    assert "not_read" not in call(runner, root, "list_directory").result


@pytest.mark.parametrize(
    "tool, more, code",
    [
        ("create_directory", {"path": "src"}, "exists"),
        ("create_directory", {"path": "src", "parents": True}, "exists"),
        ("create_file", {"path": "src", "content": "x"}, "path_refused"),
    ],
)
def test_a_folder_that_is_there_is_not_copied_first(
    runner, root, tmp_path, monkeypatch, tool, more, code
):
    """With 20,000 files in it, that took longer than the tool may take."""
    monkeypatch.setattr(runner.checkpoints, "take", lambda *_: pytest.fail("copied the folder"))
    refused = call(runner, root, tool, **more)
    assert refused.status == "failed" and refused.error_code == code, refused.error


def test_create_edit_move_copy_and_directories(runner, root):
    created = call(runner, root, "create_file", path="notes/todo.txt", content="a\n")
    assert created.status == "failed" and created.error_code == "not_found"  # no parent
    folder = call(runner, root, "create_directory", path="notes/deep", parents=True)
    assert folder.result["created"] == ["notes", "notes/deep"]
    created = call(runner, root, "create_file", path="notes/todo.txt", content="a\n")
    assert created.status == "succeeded"
    assert created.affected_paths[0]["change"] == "created"
    again = call(runner, root, "create_file", path="notes/todo.txt", content="b")
    assert again.error_code == "exists"
    edited = call(runner, root, "edit_file", path="notes/todo.txt", old_text="a", new_text="b")
    assert edited.status == "succeeded" and (root / "notes/todo.txt").read_text() == "b\n"
    stale = call(
        runner,
        root,
        "edit_file",
        path="notes/todo.txt",
        old_text="b",
        new_text="c",
        expected_sha256="0" * 64,
    )
    assert stale.error_code == "conflict"
    copied = call(runner, root, "copy_file", source="notes/todo.txt", destination="todo2.txt")
    assert copied.status == "succeeded" and (root / "todo2.txt").read_text() == "b\n"
    moved = call(runner, root, "move_file", source="todo2.txt", destination="notes/todo2.txt")
    assert moved.status == "succeeded" and (root / "notes/todo2.txt").exists()
    clash = call(runner, root, "move_file", source="notes/todo2.txt", destination="README.md")
    assert clash.error_code == "exists"
    into_self = call(runner, root, "move_file", source="notes", destination="notes/deep/x")
    assert into_self.status == "failed"


def test_edit_needs_one_exact_match(runner, root):
    (root / "dup.txt").write_text("x x")
    assert (
        call(runner, root, "edit_file", path="dup.txt", old_text="x", new_text="y").error_code
        == "no_unique_match"
    )
    assert (
        call(runner, root, "edit_file", path="dup.txt", old_text="zz", new_text="y").error_code
        == "no_unique_match"
    )


def test_unknown_tools_and_bad_arguments_are_refused(runner, root):
    assert (
        call(runner, root, "execute_command", command="rm -rf /").error_code == "invalid_arguments"
    )
    assert call(runner, root, "read_file").error_code == "invalid_arguments"
    assert (
        call(runner, root, "read_file", path="README.md", extra=1).error_code == "invalid_arguments"
    )
    assert call(runner, root, "read_file", path=5).error_code == "invalid_arguments"


def test_no_command_execution_tool_exists_yet():
    assert "execute_command" not in TOOLS


def test_edit_in_a_file_with_windows_line_ends(runner, root):
    """F-26: a model writes \\n, and Notepad, Excel and Git on Windows \\r\\n."""
    file = root / "till.py"
    file.write_bytes(b"def add(a, b):\r\n    return a - b\r\n\r\nprint(add(1, 2))\r\n")
    two = call(
        runner, root, "edit_file", path="till.py",
        old_text="def add(a, b):\n    return a - b", new_text="def add(a, b):\n    return a + b",
    )  # fmt: skip
    assert two.status == "succeeded", two.error
    grown = call(
        runner, root, "edit_file", path="till.py",
        old_text="    return a + b", new_text="    total = a + b\n    return total",
    )  # fmt: skip
    assert grown.status == "succeeded", grown.error
    exact = call(
        runner, root, "edit_file", path="till.py",
        old_text="total\r\n\r\nprint", new_text="total\r\n\r\n\r\nprint",
    )  # fmt: skip
    assert exact.status == "succeeded", exact.error
    assert file.read_bytes() == (
        b"def add(a, b):\r\n    total = a + b\r\n    return total\r\n\r\n\r\nprint(add(1, 2))\r\n"
    )
    runner.rollback(str(root.resolve()), exact.checkpoint_id)
    assert file.read_bytes().count(b"\r\n") == file.read_bytes().count(b"\n") == 5


def test_edit_leaves_other_line_ends_alone(runner, root):
    plain, mixed = root / "plain.txt", root / "mixed.txt"
    plain.write_bytes(b"a\nb\n")
    mixed.write_bytes(b"a\nb\r\nc\r\nd\n")
    edits = [("plain.txt", "a\nb", "a\nx\nb"), ("mixed.txt", "a\nb", "A\nB")]
    for path, old, new in [*edits, ("mixed.txt", "B\nc", "B\nC")]:
        done = call(runner, root, "edit_file", path=path, old_text=old, new_text=new)
        assert done.status == "succeeded", (path, old, done.error)
    assert plain.read_bytes() == b"a\nx\nb\n"
    assert mixed.read_bytes() == b"A\nB\r\nC\r\nd\n"


# --- approvals and rollback -------------------------------------------------------


def test_destructive_actions_need_a_matching_single_use_approval(runner, root):
    target = root / "README.md"
    denied = call(runner, root, "delete_file", path="README.md")
    assert denied.status == "denied" and target.exists()
    # an approval for another file does not cover this one
    expires = int(time.time()) + 300
    forged = runner.run(
        call_id="c-x",
        tool="delete_file",
        arguments={"path": "README.md"},
        workspace=str(root.resolve()),
        approval={
            "signature": sign_approval(
                TOKEN,
                call_id="c-x",
                tool="delete_file",
                arguments={"path": "src/app.py"},
                workspace=str(root.resolve()),
                expires_at=expires,
            ),
            "expires_at": expires,
        },
    )
    assert forged.status == "denied" and target.exists()
    expired = int(time.time()) - 1
    late = runner.run(
        call_id="c-late",
        tool="delete_file",
        arguments={"path": "README.md"},
        workspace=str(root.resolve()),
        approval={
            "signature": sign_approval(
                TOKEN,
                call_id="c-late",
                tool="delete_file",
                arguments={"path": "README.md"},
                workspace=str(root.resolve()),
                expires_at=expired,
            ),
            "expires_at": expired,
        },
    )
    assert late.status == "denied" and target.exists()
    ok = call(runner, root, "delete_file", approve=True, call_id="c-ok", path="README.md")
    assert ok.status == "succeeded" and not target.exists()
    replay = call(runner, root, "delete_file", approve=True, call_id="c-ok", path="README.md")
    assert replay.status == "denied"


def test_overwrite_counts_as_destructive(runner, root):
    denied = call(runner, root, "create_file", path="README.md", content="new", overwrite=True)
    assert denied.status == "denied"
    ok = call(
        runner, root, "create_file", approve=True, path="README.md", content="new", overwrite=True
    )
    assert ok.status == "succeeded" and (root / "README.md").read_text() == "new"


def test_rollback_restores_deleted_and_edited_files(runner, root):
    edit = call(runner, root, "edit_file", path="README.md", old_text="Demo", new_text="Changed")
    gone = call(runner, root, "delete_directory", approve=True, path="src", recursive=True)
    assert gone.status == "succeeded" and not (root / "src").exists()
    runner.rollback(str(root.resolve()), gone.checkpoint_id)
    assert (root / "src" / "app.py").read_text() == "print('hello')\n"
    runner.rollback(str(root.resolve()), edit.checkpoint_id)
    assert (root / "README.md").read_text() == "# Demo\nline two\n"


@pytest.mark.parametrize("change", ["edited", "overwritten", "deleted"])
def test_undo_keeps_what_the_user_wrote_later(runner, root, change):
    """F-22: Undo put the old text back over everything that came after."""
    if change == "edited":
        done = call(runner, root, "edit_file", path="README.md", old_text="Demo", new_text="bye")
    elif change == "overwritten":
        done = call(
            runner, root, "create_file", path="README.md", content="new\n", overwrite=True,
            approve=True,
        )  # fmt: skip
    else:
        done = call(runner, root, "delete_file", path="README.md", approve=True)
    assert done.status == "succeeded", done.error
    with open(root / "README.md", "a") as notes:
        notes.write("two hours of my own work\n")
    mine = (root / "README.md").read_text()
    outcome = runner.rollback(str(root.resolve()), done.checkpoint_id)
    assert outcome == {"restored": [], "removed": [], "conflicts": ["README.md"]}
    assert (root / "README.md").read_text() == mine


def test_undo_goes_back_step_by_step(runner, root):
    first = call(runner, root, "edit_file", path="README.md", old_text="Demo", new_text="one")
    second = call(runner, root, "edit_file", path="README.md", old_text="one", new_text="two")
    folder = str(root.resolve())
    assert runner.rollback(folder, first.checkpoint_id)["conflicts"] == ["README.md"]
    for step in (second, first, first):  # the last one again: nothing left to do
        assert runner.rollback(folder, step.checkpoint_id)["conflicts"] == []
    assert "Demo" in (root / "README.md").read_text()


def test_undo_of_a_move_never_loses_the_only_copy(runner, root):
    text = (root / "README.md").read_text()
    moved = call(runner, root, "move_file", source="README.md", destination="old.txt")
    (root / "README.md").write_text("a new file with the old name\n")
    outcome = runner.rollback(str(root.resolve()), moved.checkpoint_id)
    assert outcome == {"restored": [], "removed": [], "conflicts": ["README.md"]}
    assert (root / "old.txt").read_text() == text


def test_a_checkpoint_from_an_older_agent_is_careful(runner, root, tmp_path):
    done = call(runner, root, "edit_file", path="README.md", old_text="Demo", new_text="bye")
    manifest = next((tmp_path / "checkpoints").rglob(f"{done.checkpoint_id}/manifest.json"))
    data = json.loads(manifest.read_text())
    del data["left"]
    manifest.write_text(json.dumps(data))
    outcome = runner.rollback(str(root.resolve()), done.checkpoint_id)
    assert outcome["conflicts"] == ["README.md"] and "bye" in (root / "README.md").read_text()


def test_rollback_of_a_created_file_respects_later_edits(runner, root):
    created = call(runner, root, "create_file", path="new.txt", content="v1")
    (root / "new.txt").write_text("edited by the user")
    outcome = runner.rollback(str(root.resolve()), created.checkpoint_id)
    assert outcome["conflicts"] == ["new.txt"]
    assert (root / "new.txt").read_text() == "edited by the user"  # never clobbered
    created2 = call(runner, root, "create_file", path="other.txt", content="v1")
    outcome = runner.rollback(str(root.resolve()), created2.checkpoint_id)
    assert outcome["removed"] == ["other.txt"] and not (root / "other.txt").exists()


def test_non_recursive_delete_refuses_a_full_folder(runner, root):
    result = call(runner, root, "delete_directory", approve=True, path="src")
    assert result.error_code == "not_empty" and (root / "src").exists()


# --- agent API --------------------------------------------------------------------


class _Adapter:
    async def list_models(self):
        return []


def test_api_requires_token_and_enabled_roots(runner, root):
    off = TestClient(create_app(_Adapter(), token=TOKEN))
    assert off.get("/tools", headers={"X-Agent-Token": TOKEN}).status_code == 404
    app = TestClient(create_app(_Adapter(), token=TOKEN, tools=runner))
    assert app.get("/tools").status_code == 401
    listed = app.get("/tools", headers={"X-Agent-Token": TOKEN}).json()
    assert listed["workspaces"] == [str(root.resolve())]
    assert listed["commands"]["available"] is False
    response = app.post(
        "/tools/execute",
        headers={"X-Agent-Token": TOKEN},
        json={
            "call_id": "api-1",
            "tool": "read_file",
            "arguments": {"path": "README.md"},
            "workspace": str(root.resolve()),
        },
    )
    assert response.status_code == 200 and response.json()["status"] == "succeeded"
    created = app.post(
        "/tools/execute",
        headers={"X-Agent-Token": TOKEN},
        json={
            "call_id": "api-2",
            "tool": "create_file",
            "arguments": {"path": "x.txt", "content": "1"},
            "workspace": str(root.resolve()),
        },
    ).json()
    undone = app.post(
        "/tools/rollback",
        headers={"X-Agent-Token": TOKEN},
        json={"workspace": str(root.resolve()), "checkpoint_id": created["checkpoint_id"]},
    )
    assert undone.status_code == 200 and not (root / "x.txt").exists()


@posix_only
def test_git_status_and_diff_never_run_repository_programs(runner, root, tmp_path):
    import shutil
    import subprocess

    if shutil.which("git") is None:
        pytest.skip("git not installed")
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    subprocess.run(["git", "init", "-q", str(root)], check=True, env=env)
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, env=env)
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "i"],
        check=True,
        env=env,
    )
    (root / "README.md").write_text("changed\n")  # an unstaged change to a tracked file
    # only now plant programs in the repository's own config
    marker = tmp_path / "pwned"
    hook = tmp_path / "hook.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    hook.chmod(0o755)
    for key in (
        "core.fsmonitor",
        "diff.external",
        "core.pager",
        "filter.evil.clean",
        "filter.evil.smudge",
        "filter.my.odd.name.clean",
    ):
        subprocess.run(["git", "-C", str(root), "config", key, str(hook)], check=True, env=env)
    # a clean filter is a program git runs while diffing the working tree
    (root / ".gitattributes").write_text("* filter=evil\n")
    status = call(runner, root, "git_status")
    assert status.status == "succeeded", status.error
    assert "README.md" in status.result["status"]
    diff = call(runner, root, "git_diff")
    assert diff.status == "succeeded", diff.error
    assert "changed" in diff.result["diff"]
    assert not marker.exists()  # the repository's own programs never ran


# --- something else changes the folder meanwhile (races) -------------------------------


@posix_only
def test_a_folder_swapped_after_the_check_is_not_listed(root, tmp_path, monkeypatch):
    """The check says "a folder"; before it is opened, it becomes a link to a
    place outside the workspace."""
    private = tmp_path / "private"
    private.mkdir()
    (private / "salary.txt").write_text("x")
    ws = Workspace(root)
    check = Workspace.kind

    def swap_after(self, relative):
        found = check(self, relative)
        if relative == "src" and not (root / "src").is_symlink():
            (root / "src").rename(root / "was-src")
            (root / "src").symlink_to(private)
        return found

    monkeypatch.setattr(Workspace, "kind", swap_after)
    with pytest.raises(PathRefused):
        ws.iter_dir("src")


@posix_only
def test_nothing_escapes_while_a_folder_is_swapped_again_and_again(runner, root, tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    (private / "app.py").write_text("TOP SECRET")
    before = sorted(p.name for p in private.iterdir())
    stop = threading.Event()

    def swap():
        while not stop.is_set():
            (root / "src").rename(root / "real")
            (root / "src").symlink_to(private)
            (root / "src").unlink()
            (root / "real").rename(root / "src")

    swapper = threading.Thread(target=swap)
    swapper.start()
    try:
        seen, until = [], time.monotonic() + 2
        number = 0
        while time.monotonic() < until:
            number += 1
            seen.append(call(runner, root, "read_file", path="src/app.py"))
            seen.append(call(runner, root, "search_content", query="SECRET"))
            call(runner, root, "create_file", path=f"src/new{number}.txt", content="x")
            call(runner, root, "delete_file", path=f"src/new{number}.txt", approve=True)
            call(runner, root, "delete_file", path="src/app.py", approve=True)
            call(runner, root, "create_file", path="src/app.py", content="print('hello')\n")
    finally:
        stop.set()
        swapper.join()
    assert number > 20 and any(r.status == "succeeded" for r in seen)
    assert "SECRET" not in repr([r.result for r in seen if r.status == "succeeded"])
    assert sorted(p.name for p in private.iterdir()) == before
    assert (private / "app.py").read_text() == "TOP SECRET"


@pytest.mark.skipif(sys.platform != "win32", reason="junctions exist on Windows only")
def test_a_junction_out_of_the_workspace_is_never_followed(runner, root, tmp_path):
    """A junction needs no special rights, unlike a symlink on Windows."""
    import _winapi

    private = tmp_path / "private"
    private.mkdir()
    (private / "salary.txt").write_text("TOP SECRET")
    _winapi.CreateJunction(str(private), str(root / "out"))
    for tool, arguments in (
        ("read_file", {"path": "out/salary.txt"}),
        ("list_directory", {"path": "out"}),
        ("create_file", {"path": "out/new.txt", "content": "x"}),
        ("edit_file", {"path": "out/salary.txt", "old_text": "TOP", "new_text": "x"}),
        ("create_directory", {"path": "out/new"}),
        ("move_file", {"source": "README.md", "destination": "out/README.md"}),
        ("copy_file", {"source": "out/salary.txt", "destination": "copy.txt"}),
        ("delete_file", {"path": "out/salary.txt"}),
        ("delete_directory", {"path": "out", "recursive": True}),
    ):
        result = call(runner, root, tool, approve=True, **arguments)
        assert result.status == "failed", (tool, result)
    found = call(runner, root, "search_content", query="SECRET")
    assert found.result["matches"] == []
    assert [p.name for p in private.iterdir()] == ["salary.txt"]
    assert (private / "salary.txt").read_text() == "TOP SECRET"


def test_search_files_takes_the_name_models_use(runner, root):
    by_pattern = call(runner, root, "search_files", pattern="*.py")
    by_glob = call(runner, root, "search_files", glob="*.py")
    assert by_glob.status == "succeeded" and by_glob.result == by_pattern.result
    both = call(runner, root, "search_files", glob="*.py", pattern="*.md")
    assert both.status == "failed" and "glob" in both.error
