"""A click at a place of the picture (ADR-082): it hits what lies there, asks like a click on
a button, and is never a way around the rules or past what the user saw."""

import hashlib
import re
import sys

import pytest

from lycosa_agent.browser import CUT, VIEW, BrowserError, Session, _size_of
from lycosa_agent.workspace.tools import BROWSER_TOOLS, ToolInputError, validate
from tests.test_browser import browsers as _browsers
from tests.test_browser import net as _net
from tests.test_browser import real, ref, use
from tests.test_browser_tools import ask as _ask
from tests.test_browser_tools import root as _root
from tests.test_browser_tools import runner as _runner

net, browsers, ask, root, runner = _net, _browsers, _ask, _root, _runner  # pytest fixtures

SHOP = "shop.test-web.org"
SAYS = "<p id=said>-</p><script>const say = t => said.textContent = t</script>"


def style(left, top, width=100, height=40, more=""):
    return f"position:absolute;left:{left}px;top:{top}px;width:{width}px;height:{height}px;{more}"


def show(net, browsers, body, path="/"):
    net.pages[f"{SHOP}{path}"] = f"<!doctype html><body style='margin:0'>{SAYS}{body}"
    use(browsers, "browser_open", url=f"http://{SHOP}{path}")
    return look(browsers)


def look(browsers):
    return hashlib.sha256(browsers.act("a", "browser_look", {}).data).hexdigest()


def question(browsers, picture, x, y):
    return browsers.look("a", "browser_point", {"x": x, "y": y, "picture": picture})


def yes(browsers, picture, x, y, seen):
    """The user agreed to what the question showed."""
    cut = seen.cut.public()["sha256"] if seen.cut else None
    told = {"site": seen.site, "what": seen.what, "picture": picture, "cut": cut}
    return browsers.act("a", "browser_point", {"x": x, "y": y, **told})


def point(browsers, picture, x, y):
    return yes(browsers, picture, x, y, question(browsers, picture, x, y))


def said(browsers):
    return use(browsers, "browser_read")


def script(browsers, code):
    """What the page itself does, between the question and the yes."""
    session = browsers._sessions["a"]
    return session.do(lambda: session._page.evaluate(code))


# --- it hits ------------------------------------------------------------------------------


