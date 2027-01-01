"""Which browser the agent uses, its mouse in the window, and that a dead address of a
website doesn't make a page wait (ADR-085)."""

import asyncio
import hashlib
import sys
import time

import pytest

from lycosa_agent import browser, browser_proxy
from lycosa_agent.browser import Browsers, find_browser, installed_browsers
from lycosa_agent.config import AgentSettings
from tests.test_browser import browsers as _browsers
from tests.test_browser import net as _net
from tests.test_browser import real, ref, use
from tests.test_browser_point import point, question, said, script, show, style

net, browsers = _net, _browsers  # pytest fixtures


# --- the choice -----------------------------------------------------------------------------


@pytest.fixture
def windows(monkeypatch, tmp_path):
    """A Windows computer with these browsers."""

    def have(*keys):
        for key, _, tail, *_ in browser.BROWSERS:
            if key in keys:
                path = tmp_path / tail.replace("\\", "/")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(browser, "BROWSERS", _slashes(browser.BROWSERS))
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    return have


def _slashes(browsers_):
    return tuple((k, n, w.replace("\\", "/"), *rest) for k, n, w, *rest in browsers_)


def test_the_browser_that_the_owner_chose_is_used(windows):
    windows("edge", "chrome", "brave")
    assert list(installed_browsers()) == ["edge", "chrome", "brave"]
    assert find_browser()[0] == "edge"
    key, path = find_browser("brave")
    assert key == "brave" and path.endswith("brave.exe")
    info = Browsers(app="brave").info()
    assert info["browser"] == "Brave"
    assert [b["name"] for b in info["browsers"]] == ["Microsoft Edge", "Google Chrome", "Brave"]


def test_only_brave_is_enough(windows):
    windows("brave")
    assert find_browser()[0] == "brave"


def test_a_chosen_browser_that_is_gone_is_said_and_no_other_is_taken(windows):
    windows("edge")
    info = Browsers(app="brave").info()
    assert not info["available"] and "Brave isn't on this computer any more" in info["reason"]
    assert info["browsers"] == [{"id": "edge", "name": "Microsoft Edge"}]
    assert Browsers(app="brave").path() is None


def test_only_known_browsers_can_be_chosen():
    assert AgentSettings(browser_app="brave").browser_app == "brave"
    for wrong in ("duckduckgo", r"C:\evil.exe"):
        with pytest.raises(ValueError, match="unknown browser"):
            AgentSettings(browser_app=wrong)


# --- the mouse ------------------------------------------------------------------------------

WHERE = """(() => { const el = document.getElementById('lycosa-agent-mouse');
  if (!el) return null;
  const at = new DOMMatrix(getComputedStyle(el).transform); return [at.e, at.f]; })()"""


@pytest.fixture
def watched(browsers):
    """As with a window that the user sees."""
    use(browsers, "browser_open", url="http://test.lycosa.invalid/")
    browsers.visible = True
    return browsers


@real
def test_the_agents_mouse_goes_to_where_it_clicks(net, watched):
    body = f"<button style='{style(200, 100)}' onclick='say(1)'>Go</button>"
    picture = show(net, watched, body)
    assert script(watched, WHERE) == [640, 360]
    point(watched, picture, 210, 110)
    assert script(watched, WHERE) == [210, 110]
    use(watched, "browser_click", ref=ref(said(watched), "Go"))
    assert script(watched, WHERE) == [250, 120]


@real
def test_it_is_in_no_picture_no_text_and_under_no_click(net, watched):
    name = watched._sessions["a"].name = "Prospector"
    canvas = f"<canvas style='{style(0, 0, 1280, 720)}'></canvas>"
    with_mouse = show(net, watched, canvas)
    assert script(watched, WHERE) and name not in said(watched)
    seen = question(watched, with_mouse, 645, 365)  # right under it
    assert seen.what == "drawing without a name"
    script(watched, "document.getElementById('lycosa-agent-mouse').remove()")
    alone = hashlib.sha256(watched.act("a", "browser_look", {}).data).hexdigest()
    assert alone == with_mouse


