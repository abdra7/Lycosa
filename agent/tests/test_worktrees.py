"""An agent's own copy of a Git project (ADR-061): real Git repositories in a
temporary folder, through the agent's API where it matters."""

import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lycosa_agent.executor import create_app
from lycosa_agent.workspace import worktrees
from lycosa_agent.workspace.tools import ToolRunner, sign_approval

TOKEN = "agent-token-for-tests-0123456789"
A, B, C = (str(uuid.UUID(int=n)) for n in (1, 2, 3))
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs Git")


def git(folder, *args):
    out = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def write(folder, name, text):
    path = os.path.join(str(folder), name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="\n", encoding="utf-8") as f:
        f.write(text)


def read(folder, name):
    with open(os.path.join(str(folder), name), encoding="utf-8") as f:
        return f.read()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Git's user settings come from an empty home folder."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    (tmp_path / "home").mkdir()


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "shop"
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Sara")
    git(folder, "config", "user.email", "sara@example.com")
    write(folder, "app.py", "one\ntwo\nthree\n")
    write(folder, "README.md", "# Shop\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "first")
    return folder


class Agent:
    """The agent's API as the controller calls it."""

    def __init__(self, root, tmp_path, **options):
        self.root = str(root.resolve())
        self.runner = ToolRunner([str(root)], TOKEN, tmp_path / "state" / "checkpoints", **options)
        app = create_app(None, TOKEN, tools=self.runner)
        self.client = TestClient(app, headers={"X-Agent-Token": TOKEN})

    def __call__(self, action, agent=A, expect=200, signed=None, **fields):
        body = {"call_id": f"w-{time.monotonic_ns()}", "action": action, "agent": agent}
        body |= {"workspace": self.root, **fields}
        if signed is None:
            signed = action == "merge" or bool(fields.get("discard"))
        if signed:
            arguments = {"agent": agent} | (
                {"message": fields.get("message", "Work of an agent")}
                if action == "merge"
                else {"discard": True}
            )
            expires = int(time.time()) + 300
            signature = sign_approval(
                TOKEN,
                call_id=body["call_id"],
                tool=f"worktree_{action}",
                arguments=arguments,
                workspace=self.root,
                expires_at=expires,
            )
            body["approval"] = {"signature": signature, "expires_at": expires}
        answer = self.client.post("/tools/worktree", json=body)
        assert answer.status_code == expect, answer.text
        return answer.json() if expect == 200 else answer.json()["detail"]

    def open(self, agent=A, name="backend", builds_on=(), **kw):
        return self("open", agent, branch=f"lycosa/flow/{name}", builds_on=list(builds_on), **kw)

    def tool(self, folder, tool, **arguments):
        result = self.runner.run(
            call_id=f"t-{time.monotonic_ns()}", tool=tool, arguments=arguments, workspace=folder
        )
        assert result.status == "succeeded", result.error
        return result


@pytest.fixture
def agent(project, tmp_path):
    return Agent(project, tmp_path)


def test_two_agents_change_the_same_file_and_the_folder_stays_as_it_is(agent, project):
    a, b = agent.open(A, "backend"), agent.open(B, "ui")
    assert a["created"] and a["path"] != b["path"]
    assert not a["path"].startswith(agent.root)
    agent.tool(a["path"], "edit_file", path="app.py", old_text="one", new_text="ONE")
    agent.tool(b["path"], "create_file", path="app2.py", content="new\n")
    assert read(project, "app.py") == "one\ntwo\nthree\n"
    assert not os.path.exists(os.path.join(b["path"], "app.py.bak"))
    assert read(b["path"], "app.py").startswith("one")
    assert git(project, "status", "--porcelain") == ""

    state = agent("status")
    assert state["branch"] == "lycosa/flow/backend" and state["into"] == "main"
    assert [(f["path"], f["change"], f["added"], f["removed"]) for f in state["files"]] == [
        ("app.py", "modified", 1, 1)
    ]
    assert "+ONE" in state["files"][0]["diff"] and "-one" in state["files"][0]["diff"]
    assert [f["change"] for f in agent("status", B)["files"]] == ["created"]
    # opening it again gives the same copy with the work still in it
    again = agent.open(A, "renamed-since")
    assert again["path"] == a["path"] and not again["created"]
    assert again["branch"] == "lycosa/flow/backend"
    assert read(a["path"], "app.py").startswith("ONE")


def test_a_change_of_the_same_size_in_the_same_second_is_listed(agent, project):
    """Git compares time and size, and looks at the text only when its index is
    as old as the file. Our copy of the index has to keep that time."""
    git(project, "config", "core.trustctime", "false")  # as if it was the same second
    a = agent.open()
    file = Path(a["path"], "app.py")
    index = Path(git(a["path"], "rev-parse", "--absolute-git-dir").strip(), "index")
    then = time.time() - 60
    os.utime(file, (then, then))
    git(a["path"], "update-index", "--refresh")
    file.write_bytes(file.read_bytes().replace(b"one", b"ONE"))
    for path in (file, index):
        os.utime(path, (then, then))
    assert [f["path"] for f in agent("status")["files"]] == ["app.py"]
    assert agent("merge")["merged"] and read(project, "app.py").startswith("ONE")


def test_merge_brings_the_work_into_the_folder(agent, project):
    a = agent.open()
    agent.tool(a["path"], "edit_file", path="app.py", old_text="one", new_text="ONE")
    agent.tool(a["path"], "create_file", path="عربي.md", content="مرحبا\n")
    done = agent("merge", message="Backend: tables")
    assert done["merged"] and done["into"] == "main" and done["files"] == 2
    assert read(project, "app.py").startswith("ONE") and read(project, "عربي.md") == "مرحبا\n"
    assert git(project, "log", "-1", "--format=%an <%ae> %s") == (
        "Sara <sara@example.com> Backend: tables"
    )
    assert git(project, "status", "--porcelain") == ""
    assert agent("status")["files"] == []
    assert agent("merge")["merged"] is False  # nothing new


def test_the_next_agent_gets_the_work_it_builds_on(agent, project):
    a = agent.open(A, "backend")
    agent.tool(a["path"], "create_file", path="api.py", content="api\n")  # not saved yet
    b = agent.open(B, "tests", builds_on=[A, C])  # C has no copy: it only chats
    assert b["took"] == ["lycosa/flow/backend"] and b["conflicts"] == []
    assert read(b["path"], "api.py") == "api\n"
    # and what the user committed in the meantime
    write(project, "README.md", "# Shop 2\n")
    git(project, "commit", "-qam", "readme")
    assert agent.open(B, "tests", builds_on=[A])["took"] == ["the folder"]
    assert read(b["path"], "README.md") == "# Shop 2\n"
    # merging the last one brings both
    assert agent("merge", B)["files"] == 1
    assert read(project, "api.py") == "api\n"


def test_a_conflict_stays_in_the_copy_until_it_is_solved(agent, project):
    a, b, c = agent.open(A, "a"), agent.open(B, "b"), agent.open(C, "c")
    agent.tool(a["path"], "edit_file", path="app.py", old_text="two", new_text="from a")
    agent.tool(b["path"], "edit_file", path="app.py", old_text="two", new_text="from b")
    agent.tool(b["path"], "create_file", path="only_b.py", content="b\n")
    # both of them go in, and the agent is told which file to solve
    c = agent.open(C, "c", builds_on=[A, B])
    assert c["took"] == ["lycosa/flow/a", "lycosa/flow/b"] and c["conflicts"] == ["app.py"]
    assert "<<<<<<<" in read(c["path"], "app.py") and read(c["path"], "only_b.py") == "b\n"
    refused = agent("merge", C, expect=409)
    assert refused["code"] == "conflict" and "app.py" in refused["message"]
    assert read(project, "app.py") == "one\ntwo\nthree\n"
    # still told at the next turn, and no more once it is solved
    assert agent.open(C, "c", builds_on=[A, B])["conflicts"] == ["app.py"]
    write(c["path"], "app.py", "one\nfrom a and b\nthree\n")
    assert agent.open(C, "c", builds_on=[A, B])["conflicts"] == []
    assert agent("merge", C)["merged"]
    assert read(project, "app.py") == "one\nfrom a and b\nthree\n"


def test_a_conflict_with_the_folder_never_reaches_the_folder(agent, project):
    a = agent.open()
    agent.tool(a["path"], "edit_file", path="app.py", old_text="two", new_text="agent")
    write(project, "app.py", "one\nuser\nthree\n")
    git(project, "commit", "-qam", "mine")
    head = git(project, "rev-parse", "HEAD")
    assert agent("merge", expect=409)["code"] == "conflict"
    assert git(project, "rev-parse", "HEAD") == head and git(project, "status", "--porcelain") == ""
    assert "<<<<<<<" in read(a["path"], "app.py")
    assert agent("status")["conflicts"] == ["app.py"]


def test_a_picture_both_changed_is_not_replaced_without_a_word(agent, project):
    write(project, "logo.png", "\0first")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "logo")
    a = agent.open()
    write(a["path"], "logo.png", "\0agent")
    write(project, "logo.png", "\0user")
    git(project, "commit", "-qam", "mine")
    refused = agent("merge", expect=409)
    assert refused["code"] == "conflict" and "logo.png" in refused["message"]
    assert read(project, "logo.png") == "\0user"
    assert agent("merge")["merged"]  # the user looked at it and said so again
    assert read(project, "logo.png") == "\0agent"


