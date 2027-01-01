"""The browser as tools of an agent: the switch, the signature and the files."""

import base64
import gc
import hashlib
import json
import re
import struct
import time
from pathlib import Path

import psutil
import pytest

from lycosa_agent.browser import MATERIAL, BrowserError, Browsers, Picture
from lycosa_agent.config import AgentSettings
from lycosa_agent.main import _tool_runner
from lycosa_agent.workspace.tools import (
    BROWSER,
    BROWSER_TOOLS,
    LOOK,
    TOOLS,
    ToolInputError,
    ToolRunner,
    sign_approval,
)
from tests.test_browser import FORM, net, real, ref  # noqa: F401 — net is a fixture

TOKEN = "the-agents-token"
HOME = "http://test.lycosa.invalid/"


@pytest.fixture
def root(tmp_path):
    (tmp_path / "ws").mkdir()
    return tmp_path / "ws"


@pytest.fixture
def runner(root, tmp_path):
    browsers = Browsers("shop.test-web.org", visible=False)
    made = ToolRunner([str(root)], TOKEN, tmp_path / "checkpoints", browsers=browsers)
    yield made
    made.shutdown()


class Controller:
    """What the controller does: look, let the user decide, sign, send."""

    watched = False  # a talk with the voice assistant

    def __init__(self, runner, root):
        self.runner, self.workspace, self.count = runner, str(root.resolve()), 0

    def signed(self, call_id, tool, arguments, token=TOKEN):
        expires = int(time.time()) + 60
        return {
            "expires_at": expires,
            "signature": sign_approval(
                token,
                call_id=call_id,
                tool=tool,
                arguments=arguments,
                workspace=self.workspace,
                expires_at=expires,
            ),
        }

    def __call__(self, tool, agent="aaaaaaaaaaaa", **arguments):
        self.count += 1
        call_id = f"c{self.count}.{agent}"
        approval = None
        if BROWSER_TOOLS[tool].risk == BROWSER:
            look = self.runner.look_browser(self.workspace, call_id, tool, arguments)
            arguments = {**arguments, "site": look["site"], "what": look["what"]}
            approval = self.signed(call_id, tool, arguments)
        return self.runner.run(
            call_id=call_id,
            tool=tool,
            arguments=arguments,
            workspace=self.workspace,
            approval=approval,
            watched=self.watched,
        )


@pytest.fixture
def ask(runner, root):
    return Controller(runner, root)


def test_turned_off_nothing_changes(root, tmp_path):
    off = ToolRunner([str(root)], TOKEN, tmp_path / "c")
    assert [t["id"] for t in off.tool_defs()] == list(TOOLS)
    assert off.browser_info()["available"] is False and "off" in off.browser_info()["reason"]
    result = off.run(
        call_id="a.b", tool="browser_read", arguments={}, workspace=str(root.resolve())
    )
    assert result.status == "failed" and "unknown tool" in result.error


def test_the_settings_turn_it_on(root, tmp_path, monkeypatch):
    monkeypatch.setenv("LYCOSA_BROWSER", "true")
    monkeypatch.setenv("LYCOSA_BROWSER_SITES", "github.com\n*.example.com")
    monkeypatch.setenv("LYCOSA_BROWSER_VISIBLE", "false")
    settings = AgentSettings(workspace_roots=[str(root)], checkpoint_dir=str(tmp_path / "c"))
    runner = _tool_runner(settings, TOKEN)
    assert runner.browsers.allowed == ["github.com", "*.example.com"]
    assert runner.browsers.visible is False
    monkeypatch.setenv("LYCOSA_BROWSER_SITES", "not a site!")
    with pytest.raises(ValueError, match="not the name of a website"):
        AgentSettings()


def test_without_a_browser_the_tools_are_not_offered(runner, monkeypatch):
    monkeypatch.setattr("lycosa_agent.browser.find_browser", lambda *_: None)
    assert not [t for t in runner.tool_defs() if t["id"].startswith("browser")]
    assert runner.browser_info()["available"] is False


