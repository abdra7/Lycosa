"""Editing (Sprint 22, part A): all places at once, several edits as one action,
the similar place when a text isn't found, and the encoding a file has."""

import json

import pytest

from lycosa_agent.workspace import tools
from lycosa_agent.workspace.tools import TOOLS, ToolRunner


@pytest.fixture
def root(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture
def runner(root, tmp_path):
    return ToolRunner([str(root)], "token", tmp_path / "checkpoints")


@pytest.fixture
def ask(runner, root):
    def go(tool, **arguments):
        return runner.run(
            call_id=f"c-{tool}", tool=tool, arguments=arguments, workspace=str(root.resolve())
        )

    return go


# --- replace_all --------------------------------------------------------------------


def test_every_place_at_once(ask, root):
    (root / "a.txt").write_bytes(b"a=1\nb=2\na=1\n")
    refused = ask("edit_file", path="a.txt", old_text="a=1", new_text="a=9")
    assert refused.error_code == "no_unique_match" and "occurs 2 times" in refused.error
    assert "replace_all" in refused.error and refused.result == {"lines": [1, 3]}
    done = ask("edit_file", path="a.txt", old_text="a=1", new_text="a=9", replace_all=True)
    assert done.status == "succeeded" and done.result == {"replaced": 2}
    assert (root / "a.txt").read_bytes() == b"a=9\nb=2\na=9\n"


def test_every_place_in_a_file_with_both_line_ends(ask, root):
    (root / "a.txt").write_bytes(b"x\r\ny\r\n--\nx\ny\n")
    one = ask("edit_file", path="a.txt", old_text="x\ny", new_text="z\nz")
    assert one.error_code == "no_unique_match"  # it stands there twice
    done = ask("edit_file", path="a.txt", old_text="x\ny", new_text="z\nz", replace_all=True)
    assert done.result == {"replaced": 2}
    assert (root / "a.txt").read_bytes() == b"z\r\nz\r\n--\nz\nz\n"


# --- not found ----------------------------------------------------------------------


def test_the_most_similar_place_is_shown(ask, root):
    (root / "menu.py").write_text(
        "def price(cup):\n    return 3\n\n\n"
        "def total(cups):\n    return sum(price(c) for c in cups)\n"
    )
    result = ask(
        "edit_file",
        path="menu.py",
        old_text="def total(cups):\n  return sum(price(cup) for cup in cups)",
        new_text="x",
    )
    assert result.status == "failed" and result.error_code == "no_unique_match"
    assert "not found" in result.error and "sum(" not in result.error  # the user reads this one
    similar = result.result["similar"]
    assert (similar["first_line"], similar["last_line"]) == (5, 6)
    assert similar["text"] == "def total(cups):\n    return sum(price(c) for c in cups)"


def test_nothing_similar_is_not_made_up(ask, root):
    (root / "a.txt").write_text("one\ntwo\n")
    result = ask("edit_file", path="a.txt", old_text="espresso machine", new_text="x")
    assert result.error == "old_text was not found" and result.result is None


def test_the_similar_place_comes_quickly_in_a_big_file(ask, root):
    (root / "big.txt").write_text("".join(f"row {i} of the list\n" for i in range(150_000)))
    result = ask("edit_file", path="big.txt", old_text="row 149999 of a list", new_text="x")
    assert result.status == "failed" and result.duration_ms < 8000


# --- the encoding stays -------------------------------------------------------------


@pytest.mark.parametrize(
    ("codec", "mark"),
    [
        ("utf-8", b""),
        ("utf-8", b"\xef\xbb\xbf"),
        ("utf-16-le", b"\xff\xfe"),
        ("utf-16-be", b"\xfe\xff"),
        ("cp1252", b""),
    ],
)
def test_a_file_keeps_its_encoding(ask, root, codec, mark):
    (root / "a.txt").write_bytes(mark + "café\r\nzwei\r\n".encode(codec))
    done = ask("edit_file", path="a.txt", old_text="café\nzwei", new_text="tè\ndrei")
    assert done.status == "succeeded", done.error
    assert (root / "a.txt").read_bytes() == mark + "tè\r\ndrei\r\n".encode(codec)


def test_letters_that_the_encoding_cannot_hold_are_refused(ask, root):
    before = "café\n".encode("cp1252")
    (root / "a.txt").write_bytes(before)
    result = ask("edit_file", path="a.txt", old_text="café", new_text="قهوة")
    assert result.error_code == "encoding" and "Windows-1252" in result.error
    assert (root / "a.txt").read_bytes() == before


# --- edit_files ---------------------------------------------------------------------


def edit(path, old, new, **more):
    return {"path": path, "old_text": old, "new_text": new, **more}


def test_several_edits_are_one_change_with_one_undo(ask, runner, root):
    (root / "a.txt").write_bytes(b"one\ntwo\n")
    (root / "b.txt").write_bytes(b"x x\r\n")
    done = ask(
        "edit_files",
        edits=[
            edit("a.txt", "one", "1"),
            edit("./a.txt", "1\ntwo", "1\n2"),  # sees what the edit before it did
            edit("b.txt", "x", "y", replace_all=True),
        ],
    )
    assert done.status == "succeeded", done.error
    assert done.result == {"replaced": 4, "files": 2}
    assert [(p["path"], p["change"]) for p in done.affected_paths] == [
        ("a.txt", "modified"),
        ("b.txt", "modified"),
    ]
    assert (root / "a.txt").read_bytes() == b"1\n2\n" and (
        root / "b.txt"
    ).read_bytes() == b"y y\r\n"
    back = runner.rollback(str(root.resolve()), done.checkpoint_id)
    assert sorted(back["restored"]) == ["a.txt", "b.txt"] and back["conflicts"] == []
    assert (root / "a.txt").read_bytes() == b"one\ntwo\n" and (
        root / "b.txt"
    ).read_bytes() == b"x x\r\n"


def test_one_wrong_edit_and_nothing_changes(ask, root):
    (root / "a.txt").write_text("one")
    (root / "b.txt").write_text("two")
    result = ask("edit_files", edits=[edit("a.txt", "one", "1"), edit("b.txt", "tow", "2")])
    assert result.status == "failed" and result.checkpoint_id is None
    assert (
        "edit 2" in result.error
        and "b.txt" in result.error
        and "Nothing was changed" in result.error
    )
    assert (root / "a.txt").read_text() == "one" and (root / "b.txt").read_text() == "two"


@pytest.mark.parametrize("problem", ["disk", "changed"])
def test_a_failure_in_the_middle_puts_everything_back(ask, root, monkeypatch, problem):
    for name in "abc":
        (root / name).write_text("one")
    real = tools.Workspace.write_bytes

    def write(self, path, data, *, overwrite):
        if path == "b" and data == b"1":
            if problem == "disk":
                raise OSError(28, "No space left on device")
        real(self, path, data, overwrite=overwrite)
        if path == "a" and data == b"1" and problem == "changed":
            (root / "b").write_text("the user's own text")

    monkeypatch.setattr(tools.Workspace, "write_bytes", write)
    result = ask("edit_files", edits=[edit(n, "one", "1") for n in "abc"])
    assert result.status == "failed" and result.checkpoint_id is None
    kept = "one" if problem == "disk" else "the user's own text"
    assert [(root / n).read_text() for n in "abc"] == ["one", kept, "one"]


@pytest.mark.parametrize(
    ("edits", "says"),
    [
        ([], "edits"),
        ("a.txt", "edits must be"),
        ([{"path": "a.txt", "old_text": "one"}], "new_text"),
        ([edit("a.txt", "one", 5)], "new_text must be"),
        ([edit("a.txt", "", "x")], "old_text"),
        ([edit("a.txt", "one", "1", mode="x")], "mode"),
        (["a.txt"], "edits[0] must be"),
    ],
)
def test_wrong_edits_are_refused(ask, root, edits, says):
    (root / "a.txt").write_text("one")
    result = ask("edit_files", edits=edits)
    assert result.error_code == "invalid_arguments" and says in result.error
    assert (root / "a.txt").read_text() == "one"


def test_an_edit_outside_the_folder_is_refused(ask, root, tmp_path):
    (tmp_path / "secret.txt").write_text("one")
    (root / "a.txt").write_text("one")
    result = ask("edit_files", edits=[edit("a.txt", "one", "1"), edit("../secret.txt", "one", "1")])
    assert result.error_code == "path_refused"
    assert (root / "a.txt").read_text() == "one" and (tmp_path / "secret.txt").read_text() == "one"


def test_edit_files_asks_like_an_edit():
    assert TOOLS["edit_files"].risk == TOOLS["edit_file"].risk == "write"
    json.dumps(TOOLS["edit_files"].public())