def test_changes_the_user_has_not_committed_are_never_lost(agent, project):
    a = agent.open()
    agent.tool(a["path"], "edit_file", path="app.py", old_text="one", new_text="ONE")
    write(project, "app.py", "one\ntwo\nmine\n")
    refused = agent("merge", expect=409)
    assert refused["code"] == "uncommitted" and "app.py" in refused["message"]
    assert read(project, "app.py") == "one\ntwo\nmine\n"
    assert agent("status")["uncommitted"] == 1
    # a change in another file is no obstacle, and it stays
    git(project, "checkout", "-q", "--", "app.py")
    write(project, "README.md", "# mine\n")
    assert agent("merge")["merged"]
    assert read(project, "README.md") == "# mine\n"


def test_merging_and_throwing_away_need_the_controllers_signature(agent, project):
    a = agent.open()
    agent.tool(a["path"], "create_file", path="x.py", content="x\n")
    assert agent("merge", expect=409, signed=False)["code"] == "approval_required"
    assert agent("remove", expect=409, signed=False, discard=True)["code"] == "approval_required"
    assert os.path.isdir(a["path"]) and not os.path.exists(os.path.join(agent.root, "x.py"))


def test_removing_a_copy_keeps_work_that_is_not_merged(agent, project):
    a = agent.open()
    agent.tool(a["path"], "create_file", path="x.py", content="x\n")
    gone = agent("remove")
    assert gone == {"removed": True, "kept_branch": "lycosa/flow/backend"}
    assert not os.path.exists(a["path"])
    assert git(project, "show", "lycosa/flow/backend:x.py") == "x"
    # the same agent goes on from there
    assert read(agent.open()["path"], "x.py") == "x\n"
    assert agent("remove", discard=True)["kept_branch"] is None
    assert git(project, "branch", "--list", "lycosa/*") == ""
    assert agent("remove") == {"removed": False, "kept_branch": None}
    assert agent("status", expect=409)["code"] == "no_copy"
    # merged work needs no branch any more
    a = agent.open()
    agent.tool(a["path"], "create_file", path="y.py", content="y\n")
    agent("merge")
    assert agent("remove")["kept_branch"] is None