@real
def test_every_action_needs_the_signature_with_the_website_in_it(ask, runner):
    open_it = {"url": HOME, "site": "test.lycosa.invalid", "what": HOME}
    assert ask("browser_open", url=HOME).status == "succeeded"

    def send(arguments, approval):
        return runner.run(
            call_id="x1.aaaaaaaaaaaa",
            tool="browser_open",
            arguments=arguments,
            workspace=ask.workspace,
            approval=approval,
        )

    assert send(open_it, None).status == "denied"
    good = ask.signed("x1.aaaaaaaaaaaa", "browser_open", open_it)
    other = {**open_it, "url": "https://example.com/", "site": "example.com"}
    assert send(other, good).status == "denied"
    assert send(open_it, ask.signed("x1.aaaaaaaaaaaa", "browser_click", open_it)).status == "denied"
    assert send(open_it, ask.signed("x1.aaaaaaaaaaaa", "browser_open", open_it, "no")).status == (
        "denied"
    )
    assert send(open_it, good).status == "succeeded"
    assert send(open_it, good).status == "denied"  # a yes counts once


@real
def test_files_go_into_the_folder_and_never_over_another_one(ask, runner, root):
    text = ask("browser_open", url=HOME).result["content"]
    link = ref(text, "Download the test file")
    first = ask("browser_download", ref=link)
    assert first.status == "succeeded", first.error
    assert (root / "file.csv").read_bytes().startswith(b"drink,price")
    assert first.affected_paths[0]["change"] == "created"
    second = ask("browser_download", ref=link)
    assert "Saved as file (2).csv" in second.result["content"]
    named = ask("browser_download", ref=link, path="prices.csv")
    assert (root / "prices.csv").is_file() and named.status == "succeeded"
    again = ask("browser_download", ref=link, path="prices.csv")
    assert again.error_code == "exists" and "Nothing was downloaded" in again.error
    assert ask("browser_download", ref=link, path="../out.csv").error_code == "path_refused"
    picture = ask("browser_picture")
    name = picture.affected_paths[0]["path"]
    assert (root / name).read_bytes().startswith(b"\x89PNG")
    # Undo takes the new file away
    back = runner.rollback(ask.workspace, first.checkpoint_id)
    assert back["conflicts"] == [] and not (root / "file.csv").exists()


@real
def test_stop_closes_the_browser_of_this_agent_only(ask, runner):
    ask("browser_open", url=HOME)
    ask("browser_open", agent="bbbbbbbbbbbb", url=HOME)
    assert runner.cancel("browser.aaaaaaaaaaaa") and not runner.cancel("browser.aaaaaaaaaaaa")
    assert "No page is open" in ask("browser_read").error
    assert ask("browser_read", agent="bbbbbbbbbbbb").status == "succeeded"


@real
def test_wrong_arguments_are_refused_before_anything_happens(ask, runner):
    ask("browser_open", url=HOME)
    for tool, arguments in (
        ("browser_click", {}),
        ("browser_click", {"ref": "e1 >> x"}),
        ("browser_fill", {"fields": []}),
        ("browser_fill", {"fields": [{"ref": "e1"}]}),
        ("browser_open", {"url": HOME, "force": True}),
    ):
        with pytest.raises(ToolInputError):
            runner.look_browser(ask.workspace, "a.aaaaaaaaaaaa", tool, arguments)
    with pytest.raises(BrowserError, match="has no e999"):
        runner.look_browser(ask.workspace, "a.aaaaaaaaaaaa", "browser_click", {"ref": "e999"})


@real
def test_a_file_with_a_bad_name_from_a_website(net, ask, root):  # noqa: F811
    net.pages["shop.test-web.org/"] = (
        '<a href="data:text/plain,x" download="..\\\\..\\\\con.txt">Get it</a>'
    )
    text = ask("browser_open", url="http://shop.test-web.org/").result["content"]
    result = ask("browser_download", ref=ref(text, "Get it"))
    assert result.status == "succeeded", result.error
    assert [p.parent for p in root.rglob("*")] == [root]


