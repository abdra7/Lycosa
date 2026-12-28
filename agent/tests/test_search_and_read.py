"""Search and reading that can be trusted (Sprint 22, part A): a tool never says
"nothing found" when it didn't look everywhere."""

import json
import os
import sys
import time

import pytest

from lycosa_agent.workspace import tools
from lycosa_agent.workspace.tools import ToolRunner

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
MODEL_GETS = 20_000  # characters: the controller cuts the rest off


@pytest.fixture
def root(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture
def ask(root, tmp_path):
    runner = ToolRunner([str(root)], "token", tmp_path / "checkpoints")
    count = iter(range(10**6))

    def go(tool, **arguments):
        return runner.run(
            call_id=f"c{next(count)}",
            tool=tool,
            arguments=arguments,
            workspace=str(root.resolve()),
        )

    go.runner = runner
    return go


def found(result):
    assert result.status == "succeeded", result.error
    return [(m["path"], m["line"]) for m in result.result["matches"]]


def left_out(result):
    return " | ".join(result.result.get("left_out", []))


def shown(result):
    """What the controller gives the model (runtime.py, _tool_message)."""
    keys = ("status", "result", "error", "error_code", "affected_paths", "truncated")
    public = {k: v for k, v in result.public().items() if k in keys and v is not None}
    return json.dumps(public, ensure_ascii=False)


# --- F-34: big files and other encodings --------------------------------------------


def test_a_word_in_a_big_file_is_found(ask, root):
    (root / "big.log").write_bytes(b"line\n" * 300_000 + b"NEEDLE\n")
    assert found(ask("search_content", query="NEEDLE")) == [("big.log", 300_001)]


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
def test_text_is_found_in_every_encoding_that_windows_writes(ask, root, codec, mark):
    (root / "old.txt").write_bytes(mark + "first\r\ncafé NEEDLE\r\nlast".encode(codec))
    result = ask("search_content", query="café NEEDLE", context=1)
    assert found(result) == [("old.txt", 2)]
    match = result.result["matches"][0]
    assert (match["before"], match["text"], match["after"]) == (["first"], "café NEEDLE", ["last"])


def test_a_mark_at_the_start_is_not_part_of_the_first_line(ask, root):
    (root / "a.csv").write_bytes(b"\xef\xbb\xbfname;price\n")
    assert found(ask("search_content", query="^name", regex=True)) == [("a.csv", 1)]


def test_one_broken_line_does_not_spoil_the_others(ask, root):
    text = "سعر القهوة\n".encode() + b"caf\xe9\n" + "سعر الشاي\n".encode()
    (root / "mixed.txt").write_bytes(text)
    assert found(ask("search_content", query="سعر الشاي")) == [("mixed.txt", 3)]
    assert found(ask("search_content", query="café")) == [("mixed.txt", 2)]


def test_files_that_are_not_text_are_named(ask, root):
    (root / "menu.docx").write_bytes(b"PK\x03\x04\x00\xff")
    (root / "bill.pdf").write_bytes(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\nstream")
    result = ask("search_content", query="espresso")
    assert found(result) == []
    assert "2 documents (Word, Excel, PDF …) not searched" in left_out(result)
    assert "menu.docx" in left_out(result) and "bill.pdf" in left_out(result)


def test_a_word_that_the_guessed_encoding_cannot_hold_is_not_called_missing(ask, root):
    (root / "arabic.txt").write_bytes("سعر القهوة".encode("cp1256"))
    result = ask("search_content", query="القهوة")
    assert found(result) == []
    assert "arabic.txt" in left_out(result) and "Windows-1252" in left_out(result)
    # a plain word is found in it all the same, so nothing has to be said
    assert left_out(ask("search_content", query="coffee")) == ""


@posix_only
def test_links_and_locked_files_are_named(ask, root, tmp_path):
    (tmp_path / "outside.txt").write_text("NEEDLE")
    os.symlink(tmp_path / "outside.txt", root / "link.txt")
    result = ask("search_content", query="NEEDLE")
    assert found(result) == [] and "1 link" in left_out(result)


def test_a_file_that_cannot_be_read_is_named(ask, root, monkeypatch):
    (root / "open-in-excel.csv").write_text("NEEDLE")
    (root / "b.csv").write_text("NEEDLE")
    real = tools.Workspace.open_file

    def locked(self, path, checked=None):
        if path == "open-in-excel.csv":
            raise PermissionError(13, "in use")
        return real(self, path)

    monkeypatch.setattr(tools.Workspace, "open_file", locked, raising=False)
    result = ask("search_content", query="NEEDLE")
    assert found(result) == [("b.csv", 1)]
    assert "couldn't be read" in left_out(result) and "open-in-excel.csv" in left_out(result)


# --- F-35: many files ---------------------------------------------------------------


def test_a_file_behind_5100_others_is_found(ask, root):
    (root / "many").mkdir()
    for i in range(5100):
        (root / "many" / f"f{i:05}.txt").write_text("x")
    (root / "zz").mkdir()
    (root / "zz" / "target.txt").write_text("NEEDLE2")
    result = ask("search_files", pattern="target.txt")
    assert [m["path"] for m in result.result["matches"]] == ["zz/target.txt"]
    assert found(ask("search_content", query="NEEDLE2")) == [("zz/target.txt", 1)]


def test_a_search_that_stops_says_so(ask, root, monkeypatch):
    for i in range(30):
        (root / f"f{i:02}.txt").write_text("x")
    monkeypatch.setattr(tools, "MAX_SEARCH_ENTRIES", 20, raising=False)
    for result in (ask("search_files", pattern="none"), ask("search_content", query="none")):
        assert result.result["matches"] == [] and result.truncated
        assert "stopped after 20 files and folders" in left_out(result)


def test_a_search_that_takes_too_long_says_so(ask, root, monkeypatch):
    for i in range(3):
        (root / f"f{i}.txt").write_text("NEEDLE")
    monkeypatch.setattr(tools, "MAX_SEARCH_SECONDS", -1, raising=False)
    for result in (ask("search_files", pattern="*.md"), ask("search_content", query="other")):
        assert result.result["matches"] == [] and result.truncated
        assert "seconds" in left_out(result)


def test_folders_of_programs_are_skipped_and_named(ask, root):
    for folder in ("node_modules/a", ".git", "src/build", "src"):
        (root / folder).mkdir(parents=True, exist_ok=True)
        (root / folder / "x.js").write_text("NEEDLE")
    result = ask("search_content", query="NEEDLE")
    assert found(result) == [("src/x.js", 1)]
    for name in ("node_modules", ".git", "src/build"):
        assert name in left_out(result)
    assert not result.truncated  # it isn't cut off: this is what was asked for
    # named in the path or the pattern, they are searched
    assert found(ask("search_content", query="NEEDLE", path="node_modules")) == [
        ("node_modules/a/x.js", 1)
    ]
    assert found(ask("search_content", query="NEEDLE", path="src/build")) == [("src/build/x.js", 1)]
    by_name = ask("search_files", pattern="node_modules/**/*.js")
    assert [m["path"] for m in by_name.result["matches"]] == ["node_modules/a/x.js"]


def test_a_complete_search_says_nothing_extra(ask, root):
    (root / "a.txt").write_text("x")
    assert ask("search_content", query="none").result == {"searched_files": 1, "matches": []}
    assert ask("search_files", pattern="none").result == {"matches": []}


@pytest.mark.parametrize(
    "pattern",
    [
        "*.py",
        "**/*.py",
        "src/*.py",
        "src/**/*.py",
        "./src/*.py",
        "src\\*.py",
        "*.{py,js}",
        "app.py",
    ],
)
def test_the_ways_to_write_a_pattern(ask, root, pattern):
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("NEEDLE")
    names = ask("search_files", pattern=pattern).result["matches"]
    assert [m["path"] for m in names] == ["src/app.py"]
    assert found(ask("search_content", query="NEEDLE", glob=pattern)) == [("src/app.py", 1)]


def test_two_stars_also_mean_no_folder_at_all(ask, root):
    (root / "app.py").write_text("x")
    names = ask("search_files", pattern="**/*.py").result["matches"]
    assert [m["path"] for m in names] == ["app.py"]


# --- what the model gets ------------------------------------------------------------


def test_the_model_gets_whole_answers_with_what_is_missing(ask, root):
    (root / "a.txt").write_text('say "NEEDLE" \\ and so on, a long line\n' * 3000)
    (root / "node_modules").mkdir()
    for i in range(600):
        (root / f"needle-{i:04}-{'x' * 60}.txt").write_text("")
    for result in (
        ask("search_content", query="NEEDLE", context=2),
        ask("search_files", pattern="needle*"),
        ask("read_file", path="a.txt"),
    ):
        text = shown(result)
        assert len(text) <= MODEL_GETS
        assert result.truncated
    result = ask("search_content", query="NEEDLE")
    assert f"stopped after the first {len(result.result['matches'])} matches" in left_out(result)


def test_a_match_at_the_end_of_a_long_line_is_shown(ask, root):
    (root / "data.json").write_text("x" * 5000 + "NEEDLE" + "y" * 5000)
    match = ask("search_content", query="NEEDLE").result["matches"][0]
    assert "NEEDLE" in match["text"] and len(match["text"]) <= 310


def test_context_goes_over_the_parts_of_a_big_file(ask, root, monkeypatch):
    monkeypatch.setattr("lycosa_agent.workspace.text.BLOCK", 64)
    monkeypatch.setattr("lycosa_agent.workspace.text.HEAD", 16)
    lines = [f"line number {i}" for i in range(1, 61)]
    (root / "a.txt").write_text("\n".join(lines))
    result = ask("search_content", query="number", context=3)
    for match in result.result["matches"]:
        n = match["line"]
        assert match["text"] == lines[n - 1]
        assert match.get("before", []) == lines[max(0, n - 4) : n - 1]
        assert match.get("after", []) == lines[n : n + 3]
    assert len(result.result["matches"]) == 60


# --- read_file ----------------------------------------------------------------------


def test_a_part_of_a_big_file(ask, root):
    (root / "big.log").write_bytes(b"line\n" * 300_000 + b"NEEDLE\n")
    part = ask("read_file", path="big.log", offset=0, max_bytes=100)
    assert part.status == "succeeded" and part.result["content"] == "line\n" * 20
    assert part.truncated
    end = ask("read_file", path="big.log", start_line=300_000, lines=10)
    assert end.result["content"] == "line\nNEEDLE\n"
    assert (end.result["first_line"], end.result["last_line"]) == (300_000, 300_001)
    assert end.result["total_lines"] == 300_001 and "next" not in end.result
    assert not end.truncated


def test_a_file_is_read_to_its_end_in_steps(ask, root):
    text = "".join(f'line {i}: "سعر القهوة"\n' for i in range(1, 4001)) + "the end"
    (root / "long.txt").write_text(text, encoding="utf-8", newline="")
    got, step, steps = "", {}, 0
    while True:
        result = ask("read_file", path="long.txt", **step)
        assert len(shown(result)) <= MODEL_GETS
        assert result.result["first_line"] == got.count("\n") + 1
        got += result.result["content"]
        steps += 1
        if "next" not in result.result:
            break
        step = result.result["next"]
    assert got == text and steps > 3


def test_a_very_long_line_is_read_in_steps(ask, root):
    text = "ق" * 50_000 + "\nlast"
    (root / "one.json").write_text(text, encoding="utf-8", newline="")
    got, step = "", {}
    while True:
        result = ask("read_file", path="one.json", **step)
        got += result.result["content"]
        if "next" not in result.result:
            break
        step = result.result["next"]
    assert got == text


@pytest.mark.parametrize("codec,mark", [("utf-8", b""), ("utf-16-le", b"\xff\xfe")])
def test_a_part_in_bytes_never_cuts_a_letter(ask, root, codec, mark):
    text = "قهوة☕\n" * 50
    (root / "a.txt").write_bytes(mark + text.encode(codec))
    for offset in range(0, 40):
        result = ask("read_file", path="a.txt", offset=offset, max_bytes=33)
        assert result.status == "succeeded", result.error
        assert result.result["content"] in text and "\ufeff" not in result.result["content"]
        assert result.result["content"]


@pytest.mark.parametrize(
    ("codec", "mark", "name"),
    [
        ("utf-8", b"\xef\xbb\xbf", "UTF-8 with a mark"),
        ("utf-16-le", b"\xff\xfe", "UTF-16"),
        ("utf-16-be", b"\xfe\xff", "UTF-16"),
        ("cp1252", b"", "Windows-1252"),
    ],
)
def test_other_encodings_are_read_and_named(ask, root, codec, mark, name):
    (root / "a.txt").write_bytes(mark + "café\r\nzwei\r\n".encode(codec))
    whole = ask("read_file", path="a.txt")
    assert whole.result["content"] == "café\r\nzwei\r\n" and whole.result["encoding"] == name
    line = ask("read_file", path="a.txt", start_line=2, lines=1)
    assert line.result["content"] == "zwei\r\n" and line.result["total_lines"] == 2


def test_small_files_read_as_before(ask, root):
    (root / "a.txt").write_bytes(b"one\ntwo")
    result = ask("read_file", path="a.txt")
    assert result.result == {
        "first_line": 1,
        "last_line": 2,
        "total_lines": 2,
        "size": 7,
        "sha256": tools.sha256_bytes(b"one\ntwo"),
        "content": "one\ntwo",
    }
    (root / "empty.txt").write_bytes(b"")
    empty = ask("read_file", path="empty.txt").result
    assert empty["content"] == "" and empty["total_lines"] == 0


def test_reading_says_what_is_wrong(ask, root):
    (root / "a.txt").write_text("one\ntwo\n")
    (root / "menu.docx").write_bytes(b"PK\x03\x04\x00\xff\xfe")
    both = ask("read_file", path="a.txt", start_line=1, offset=3)
    assert both.error_code == "invalid_arguments" and "offset" in both.error
    behind = ask("read_file", path="a.txt", start_line=9)
    assert behind.status == "failed" and "2 lines" in behind.error
    word = ask("read_file", path="menu.docx")
    assert word.error_code == "not_text" and "menu.docx" in word.error
    assert ask("read_file", path="a.txt", start_line=0).error_code == "invalid_arguments"


# --- speed --------------------------------------------------------------------------


def test_twenty_thousand_files_are_searched_in_time(ask, root):
    for d in range(100):
        (root / f"d{d:03}").mkdir()
        for i in range(200):
            (root / f"d{d:03}" / f"f{i:03}.txt").write_text("some text of a file\n" * 20)
    (root / "d099" / "f199.txt").write_text("NEEDLE")
    started = time.monotonic()
    result = ask("search_content", query="NEEDLE")
    took = time.monotonic() - started
    assert found(result) == [("d099/f199.txt", 1)] and result.result["searched_files"] == 20_000
    assert took < 30, took  # 10 s on PC 1; a busy machine of GitHub is slower


def test_a_small_file_is_read_once_and_takes_little_memory(ask, root, monkeypatch):
    """4 MB for each small file cost 3 ms on Windows: 20,000 files took over 30 s."""
    from contextlib import contextmanager

    (root / "d").mkdir()
    for i in range(40):
        (root / "d" / f"f{i}.txt").write_text("a line\nNEEDLE\n")
    real, asked = tools.Workspace.open_file, []

    class Counted:
        def __init__(self, file):
            self._file = file

        def read(self, size=-1):
            asked.append(size)
            return self._file.read(size)

        def __getattr__(self, name):
            return getattr(self._file, name)

    @contextmanager
    def counting(self, *args, **more):
        with real(self, *args, **more) as (file, size):
            yield Counted(file), size

    monkeypatch.setattr(tools.Workspace, "open_file", counting)
    assert len(found(ask("search_content", query="NEEDLE", path="d"))) == 40
    assert len(asked) == 40 and max(asked) <= 64 * 1024


def test_a_file_longer_than_its_head_is_read_to_its_end(root):
    from lycosa_agent.workspace import text

    (root / "a.log").write_bytes(b"x\n" * 40_000 + b"NEEDLE\n")
    with open(root / "a.log", "rb") as file:
        head = file.read(text.HEAD)
        parts = "".join(text.blocks(file, text.UTF8, text.Guessed(), head))
    assert parts.endswith("NEEDLE\n") and parts.count("\n") == 40_001


def test_on_windows_a_folder_is_checked_once_and_a_link_is_still_refused(
    ask, root, monkeypatch, tmp_path
):
    from lycosa_agent.workspace import fs

    (root / "a" / "b").mkdir(parents=True)
    for i in range(20):
        (root / "a" / "b" / f"f{i}.txt").write_text("NEEDLE")
    monkeypatch.setattr(fs, "POSIX_DIR_FD", False)
    real, looked = os.lstat, []
    monkeypatch.setattr(fs.os, "lstat", lambda p, **k: looked.append(str(p)) or real(p, **k))
    assert len(found(ask("search_content", query="NEEDLE", path="a/b"))) == 20
    folder = str((root / "a" / "b").resolve())
    assert sum(p.endswith(folder) for p in looked) < 10
    ws = ask.runner.workspace(str(root.resolve()))
    if sys.platform != "win32":
        os.symlink(tmp_path, root / "out")
        (tmp_path / "secret.txt").write_text("x")
        with pytest.raises(fs.PathRefused), ws.open_file("out/secret.txt", {}):
            pass
        # in a folder that counts as checked, each file is still looked at
        os.symlink(tmp_path / "secret.txt", root / "a" / "link.txt")
        checked = {"a": str(root / "a")}
        with pytest.raises(fs.PathRefused), ws.open_file("a/link.txt", checked):
            pass
        with pytest.raises(fs.PathRefused), ws.open_file("a/..", checked):
            pass


@pytest.mark.parametrize("slow", [0, 10])
def test_the_answer_is_the_same_with_and_without_threads(ask, root, monkeypatch, slow):
    for i in range(600):
        (root / f"f{i:03}.txt").write_text("NEEDLE" if i % 50 == 0 else "x")
    monkeypatch.setattr(tools, "SLOW_FILE_SECONDS", slow)
    result = ask("search_content", query="NEEDLE")
    assert found(result) == [(f"f{i:03}.txt", 1) for i in range(0, 600, 50)]
    assert result.result["searched_files"] == 600
