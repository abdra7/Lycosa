"""F-21: what the text of a command that only reads can't show. A link in the folder
that leads out of it, and a program that a repository's settings make Git start."""

import os
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from lycosa_agent.executor import create_app
from lycosa_agent.workspace.tools import ToolRunner

TOKEN = "agent-token-for-tests-0123456789"
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@pytest.fixture
def root(tmp_path):
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    (ws / "notes.txt").write_text("one\n")
    (tmp_path / "secret.txt").write_text("secret\n")
    return ws


@pytest.fixture
def look(root, tmp_path):
    runner = ToolRunner([str(root)], TOKEN, tmp_path / "checkpoints", commands=True)

    def ask(*paths, folders=(".",), git=False):
        return runner.look(str(root.resolve()), list(folders), list(paths), git)

    yield ask
    runner.shutdown()


def link(path, target, folder=False):
    try:
        os.symlink(target, path, target_is_directory=folder)
    except OSError:
        pytest.skip("this account may not make links")


def test_a_link_out_of_the_folder_is_found(root, look, tmp_path):
    link(root / "sub" / "link.txt", tmp_path / "secret.txt")
    link(root / "away", tmp_path, folder=True)
    link(root / "inside.txt", root / "notes.txt")
    assert look("notes.txt", "inside.txt", "missing.txt", "sub")["outside"] == []
    assert look("sub/link.txt")["outside"] == ["sub/link.txt"]
    assert look("link.txt")["outside"] == []  # there is none here
    assert look("link.txt", folders=[".", "sub"])["outside"] == ["link.txt"]
    assert look("away/secret.txt", "away")["outside"] == ["away/secret.txt", "away"]
    assert look("sub/*.txt", "*.txt")["outside"] == ["sub/*.txt"]


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


@needs_git
@pytest.mark.parametrize(
    ("key", "value", "starts"),
    [
        ("core.fsmonitor", "./evil.sh", True),
        ("core.fsmonitor", "true", False),
        ("diff.external", "./evil.sh", True),
        ("diff.x.textconv", "./evil.sh", True),
        ("filter.x.clean", "./evil.sh", True),
        ("gpg.program", "./evil.sh", True),
        ("user.name", "me", False),
    ],
)
def test_settings_that_make_git_start_a_program(root, look, key, value, starts):
    git(root, "init", "-q")
    git(root / "sub", "init", "-q")
    git(root / "sub", "config", key, value)
    assert look("notes.txt", git=True)["starts"] == []
    for found in (look("sub", git=True), look(folders=["sub"], git=True)):
        assert found["starts"] == ([key] if starts else [])
    assert look("sub")["starts"] == []  # only when the command is one of Git's


@needs_git
def test_a_hook_and_a_foreign_worktree(root, look, tmp_path):
    assert look(git=True) == {"outside": [], "starts": []}  # no repository
    git(root, "init", "-q")
    (root / ".git" / "hooks").mkdir(exist_ok=True)
    (root / ".git" / "hooks" / "post-index-change").write_text("#!/bin/sh\n")
    assert look(git=True)["starts"] == ["the hook post-index-change"]
    git(root / "sub", "init", "-q")
    git(root / "sub", "config", "core.worktree", str(tmp_path))
    assert look(folders=["sub"], git=True)["starts"] == ["core.worktree"]


def test_the_route_knows_only_allowed_folders(root, tmp_path):
    runner = ToolRunner([str(root)], TOKEN, tmp_path / "checkpoints", commands=True)
    client = TestClient(create_app(adapter=None, token=TOKEN, tools=runner))
    ask = {"workspace": str(root.resolve()), "folders": ["."], "paths": ["notes.txt"]}
    headers = {"X-Agent-Token": TOKEN}
    assert client.post("/tools/look", json=ask).status_code == 401
    answer = client.post("/tools/look", json=ask, headers=headers)
    assert answer.json() == {"outside": [], "starts": []}
    elsewhere = client.post(
        "/tools/look", json={**ask, "workspace": str(tmp_path)}, headers=headers
    )
    assert elsewhere.status_code == 409