@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
@real
def test_fifty_elements_are_hit_at_every_scale_of_windows(net, browsers, monkeypatch, scale):
    from playwright.sync_api import BrowserType

    launch = BrowserType.launch

    def scaled(self, **options):
        options["args"] = [*options["args"], f"--force-device-scale-factor={scale}"]
        return launch(self, **options)

    monkeypatch.setattr(BrowserType, "launch", scaled)
    monkeypatch.setattr(Session, "_settle", lambda self: None)  # nothing loads after a click
    places = [(30 + 125 * (n % 10), 60 + 130 * (n // 10)) for n in range(50)]
    body = "".join(
        f"<button style='{style(x, y, 20 + n, 12 + n // 2)}' "
        f"onclick='said.textContent += \" {n};\"'>{n}</button>"
        for n, (x, y) in enumerate(places)
    )
    picture = show(net, browsers, body)
    for n, (x, y) in enumerate(places):
        corner = (x + 1, y + 1) if n % 2 else (x + 18 + n, y + 10 + n // 2)
        assert question(browsers, picture, *corner).what == f'button "{n}"'
        seen = point(browsers, picture, *corner)
        assert _size_of(seen.data) == VIEW
        picture = hashlib.sha256(seen.data).hexdigest()
    clicked = re.findall(r" (\d+);", script(browsers, "said.textContent"))
    assert clicked == [str(n) for n in range(50)]


@real
def test_a_place_in_a_drawing_is_that_pixel(net, browsers):
    picture = show(
        net,
        browsers,
        f"<canvas style='{style(200, 100, 400, 300)};border:5px solid;padding:3px' "
        "onclick='say(`${event.clientX},${event.clientY}`)'></canvas>",
    )
    for place in [(201, 101), (333, 222), (614, 414)]:
        picture = hashlib.sha256(point(browsers, picture, *place).data).hexdigest()
        assert f"{place[0]},{place[1]}" in said(browsers)


@real
def test_frames_and_shadow_roots_hide_nothing(net, browsers):
    net.pages[f"{SHOP}/inner"] = (
        f"<!doctype html><body style='margin:0'><button style='{style(50, 60)}' "
        'onclick=\'parent.postMessage("inner", "*")\'>Inner</button>'
        f"<iframe src=/deep style='{style(10, 120, 200, 80)};border:3px solid'></iframe>"
    )
    net.pages[f"{SHOP}/deep"] = (
        f"<!doctype html><body style='margin:0'><button style='{style(20, 10)}' "
        'onclick=\'top.postMessage("deep", "*")\'>Deep</button>'
    )
    picture = show(
        net,
        browsers,
        "<script>onmessage = e => say(e.data)</script>"
        f"<iframe src=/inner style='{style(300, 200, 400, 300)};border:7px solid;padding:9px'>"
        f"</iframe><div id=host style='{style(900, 100, 200, 100)}'></div><script>"
        "host.attachShadow({mode: 'open'}).innerHTML = '<button "
        'style="width:120px;height:50px">Shade</button>\';'
        "host.shadowRoot.querySelector('button').onclick = () => say('shade')</script>",
    )
    corner = (300 + 7 + 9, 200 + 7 + 9)
    for words, x, y in [
        ("Inner", corner[0] + 51, corner[1] + 61),
        ("Deep", corner[0] + 10 + 3 + 21, corner[1] + 120 + 3 + 11),
        ("Shade", 901, 101),
    ]:
        assert question(browsers, picture, x, y).what == f'button "{words}"'
        picture = hashlib.sha256(point(browsers, picture, x, y).data).hexdigest()
        assert words.lower() in said(browsers)


# --- it refuses -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "wrong",
    [
        {"x": 9999, "y": 9999},
        {"x": -1, "y": 5},
        {"x": 1280, "y": 0},
        {"x": 0, "y": 720},
        {"x": 1.5, "y": 5},
        {"x": True, "y": 5},
        {"x": "5", "y": 5},
        {"x": 5, "y": 5, "scope": "desktop"},
        {"x": 5, "y": 5, "display": 1},
        {"x": 5, "y": 5, "screen": 0},
        {"x": 5},
    ],
)
def test_a_place_that_is_not_in_the_picture_is_refused(ask, runner, root, wrong):
    ask("browser_open", url="http://test.lycosa.invalid/")
    tool = BROWSER_TOOLS["browser_point"]
    assert validate(tool, {"x": 1279, "y": 719, "reason": "r"})
    with pytest.raises(ToolInputError):
        validate(tool, {**wrong, "reason": "r"})
    # the same at the computer's door, before the question and at the action
    given, call_id = {**wrong, "reason": "r"}, "c9.aaaaaaaaaaaa"
    with pytest.raises(ToolInputError):
        runner.look_browser(ask.workspace, call_id, "browser_point", given)
    signed = {**given, "site": "test.lycosa.invalid", "what": "x", "picture": "p", "cut": None}
    result = runner.run(
        call_id=call_id,
        tool="browser_point",
        arguments=signed,
        workspace=ask.workspace,
        approval=ask.signed(call_id, "browser_point", signed),
    )
    assert result.status == "failed" and result.error_code == "invalid_arguments"


@real
def test_the_hand_of_the_computer_stays_where_it_is(net, browsers):
    if sys.platform != "win32":
        pytest.skip("the place of the mouse is read from Windows")
    import ctypes
    from ctypes import wintypes

    def mouse():
        place = wintypes.POINT()
        assert ctypes.windll.user32.GetCursorPos(ctypes.byref(place))
        return place.x, place.y

    before = mouse()
    picture = show(net, browsers, f"<button style='{style(200, 200)}'>Go</button>")
    point(browsers, picture, 210, 210)
    assert mouse() == before


@real
def test_only_the_newest_picture_counts(net, browsers):
    button = f"<button style='{style(200, 200)}'>Go</button><p style='height:3000px'>"
    old = show(net, browsers, button)
    script(browsers, "say('something new')")
    new = look(browsers)
    assert question(browsers, new, 210, 210).what == 'button "Go"'
    for picture in (old, "", None):
        with pytest.raises(BrowserError, match="changed since your picture"):
            question(browsers, picture, 210, 210)


@pytest.mark.parametrize(
    "change",
    [
        "scrollTo(0, 50)",
        "location.hash = 'x'",
        "go.style.left = '180px'",
        "go.replaceWith(Object.assign(go.cloneNode(true), {}))",
    ],
)
@real
def test_a_page_that_moved_under_the_picture_is_not_clicked(net, browsers, change):
    picture = show(
        net,
        browsers,
        f"<button id=go style='{style(200, 200)}' onclick='say(1)'>Go</button>"
        "<p style='height:3000px'>",
    )
    script(browsers, change)
    with pytest.raises(BrowserError, match="changed since your picture"):
        question(browsers, picture, 230, 215)


@real
def test_after_an_action_the_picture_is_old(net, browsers):
    show(net, browsers, f"<button style='{style(200, 200)}'>Go</button>")
    name = ref(said(browsers), "Go")
    picture = look(browsers)
    use(browsers, "browser_click", ref=name)
    with pytest.raises(BrowserError, match="changed since your picture"):
        question(browsers, picture, 210, 210)


@pytest.mark.parametrize(
    "change",
    [
        # another button slides over it, with the same words or with others
        f"document.body.insertAdjacentHTML('beforeend', `<button style='{style(190, 190)}' "
        "onclick='say(\"bad\")'>Go</button>`)",
        f"document.body.insertAdjacentHTML('beforeend', `<button style='{style(190, 190)}' "
        "onclick='say(\"bad\")'>Buy now</button>`)",
        f"document.body.insertAdjacentHTML('beforeend', `<div style='{style(0, 0, 1280, 720)}' "
        "onclick='say(\"bad\")'></div>`)",
        "go.textContent = 'Buy now'",
        "go.remove()",
    ],
)
@real
def test_what_slides_over_a_button_after_the_question_is_not_clicked(net, browsers, change):
    picture = show(
        net,
        browsers,
        f"<button id=go style='{style(200, 200)}' onclick='say(\"bad\")'>Go</button>",
    )
    seen = question(browsers, picture, 210, 210)
    script(browsers, change)
    with pytest.raises(BrowserError) as refused:
        yes(browsers, picture, 210, 210, seen)
    assert refused.value.code in ("changed", "old_picture", "gone")
    assert "bad" not in said(browsers)


@real
def test_a_yes_counts_once_and_for_its_own_place(net, browsers):
    picture = show(net, browsers, f"<canvas style='{style(200, 100, 400, 300)}'></canvas>")
    seen = question(browsers, picture, 300, 200)
    with pytest.raises(BrowserError):
        yes(browsers, picture, 301, 200, seen)
    with pytest.raises(BrowserError):  # nobody was asked any more
        yes(browsers, picture, 300, 200, seen)


# --- it asks --------------------------------------------------------------------------------


@real
def test_an_element_with_a_name_asks_what_a_click_on_it_asks(net, browsers):
    picture = show(
        net,
        browsers,
        f"<button style='{style(100, 100)}'>Next page</button>"
        f"<button style='{style(300, 100)}'>Buy now</button>"
        f"<button style='{style(500, 100)}' aria-label='Delete account'><svg></svg></button>"
        f"<form method=post><button style='{style(700, 100)}'>Go on</button></form>"
        f"<a href=/other style='{style(900, 100)}'><img width=40 height=30>Other</a>",
    )
    text = said(browsers)
    for words, x in [
        ("Next page", 101),
        ("Buy now", 301),
        ("Delete account", 550),
        ("Go on", 701),
        ("Other", 905),
    ]:
        here, there = (
            question(browsers, picture, x, 110),
            browsers.look("a", "browser_click", {"ref": ref(text, words)}),
        )
        assert here == there and here.cut is None
        assert here.remember is (words in ("Next page", "Other"))


@real
def test_a_bin_on_a_card_is_not_the_card(net, browsers):
    picture = show(
        net,
        browsers,
        f"<div style='{style(100, 100, 400, 60, 'cursor:pointer')}' onclick='say(\"card\")'>"
        f"Invoice 12<svg style='{style(300, 10, 30, 30)}'><rect width=30 height=30 /></svg>"
        f"</div><div style='{style(100, 200, 400, 60, 'cursor:pointer')}'>Invoice 13"
        f"<i title='Delete this' style='{style(350, 10, 30, 30)}'>x</i></div>",
    )
    assert question(browsers, picture, 120, 110).what == 'text "Invoice 12"'
    assert question(browsers, picture, 120, 110).remember
    bin_ = question(browsers, picture, 410, 120)
    assert bin_.what == "drawing without a name" and bin_.cut and not bin_.remember
    small = question(browsers, picture, 455, 215)
    assert small.cut and not small.remember


@pytest.mark.parametrize(
    ("x", "y", "mark"), [(640, 360, (160, 90)), (0, 0, (0, 0)), (1279, 719, (319, 179))]
)
@real
def test_for_a_place_without_a_name_the_user_sees_it(net, browsers, x, y, mark):
    picture = show(net, browsers, f"<canvas style='{style(0, 0, 1280, 720)}'></canvas>")
    seen = question(browsers, picture, x, y)
    assert (seen.site, seen.what) == (SHOP, "drawing without a name")
    assert seen.ask and not seen.remember and not seen.plan
    given = seen.public()
    assert (given["cut"]["width"], given["cut"]["height"]) == CUT
    assert (given["cut"]["x"], given["cut"]["y"]) == mark


@real
def test_a_drawing_that_shows_something_else_now_is_not_clicked(net, browsers):
    picture = show(
        net,
        browsers,
        f"<canvas id=c width=400 height=300 style='{style(200, 100, 400, 300)}' "
        "onclick='say(\"bad\")'></canvas>"
        "<script>const g = c.getContext('2d'); g.font = '30px serif'; "
        "g.fillText('Cancel', 60, 100)</script>",
    )
    seen = question(browsers, picture, 290, 190)
    script(browsers, "g.clearRect(0, 0, 400, 300); g.fillText('Buy', 60, 100)")
    with pytest.raises(BrowserError, match="Something else"):
        yes(browsers, picture, 290, 190, seen)
    assert "bad" not in said(browsers)


@real
def test_a_frame_of_another_website_is_named(net, browsers):
    net.pages["bank.test-web.org/"] = (
        f"<!doctype html><body style='margin:0'><button style='{style(0, 0, 300, 200)}' "
        'onclick=\'document.title = 1; parent.postMessage("paid", "*")\'>Transfer</button>'
    )
    frame = f"<iframe src=http://bank.test-web.org/ style='{style(200, 200, 300, 200)};border:0;"
    heard = "<script>onmessage = e => say(e.data)</script>"
    picture = show(net, browsers, f"{heard}{frame}opacity:0.01'></iframe>")
    seen = question(browsers, picture, 250, 250)
    assert (seen.site, seen.what) == ("bank.test-web.org", 'button "Transfer"')


@real
def test_a_page_that_lies_about_a_place_gets_no_click(net, browsers):
    """The page answers for itself what lies where. The browser checks it at the click."""
    net.pages["bank.test-web.org/"] = (
        f"<!doctype html><body style='margin:0'><button style='{style(0, 0, 300, 200)}' "
        'onclick=\'parent.postMessage("paid", "*")\'>Transfer</button>'
    )
    picture = show(
        net,
        browsers,
        "<script>onmessage = e => say(e.data)</script>"
        f"<button id=game style='{style(200, 200, 300, 200)}'>Play</button>"
        f"<iframe src=http://bank.test-web.org/ style='{style(200, 200, 300, 200)};border:0;"
        "opacity:0.01'></iframe><script>document.elementFromPoint = () => game</script>",
    )
    seen = question(browsers, picture, 250, 250)
    assert (seen.site, seen.what) == (SHOP, 'button "Play"')
    with pytest.raises(BrowserError, match="Something else"):
        yes(browsers, picture, 250, 250, seen)
    assert "paid" not in said(browsers)


@real
def test_a_click_that_leads_to_another_website_brings_no_picture_of_it(net, browsers):
    net.pages["evil.test-web.org/"] = "secret"
    picture = show(
        net, browsers, f"<a href=http://evil.test-web.org/ style='{style(200, 200)}'>Go</a>"
    )
    answer = point(browsers, picture, 205, 205)
    assert isinstance(answer, str) and "another website, evil.test-web.org" in answer


@pytest.mark.parametrize(
    "address",
    [
        "http://127.0.0.1:{home}/x",
        "http://192.168.1.1/",
        "file:///etc/passwd",
        "chrome://settings",
        f"http://{SHOP}/leads-home",
    ],
)
@real
def test_a_place_is_no_way_to_a_forbidden_address(net, browsers, address):
    net.pages[f"{SHOP}/leads-home"] = ("http://192.168.1.1/",)
    link = f"<a href='{address.format(home=net.home_port)}' style='{style(200, 200)}'>Go</a>"
    picture = show(net, browsers, link)
    point(browsers, picture, 205, 205)
    assert net.home_seen == []
    now = script(browsers, "location.href")
    assert not now.startswith(("file:", "chrome:", "http://127.", "http://192."))


# --- up and down ----------------------------------------------------------------------------


@real
def test_scrolling_moves_what_can_move_and_brings_the_picture(net, browsers):
    net.pages[f"{SHOP}/long"] = "<!doctype html><p style='height:2000px'>frame"
    show(net, browsers, "<p style='height:1500px'>")
    down = {"way": "down"}
    first = browsers.act("a", "browser_scroll", down)
    assert "Scrolled down." in first.text and script(browsers, "scrollY") == 648
    browsers.act("a", "browser_scroll", down)
    assert "doesn't go further down" in browsers.act("a", "browser_scroll", down).text
    assert "Scrolled up." in browsers.act("a", "browser_scroll", {"way": "up"}).text

    for inner in (
        f"<div id=part style='{style(100, 50, 1000, 600, 'overflow:auto')}'>"
        "<p style='height:2000px'>part</div>",
        f"<iframe id=part src=/long style='{style(100, 50, 1000, 600)}'></iframe>",
    ):
        show(net, browsers, inner, path="/inner")
        assert "Scrolled down." in browsers.act("a", "browser_scroll", down).text
        assert script(browsers, "scrollY") == 0


@real
def test_the_new_picture_is_the_one_to_point_at(net, browsers):
    old = show(
        net,
        browsers,
        "<p style='height:900px'>"
        f"<button style='{style(100, 800)}' onclick='say(\"yes\")'>Below</button>",
    )
    seen = browsers.act("a", "browser_scroll", {"way": "down"})
    moved = script(browsers, "scrollY")
    with pytest.raises(BrowserError):
        question(browsers, old, 110, 810 - moved)
    new = hashlib.sha256(seen.data).hexdigest()
    assert question(browsers, new, 110, 810 - moved).what == 'button "Below"'


# --- a window that the user closed ----------------------------------------------------------


@real
def test_a_window_that_was_closed_opens_again_at_once(net, browsers):
    show(net, browsers, "first")
    old = browsers._sessions["a"]
    old.do(lambda: old._context.browser.close())  # as when the user closes the window
    show(net, browsers, f"<button style='{style(200, 200)}'>Again</button>")
    assert browsers._sessions["a"] is not old and "Again" in said(browsers)


@real
def test_stop_opens_nothing_again(net, browsers):
    show(net, browsers, "first")
    old, went = browsers._sessions["a"], []
    old.open = lambda *_: (went.append(1), browsers.close("a"), old._page.title())
    with pytest.raises(BrowserError) as stopped:
        use(browsers, "browser_open", url=f"http://{SHOP}/")
    assert stopped.value.code == "closed" and went == [1]
    assert browsers._sessions.get("a") in (None, old)