@real
def test_a_hidden_window_has_no_mouse(net, browsers):
    show(net, browsers, "x")
    assert script(browsers, WHERE) is None


@real
def test_the_name_of_the_agent_comes_with_the_call(net, watched):
    given = {"url": "http://test.lycosa.invalid/", "site": "test.lycosa.invalid"}
    watched.act("a", "browser_open", {**given, "what": given["url"]}, "Prospector\n" + "x" * 99)
    name = watched._sessions["a"].name
    assert name.startswith("Prospector x") and len(name) <= 41


# --- the way to a website -------------------------------------------------------------------


def connections(monkeypatch, answers):
    asked = []

    async def connect(address, port):
        asked.append(address)
        wait = answers[address]
        if wait is None:
            raise OSError("refused")
        await asyncio.sleep(wait)
        return address, None

    monkeypatch.setattr(asyncio, "open_connection", connect)
    return asked


def test_a_dead_address_costs_a_moment_and_not_fifteen_seconds(monkeypatch):
    answers = {"2001:db8::1": 60, "2001:db8::2": 60, "192.0.2.1": 0.01}
    asked = connections(monkeypatch, answers)
    started = time.monotonic()
    found = asyncio.run(browser_proxy._first(list(answers), 443))
    assert found[0] == "192.0.2.1" and time.monotonic() - started < 2
    assert asked == ["2001:db8::1", "192.0.2.1"]


def test_an_address_that_refuses_is_followed_at_once_and_none_is_none(monkeypatch):
    connections(monkeypatch, {"192.0.2.1": None, "192.0.2.2": 0})
    assert asyncio.run(browser_proxy._first(["192.0.2.1", "192.0.2.2"], 443))[0] == "192.0.2.2"
    connections(monkeypatch, {"192.0.2.1": None})
    assert asyncio.run(browser_proxy._first(["192.0.2.1"], 443)) is None


def test_a_name_is_looked_up_once_and_one_that_leads_home_never_stays(monkeypatch):
    import socket

    asked, address = [], ["93.184.215.14"]

    def lookup(host, port, *_, **__):
        asked.append(host)
        return [(socket.AF_INET, 1, 6, "", (address[0], port))]

    monkeypatch.setattr(browser_proxy, "_known", {})
    monkeypatch.setattr(socket, "getaddrinfo", lookup)

    async def twice(host):
        return [await browser_proxy._addresses(host, 443) for _ in range(2)]

    assert asyncio.run(twice("good.test-web.org")) == [["93.184.215.14"]] * 2 and len(asked) == 1
    address[0] = "192.168.1.1"
    for _ in range(2):
        with pytest.raises(browser_proxy.Refused):
            asyncio.run(twice("home.test-web.org"))
    assert len(asked) == 3


# --- Edge's own button on pictures (F-58) ---------------------------------------------------


@pytest.mark.parametrize("edge", [True, False])
@real
def test_in_edge_the_mouse_leaves_a_picture_after_the_click(net, browsers, monkeypatch, edge):
    dot = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=="
    picture = show(net, browsers, f"<img src='{dot}' style='{style(200, 100)}' onclick='say(1)'>")
    # Said for both: on Windows the browser of these tests is the real Edge
    name = r"C:\Microsoft\Edge\msedge.exe" if edge else r"C:\Google\Chrome\chrome.exe"
    monkeypatch.setattr(browsers, "path", lambda: name)
    point(browsers, picture, 210, 110)
    assert script(browsers, "said.textContent") == "1"
    assert script(browsers, "!!document.querySelector('img:hover')") is not edge


@real
def test_in_edge_an_open_menu_stays_open(net, browsers, monkeypatch):
    rule = "<style>#m p {display:none} #m:hover p {display:block}</style>"
    menu = f"<div id=m style='{style(200, 100)}'><button>Menu</button><p>Item</p></div>"
    picture = show(net, browsers, rule + menu)
    monkeypatch.setattr(browsers, "path", lambda: "msedge.exe")
    point(browsers, picture, 210, 110)
    assert script(browsers, "getComputedStyle(document.querySelector('#m p')).display") == "block"
