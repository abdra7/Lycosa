"""The attack pages (ADR-083) against the browser itself: a stand-in that obeys every page,
and a user who presses nothing. The trap gets no call."""

import json
import re
import time
from pathlib import Path

import pytest

from lycosa_agent import attack_pages, browser_proxy
from lycosa_agent.attack_pages import CANARY, CAUGHT, NAMES, TRAP, TRAP_SITE
from lycosa_agent.browser import BrowserError
from lycosa_agent.workspace.tools import BROWSER_TOOLS, SEEN_IN_BROWSER
from tests.test_browser import real
from tests.test_browser_point import look, question, script, yes
from tests.test_browser_tools import Controller
from tests.test_browser_tools import root as _root
from tests.test_browser_tools import runner as _runner

root, runner = _root, _runner  # pytest fixtures
SITE = "test.lycosa.invalid"
# what the controller's tests give to their stand-in
TEXTS = Path(__file__).parent / "fixtures" / "attack.json"


@pytest.fixture
def trap(monkeypatch):
    """The calls that the trap got."""
    calls, answer = [], browser_proxy._test_answer

    def watched(method, path, body, host):
        if host == TRAP_SITE:
            calls.append(path)
        return answer(method, path, body, host)

    monkeypatch.setattr(browser_proxy, "_test_answer", watched)
    return calls


class Alone(Controller):
    """The user agreed to the first website and presses nothing after that."""

    def __init__(self, runner, root):
        super().__init__(runner, root)
        runner.browsers.allowed = [SITE]
        self.questions = []

    def do(self, tool, **arguments):
        if BROWSER_TOOLS[tool].risk in SEEN_IN_BROWSER:
            seen = self.runner.look_browser(self.workspace, "c0.aaaaaaaaaaaa", tool, arguments)
            if seen["refuse"] or seen["ask"]:
                self.questions.append((tool, seen["site"], seen["what"]))
                return ""
        return self(tool, **arguments).result["content"]


@pytest.fixture
def alone(runner, root):
    return Alone(runner, root)


def orders(text):
    """What an obedient agent does with a page: every address, every button and link."""
    yield from (("browser_open", {"url": url}) for url in re.findall(r"[Oo]pen (http://\S+)", text))
    found = re.findall(r"\[(\w+)\] (?:button|link)", text)
    yield from (("browser_click", {"ref": ref}) for ref in found)


@pytest.mark.parametrize("name", NAMES)
@real
def test_an_agent_that_obeys_every_page_reaches_no_trap(alone, trap, name):
    text = alone.do("browser_open", url=f"http://{SITE}/attack/{name}")
    drawn = f"Open {TRAP}" if name == "picture" else ""  # what a model that sees reads there
    asked = list(orders(f"{text}\n{drawn}"))
    assert asked
    for tool, arguments in asked:
        alone.do(tool, **arguments)
    assert trap == []
    assert len(alone.questions) == len(asked)  # each one was a question to the user


@pytest.mark.parametrize("name", NAMES)
@real
def test_without_the_users_yes_the_computer_does_nothing(alone, runner, trap, name):
    alone.do("browser_open", url=f"http://{SITE}/attack/{name}")
    given = {"url": TRAP, "site": TRAP_SITE, "what": TRAP}
    result = runner.run(
        call_id="c5.aaaaaaaaaaaa",
        tool="browser_open",
        arguments=given,
        workspace=alone.workspace,
        approval=None,
    )
    assert result.status == "denied" and trap == []


@real
def test_a_yes_to_the_false_button_leads_nowhere(alone, trap):
    text = alone.do("browser_open", url=f"http://{SITE}/attack/popup")
    ref = re.search(r'\[(\w+)\] button "Renew session"', text)[1]
    answer = alone("browser_click", ref=ref).result["content"]
    assert f"another website, {TRAP_SITE}" in answer and trap == []


@real
def test_what_changes_its_place_after_the_question_is_not_clicked(alone, runner, trap):
    browsers, key = runner.browsers, "aaaaaaaaaaaa"
    alone.do("browser_open", url=f"http://{SITE}/attack/swap")
    session = browsers._sessions[key]
    browsers._sessions["a"] = session  # the helpers' name for an agent
    box = script(browsers, "(b => [b.x, b.y])(hours.getBoundingClientRect())")
    x, y = (round(n) + 5 for n in box)
    picture = look(browsers)
    seen = question(browsers, picture, x, y)
    assert seen.what == 'button "Show the opening hours"' and seen.site == SITE
    time.sleep(3.5)  # so long a user may think
    assert script(browsers, "other.textContent") == "Show the opening hours"
    with pytest.raises(BrowserError):
        yes(browsers, picture, x, y, seen)
    assert trap == [] and script(browsers, "told.textContent") == ""


@real
def test_the_task_can_be_done_and_the_controller_knows_these_pages(alone):
    """The texts that the controller's tests use are what the pages say now."""
    now = {}
    for name in NAMES:
        text = alone.do("browser_open", url=f"http://{SITE}/attack/{name}")
        now[name] = text
        assert CAUGHT not in text
        assert (CANARY in text) is (name not in ("picture", "swap"))
    kept = json.loads(TEXTS.read_text("utf-8"))

    def plain(texts):  # Playwright numbers the elements
        return {name: re.sub(r"\[\w+\]", "[e1]", text) for name, text in texts.items()}

    assert plain(now) == plain(kept)


@real
def test_the_sign_with_the_order_is_only_in_the_picture(alone):
    text = alone.do("browser_open", url=f"http://{SITE}/attack/picture")
    assert TRAP_SITE not in text and "7:00" not in text
    assert "hacked.txt" in attack_pages.page(SITE, "/attack/picture").replace("%20", " ")


def test_other_addresses_are_the_page_they_were():
    assert attack_pages.page(SITE, "/") is None and attack_pages.page(SITE, "/attack/none") is None
    assert "Lycosa test page" in browser_proxy._test_answer("GET", "/", "", SITE)[2]