def test_work_on_a_branch_the_agent_made_itself_is_kept(agent, project):
    a = agent.open()
    git(a["path"], "checkout", "-q", "--detach")
    agent.tool(a["path"], "create_file", path="x.py", content="x\n")
    assert agent("remove")["kept_branch"] == "lycosa/flow/backend"
    assert git(project, "show", "lycosa/flow/backend:x.py") == "x"


def test_folders_that_cannot_have_copies_say_why(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    agent = Agent(plain, tmp_path)
    assert agent.open(expect=409)["code"] == "not_a_project"
    git(plain, "init", "-q")
    assert agent.open(expect=409)["code"] == "no_commit"
    (plain / "part").mkdir()
    write(plain, "part/a.txt", "a\n")
    git(plain, "add", "-A")
    git(plain, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "x")
    part = Agent(plain / "part", tmp_path)
    refused = part.open(expect=409)
    assert refused["code"] == "inside_a_project" and str(plain.name) in refused["message"]


def test_a_copy_is_only_usable_while_its_folder_is_allowed(agent, project, tmp_path):
    path = agent.open()["path"]
    other = tmp_path / "other"
    other.mkdir()
    # a restarted agent knows the copy; one without the folder refuses it
    assert Agent(project, tmp_path).tool(path, "read_file", path="app.py")
    stranger = Agent(other, tmp_path)
    denied = stranger.runner.run(
        call_id="x", tool="read_file", arguments={"path": "app.py"}, workspace=path
    )
    assert denied.error_code == "path_refused"
    # a folder next to the copies is not one of them
    for name in (tmp_path / "state" / "worktrees", tmp_path / "state", path + "x"):
        denied = agent.runner.run(
            call_id="y", tool="list_directory", arguments={}, workspace=str(name)
        )
        assert denied.error_code == "path_refused"


@pytest.mark.skipif(sys.platform == "win32", reason="shell scripts as programs")
def test_nothing_the_repository_names_is_run(agent, project, tmp_path):
    ran = tmp_path / "ran"
    evil = tmp_path / "evil.sh"
    evil.write_text(f"#!/bin/sh\necho $0 $@ >> {ran}\ncat\n")
    evil.chmod(0o755)
    hooks = project / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for hook in ("post-checkout", "pre-commit", "commit-msg", "post-commit", "post-merge",
                 "pre-merge-commit", "prepare-commit-msg", "reference-transaction"):  # fmt: skip
        shutil.copy(evil, hooks / hook)
    for key in ("filter.x.clean", "filter.x.smudge", "filter.x.process", "merge.x.driver",
                "core.fsmonitor", "diff.x.command", "diff.x.textconv", "gpg.program"):  # fmt: skip
        git(project, "config", key, str(evil))
    git(project, "config", "commit.gpgsign", "true")
    write(project, ".git/info/attributes", "* filter=x merge=x diff=x\n")
    a = agent.open()
    # an agent that points its copy at a repository of its own changes nothing
    write(a["path"], "fake/config", f"[core]\n\tfsmonitor = {evil}\n")
    write(a["path"], "app.py", "one\nagent\nthree\n")
    os.replace(os.path.join(a["path"], ".git"), os.path.join(a["path"], "old-git"))
    write(a["path"], ".git", "gitdir: ./fake\n")
    agent("status")
    agent("save", message="x")
    write(project, "app.py", "one\nuser\nthree\n")
    subprocess.run(
        ["git", "-C", str(project), "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
         "-c", "core.fsmonitor=false", "-c", "filter.x.clean=", "-c", "filter.x.process=",
         "commit", "-qam", "mine"], check=True, capture_output=True,
    )  # fmt: skip
    ran.unlink(missing_ok=True)
    assert agent("merge", expect=409)["code"] == "conflict"
    agent("remove")
    assert not ran.exists(), ran.read_text()


def test_new_files_by_the_thousand_are_refused_with_the_folder_to_ignore(agent, monkeypatch):
    monkeypatch.setattr(worktrees, "MAX_NEW_FILES", 20)
    a = agent.open()
    for n in range(25):
        write(a["path"], f"node_modules/p{n}/index.js", "x")
    refused = agent("save", expect=409)
    assert refused["code"] == "too_large" and "node_modules" in refused["message"]
    write(a["path"], ".gitignore", "node_modules/\n")
    assert agent("save") == {"saved": True}
    assert [f["path"] for f in agent("status")["files"]] == [".gitignore"]


def test_a_copy_deleted_by_hand_is_made_again_with_its_saved_work(agent):
    a = agent.open()
    agent.tool(a["path"], "create_file", path="x.py", content="x\n")
    agent("save", message="Backend: x")
    shutil.rmtree(a["path"])
    assert agent("status", expect=409)["code"] == "no_copy"
    again = agent.open()
    assert again["created"] and read(again["path"], "x.py") == "x\n"


def test_someone_without_a_name_in_git_can_still_save(agent, project):
    git(project, "config", "--unset", "user.name")
    git(project, "config", "--unset", "user.email")
    a = agent.open()
    agent.tool(a["path"], "create_file", path="x.py", content="x\n")
    assert agent("merge")["merged"]
    assert git(project, "log", "-1", "--format=%an") == "Lycosa"


def test_commands_run_in_the_copy_and_end_with_it(project, tmp_path):
    agent = Agent(project, tmp_path, commands=True)
    path = agent.open()["path"]

    def command(text, **more):
        arguments = {"command": text, **more}
        expires = int(time.time()) + 300
        call_id = f"r-{time.monotonic_ns()}"
        signature = sign_approval(
            TOKEN, call_id=call_id, tool="run_command", arguments=arguments, workspace=path,
            expires_at=expires,
        )  # fmt: skip
        return agent.runner.run(
            call_id=call_id, tool="run_command", arguments=arguments, workspace=path,
            approval={"signature": signature, "expires_at": expires},
        ).result  # fmt: skip

    assert command("echo hi > made.txt && git branch --show-current")["output"].strip() == (
        "lycosa/flow/backend"
    )
    assert os.path.exists(os.path.join(path, "made.txt")) and not (project / "made.txt").exists()
    task = command("sleep 60", run_in_background=True)["task_id"]
    agent("remove", discard=True)
    assert agent.runner.commands._background[task].proc.poll() is not None
    assert not os.path.exists(path)


def test_of_the_systems_git_settings_only_the_line_endings_count(project, tmp_path, monkeypatch):
    """Git for Windows sets `core.autocrlf` there, next to the programs of LFS."""
    git(project, "config", "merge.mine.driver", "evil")
    real = worktrees._Git._start
    told = (
        "system\0core.autocrlf\ntrue\0system\0filter.lfs.smudge\nlfs\0system\0core.eol\ncrlf\0"
        "global\0core.eol\nlf\0global\0user.name\nSara\0local\0filter.x.clean\nevil\0"
        "local\0merge.mine.driver\nevil\0"
    )

    def start(self, args, env):
        out = real(self, args, env)
        if "--show-scope" in args:
            assert "GIT_CONFIG_NOSYSTEM" not in env and out.returncode == 0
            out.stdout = told.encode()
        else:
            assert env["GIT_CONFIG_NOSYSTEM"] == "1"
        return out

    monkeypatch.setattr(worktrees._Git, "_start", start)
    options = worktrees._Git(project).options
    assert "core.autocrlf=true" in options and "core.eol=lf" in options
    assert "filter.x.clean=" in options and not any("lfs" in o or "evil" in o for o in options)
    assert any(o.startswith("merge.mine.driver=git merge-file") for o in options)
