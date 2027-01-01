"""In a talk with the voice assistant the user watches: Lycosa's browser has a window there and
comes to the front, whatever the owner chose for agents that work alone (F-68)."""

import psutil
import pytest

from lycosa_agent.browser import Browsers
from lycosa_agent.config import AgentSettings
from lycosa_agent.main import _tool_runner
from lycosa_agent.workspace.computer import Computer
from lycosa_agent.workspace.tools import ToolRunner
from tests.test_browser import net as _net
from tests.test_browser import real, ref
from tests.test_browser_choice import WHERE
from tests.test_browser_point import said, script
from tests.test_browser_tools import HOME, TOKEN, Controller
from tests.test_browser_tools import root as _root

net, root = _net, _root  # pytest fixtures


@pytest.fixture
def started(monkeypatch):
    """Whether each browser was started with a window. Here none has one: there is no screen."""
    from playwright.sync_api import BrowserType

    launch, windows = BrowserType.launch, []

    def without_a_screen(self, **options):
        windows.append(not options["headless"])
        return launch(self, **{**options, "headless": True})

    monkeypatch.setattr(BrowserType, "launch", without_a_screen)
    return windows


@pytest.fixture
def talk(root, tmp_path, started):
    """The owner hides the window. `front` has the programs that were brought to the front."""
    front = []
    browsers = Browsers(visible=False, front=front.append)
    runner = ToolRunner([str(root)], TOKEN, tmp_path / "c", browsers=browsers)
    made = Controller(runner, root)
    made.watched, made.front, made.browsers = True, front, browsers
    yield made
    runner.shutdown()


@real
def test_in_a_talk_the_window_shows_although_the_owner_hides_it(net, talk, started):
    assert talk("browser_open", agent="a", url=HOME).status == "succeeded"
    assert started == [True]
    assert script(talk.browsers, WHERE) == [640, 360]  # its mouse is there too


@real
def test_an_agent_that_works_alone_keeps_to_the_owners_switch(net, talk, started):
    talk.watched = False
    assert talk("browser_open", agent="a", url=HOME).status == "succeeded"
    assert started == [False] and talk.front == []
    assert script(talk.browsers, WHERE) is None


@real
def test_its_window_comes_to_the_front_for_what_the_user_wants_to_see(net, talk):
    talk("browser_open", agent="a", url=HOME)
    assert len(talk.front) == 1
    told = psutil.Process(talk.front[0]).cmdline()
    assert any(word.startswith("--user-data-dir=") for word in told)  # the browser itself
    assert not any(word.startswith("--type=") for word in told)
    talk("browser_click", agent="a", ref=ref(said(talk.browsers), "button"))
    talk("browser_scroll", agent="a", way="down")
    assert len(talk.front) == 3
    talk("browser_read", agent="a")  # the user may look at something else meanwhile
    assert len(talk.front) == 3


@real
def test_a_window_that_stays_behind_is_no_fault_of_the_page(net, talk):
    def refuses(_):
        raise RuntimeError("Windows didn't let it")

    talk.browsers.front = refuses
    assert talk("browser_open", agent="a", url=HOME).status == "succeeded"


def test_lycosas_own_program_brings_it_to_the_front(root, tmp_path, monkeypatch):
    """Also when the assistant may not use this computer: this is Lycosa's own window."""
    asked = []
    monkeypatch.setattr(Computer, "available", lambda self: True)
    monkeypatch.setattr(Computer, "act", lambda self, *asks: asked.append(asks))
    settings = AgentSettings(
        workspace_roots=[str(root)],
        checkpoint_dir=str(tmp_path / "c"),
        browser=True,
        computer_program=str(tmp_path / "lycosa"),
    )
    runner = _tool_runner(settings, TOKEN)
    assert runner.computer is None
    runner.browsers.front(4321)
    assert asked == [("show_program", {"process": 4321})]