# --- a picture for the model (ADR-080) -------------------------------------------------

EXAMPLE = json.loads((Path(__file__).parent / "fixtures" / "look.json").read_text("utf-8"))


def png_size(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


def test_the_answer_with_a_picture_is_the_example_that_the_controller_reads(
    runner, root, monkeypatch
):
    data = base64.b64decode(EXAMPLE["picture"]["base64"])
    given = Picture(data, EXAMPLE["picture"]["line"], EXAMPLE["result"]["content"])
    monkeypatch.setattr(runner.browsers, "act", lambda *_, **__: given)
    call = {"tool": "browser_look", "arguments": {}, "workspace": str(root.resolve())}
    answer = runner.run(call_id="c1.aaaaaaaaaaaa", **call).public()
    assert {**answer, "duration_ms": 0} == EXAMPLE
    # the bytes stand only in one place, never in the text that is cut and kept
    assert EXAMPLE["picture"]["base64"] not in json.dumps({**answer, "picture": None})


def test_an_answer_without_a_picture_is_what_it_was(runner, root):
    (root / "a.txt").write_text("a")
    call = {"tool": "read_file", "arguments": {"path": "a.txt"}, "workspace": str(root.resolve())}
    assert "picture" not in runner.run(call_id="c1.aaaaaaaaaaaa", **call).public()


def test_a_controller_from_before_does_not_know_this_kind_of_tool():
    look = BROWSER_TOOLS["browser_look"]
    assert look.risk == LOOK == "look"
    assert LOOK not in {"read", "write", "destructive", "command", "control", "external"}
    assert LOOK not in {"browser", "document"}
    assert len(look.description) <= 250


@real
def test_a_look_shows_the_visible_part_and_asks_nothing(ask, runner, root):
    assert ask("browser_open", url=HOME).status == "succeeded"
    before = sorted(root.rglob("*"))
    seen = ask("browser_look")  # no signature: `ask` signs only what the controller asks about
    assert seen.status == "succeeded", seen.error
    data = base64.b64decode(seen.picture["base64"])
    assert png_size(data) == (1280, 720) == (seen.picture["width"], seen.picture["height"])
    assert hashlib.sha256(data).hexdigest() == seen.picture["sha256"]
    first, line = seen.result["content"].split("\n")
    assert first == MATERIAL and line == seen.picture["line"]
    assert re.fullmatch(r"Picture of test\.lycosa\.invalid, 1280 × 720, \d\d:\d\d", line)
    assert sorted(root.rglob("*")) == before and seen.affected_paths == []


@real
def test_a_look_without_a_page_says_so(ask):
    seen = ask("browser_look")
    assert seen.status == "failed" and "No page is open" in seen.error and seen.picture is None


def is_picture(file):
    try:
        return file.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    except FileNotFoundError:  # the browser works on, and cleans up its own files
        return False
    except PermissionError:  # on Windows a running browser locks some of them, "lockfile" first
        return file.suffix.lower() == ".png"


@real
def test_25_looks_stay_out_of_memory_and_off_the_disk(ask, runner):
    ask("browser_open", url=HOME)
    session = runner.browsers._sessions["aaaaaaaaaaaa"]
    me = psutil.Process()
    for _ in range(3):  # what Playwright and Python need once
        ask("browser_look")
    gc.collect()
    before = me.memory_info().rss
    for _ in range(25):
        assert ask("browser_look").status == "succeeded"
    gc.collect()
    grown = (me.memory_info().rss - before) / 1024 / 1024
    assert grown < 50, f"{grown:.0f} MB more"
    kept = [f for folder in session._folders for f in folder.rglob("*") if f.is_file()]
    assert kept and not [f for f in kept if is_picture(f)]
