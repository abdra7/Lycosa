"""A click at a place of the picture (ADR-082), seen from the controller: who gets the
pointer, which picture a place means, what is refused before anybody is asked, and that the
rules are those of a click on a button."""

import copy
import hashlib
import json
import uuid

import httpx
import pytest

from app.agent_runtime import gallery, looks, pointing, runtime
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_agent_browser import SEEN, tool
from tests.test_agent_browser import web as _web
from tests.test_agent_look import EXAMPLE, LINE, LISTING, Model, click, told
from tests.test_agent_sessions import AGENT, new_session, reply, say, setup, state

web = _web  # pytest fixtures
assert setup

SHA = EXAMPLE["picture"]["sha256"]
WIDTH, HEIGHT = EXAMPLE["picture"]["width"], EXAMPLE["picture"]["height"]
NUMBER = {"type": "integer", "minimum": 0}
POINT = tool(
    "browser_point",
    "point",
    x={**NUMBER, "maximum": 1279},
    y={**NUMBER, "maximum": 719},
    reason={"type": "string", "minLength": 1, "maxLength": 200},
)
SCROLL = tool("browser_scroll", "look", way={"type": "string", "enum": ["up", "down"]})
ALL = {**LISTING, "tools": [*LISTING["tools"], POINT, SCROLL]}


def look(number=1):
    return reply("", [(f"look{number}", "browser_look", {})])


def point(number=1, x=640, y=360, **more):
    given = {"x": x, "y": y, "reason": "to open the map", **more}
    return reply("", [(f"p{number}", "browser_point", given)])


@pytest.fixture
def points(client, setup, monkeypatch, web):  # noqa: F811
    class Points:
        way = pointing.PIXELS
        seen = dict(SEEN)
        sid = ""

        def __init__(self):
            self.asked, self.run_there = [], []
            monkeypatch.setattr(pointing, "way_of", lambda provider, model: self.way)

        async def run(self, *replies, mode="agent", **options):
            self.model = Model(monkeypatch, *replies, **options)
            made = await new_session(client, setup, web.mock, mode=mode, agent={"browser": True})
            self.sid = made.json()["id"]
            web.mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=ALL))
            web.mock.post(f"{AGENT}/tools/look-browser").mock(side_effect=self._look)
            web.mock.post(f"{AGENT}/tools/execute").mock(side_effect=self._act)
            web.mock.post(f"{AGENT}/tools/cancel").respond(200, json={"cancelled": True})
            await say(client, setup, self.sid)
            return await self.now()

        def _look(self, request):
            self.asked.append(json.loads(request.content))
            return httpx.Response(200, json=self.seen)

        def _act(self, request):
            asked = json.loads(request.content)
            self.run_there.append(asked)
            if asked["tool"] in looks.TOOLS:
                answer = copy.deepcopy(EXAMPLE)
                if asked["tool"] != looks.TOOL:
                    answer["result"]["content"] = f"Did it.\n{answer['result']['content']}"
                return httpx.Response(200, json={**answer, "call_id": asked["call_id"]})
            return httpx.Response(200, json={"status": "succeeded", "result": {"content": "ok"}})

        async def now(self):
            session, events = await state(client, setup, self.sid)
            questions = [e["payload"] for e in events if e["kind"] == "approval_requested"]
            return session, events, questions

        async def decide(self, question, decision="approve", **more):
            path = f"/api/v1/agent/sessions/{self.sid}/approvals/{question['approval_id']}"
            answer = await client.post(
                path, headers=setup.headers, json={"decision": decision, **more}
            )
            assert answer.status_code in (200, 202), answer.text
            await runtime.wait(uuid.UUID(self.sid))
            return await self.now()

        def offered(self, step=0):
            return {t.name: t for t in self.model.requests[step].tools}

        def clicks(self):
            return [c["arguments"] for c in self.run_there if c["tool"] == "browser_point"]

        def told(self):
            return told(self.model.requests[-1])[-1]

    return Points()


# --- who gets it, and how it counts ---------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "model", "way"),
    [
        ("anthropic", "claude-opus-5-6", "pixels"),
        ("openrouter", "anthropic/claude-sonnet-5.6", "pixels"),
        ("claude_subscription", "opus", "pixels"),
        ("openai", "gpt-5.4", "pixels"),
        ("openai", "gpt-5.10-mini", "pixels"),
        ("openai", "gpt-6-astra", "pixels"),
        ("gemini", "gemini-3.1-pro-preview", "thousand"),
        ("gemini", "models/gemini-4-flash", "thousand"),
        ("gemini", "gemini-flash-latest", "thousand"),
        # nobody documents it, or it is older than what is documented
        ("openai", "gpt-5", None),
        ("openai", "gpt-5.3-codex", None),
        ("openai", "gpt-4o", None),
        ("ollama", "gpt-oss:20b", None),
        ("gemini", "gemini-2.5-flash", None),
        ("ollama", "qwen3-vl:8b", None),
        ("ollama", "qwen2.5vl:7b", None),
        ("ollama", "claude2-alpaca", None),
    ],
)
def test_only_a_documented_way_of_counting_is_used(provider, model, way):
    assert pointing.way_of(provider, model) == way


async def test_each_model_is_told_its_own_numbers(points):
    await points.run(reply("done"))
    x = points.offered()["browser_point"].parameters["properties"]["x"]
    assert x["maximum"] == 1279 and x["description"].startswith("Pixels")
    points.way = pointing.THOUSAND
    await points.run(reply("done"))
    spec = points.offered()["browser_point"].parameters
    assert spec["properties"]["y"]["maximum"] == 999
    assert (
        spec["properties"]["y"]["description"] == "0 to 999 across the picture, from its top edge"
    )
    assert set(spec["properties"]) == {"x", "y", "reason"}


async def test_without_a_known_way_there_is_no_pointer_and_still_the_picture(points):
    points.way = None
    await points.run(point(), reply("done"))
    assert {"browser_look", "browser_scroll", "browser_click"} <= set(points.offered())
    assert "browser_point" not in points.offered() and not points.run_there


async def test_plan_mode_looks_and_scrolls_and_never_points(points):
    await points.run(look(), point(), reply("done"), mode="plan")
    assert "browser_scroll" in points.offered() and "browser_point" not in points.offered()
    assert not points.clicks() and not points.asked


async def test_a_model_that_turned_out_to_be_blind_gets_neither(points):
    from app.llm.errors import InvalidRequestError

    await points.run(look(), point(), reply("done"), refuses=InvalidRequestError(status=400))
    assert not {"browser_look", "browser_scroll", "browser_point"} & set(points.offered(-1))
    assert not points.clicks() and not points.asked


# --- the place ------------------------------------------------------------------------------


async def test_the_question_and_the_signature_hold_the_place_and_the_picture(points):
    session, _, asked = await points.run(look(), point(), reply("done"))
    signed = {
        "x": 640,
        "y": 360,
        "reason": "to open the map",
        "picture": SHA,
        "site": "github.com",
        "what": 'button "Star"',
    }
    assert session["status"] == "awaiting_approval" and asked[0]["arguments"] == signed
    assert points.asked[0]["arguments"] == {k: signed[k] for k in ("x", "y", "reason", "picture")}
    session, _, _ = await points.decide(asked[0])
    done = points.run_there[-1]
    assert done["arguments"] == signed and session["status"] == "idle"
    assert done["approval"]["signature"] == runtime.sign_approval(
        "test-agent-token-0123456789abcdef",
        call_id=done["call_id"],
        tool="browser_point",
        arguments=signed,
        workspace=done["workspace"],
        expires_at=done["approval"]["expires_at"],
    )


@pytest.mark.parametrize(
    ("said", "pixel"), [((0, 0), (0, 0)), ((500, 500), (640, 360)), ((999, 999), (1279, 719))]
)
async def test_a_place_out_of_a_thousand_is_counted_back(points, said, pixel):
    points.way = pointing.THOUSAND
    await points.run(look(), point(x=said[0], y=said[1]), reply("done"))
    x, y = (points.asked[0]["arguments"][k] for k in "xy")
    assert (WIDTH, HEIGHT) == (1280, 720)
    assert (x, y) == pixel


@pytest.mark.parametrize(
    ("way", "wrong"),
    [
        ("pixels", {"x": 9999, "y": 9999}),
        ("pixels", {"x": -1, "y": 5}),
        ("pixels", {"x": 1280, "y": 0}),
        ("pixels", {"x": 0, "y": 720}),
        ("pixels", {"x": 1.5}),
        ("pixels", {"x": True}),
        ("pixels", {"scope": "desktop"}),
        ("pixels", {"display": 1}),
        ("pixels", {"screen": 0}),
        ("pixels", {"picture": SHA}),
        ("pixels", {"site": "github.com", "what": 'button "Star"'}),
        ("thousand", {"x": 1000, "y": 5}),
        ("thousand", {"x": 640, "y": 1200}),
    ],
)
async def test_what_is_no_place_in_the_picture_reaches_nobody(points, way, wrong):
    points.way = way
    session, _, asked = await points.run(look(), point(**wrong), reply("done"), mode="autonomous")
    assert session["status"] == "idle" and not asked
    assert not points.asked and not points.clicks()
    assert "Nothing was done" in points.told()


# --- the picture ----------------------------------------------------------------------------


async def test_without_a_picture_there_is_no_place(points):
    await points.run(point(), reply("done"))
    assert "Look with browser_look first" in points.told() and not points.asked


async def test_a_picture_that_the_model_did_not_see_yet_does_not_count(points):
    both = [("l1", "browser_look", {}), ("p1", "browser_point", {"x": 1, "y": 1, "reason": "r"})]
    await points.run(reply("", both), reply("done"))
    assert "Look with browser_look first" in points.told() and not points.asked


async def test_after_another_action_the_model_looks_again(points):
    points.seen = {**SEEN, "ask": False}
    await points.run(look(), click(), point(), look(2), point(2), reply("done"))
    assert [c["arguments"].get("ref") for c in points.asked] == ["e5", None]
    assert len(points.clicks()) == 1


@pytest.mark.parametrize("first", ["browser_point", "browser_scroll"])
async def test_a_click_and_a_scroll_bring_the_next_picture(points, first):
    points.seen = {**SEEN, "ask": False}
    start = point() if first == "browser_point" else reply("", [("p1", first, {"way": "down"})])
    _, events, _ = await points.run(look(), start, point(2), reply("done"))
    assert points.model.pictures() == [[], ["look1"], ["p1"], ["p2"]]
    assert points.clicks()[-1]["picture"] == SHA
    shown = [e["payload"].get("picture") for e in events if e["kind"] == "tool_result"]
    assert shown == [LINE, LINE, LINE]
    mouse = [e["payload"].get("mouse") for e in events if e["kind"] == "tool_result"]
    where = {"x": 640, "y": 360}
    assert mouse == [None, where if first == "browser_point" else None, where]
    assert all(c["agent_name"] for c in points.run_there)
    assert "any more" in told(points.model.requests[-1])[1]


async def test_a_click_that_leads_away_is_text_and_leaves_no_picture_to_point_at(points):
    points.seen = {**SEEN, "ask": False}
    there = points._act

    def away(request):
        answer = there(request)
        if json.loads(request.content)["tool"] != "browser_point":
            return answer
        text = "Clicked it. The page led to another website"
        return httpx.Response(200, json={"status": "succeeded", "result": {"content": text}})

    points._act = away
    _, events, _ = await points.run(look(), point(), point(2), reply("done"))
    results = [e["payload"] for e in events if e["kind"] == "tool_result"]
    assert results[1]["status"] == "succeeded" and "picture" not in results[1]
    assert len(points.clicks()) == 1 and "Look with browser_look first" in points.told()
    told_ = told(points.model.requests[-1])
    assert "led to another website" in told_[1] and "any more" not in told_[1]


async def test_a_click_whose_picture_broke_is_still_a_click(points):
    points.seen = {**SEEN, "ask": False}
    there = points._act

    def broken(request):
        answer = there(request).json()
        if json.loads(request.content)["tool"] == "browser_point":
            answer["picture"]["sha256"] = hashlib.sha256(b"other").hexdigest()
        return httpx.Response(200, json=answer)

    points._act = broken
    _, events, _ = await points.run(look(), point(), reply("done"))
    result = [e["payload"] for e in events if e["kind"] == "tool_result"][-1]
    assert result["status"] == "succeeded" and "picture" not in result
    assert "Did it. The picture didn't arrive whole" in points.told()


# --- the rules ------------------------------------------------------------------------------


async def test_dont_ask_again_is_that_of_a_click_on_this_website(points):
    _, _, asked = await points.run(look(), point(), point(2), click(3), reply("done"))
    assert asked[0]["suggestions"] == ["browser_click@github.com"]
    session, _, asked = await points.decide(asked[0], remember=True)
    assert session["status"] == "idle" and len(asked) == 1 and len(points.clicks()) == 2


async def test_what_always_asks_asks_here_too(points):
    points.seen = {**SEEN, "what": 'button "Buy now"', "remember": False}
    _, _, asked = await points.run(look(), point(), reply("done"), mode="autonomous")
    assert asked[0]["suggestions"] == [] and not points.clicks()


async def test_no_is_no(points):
    _, _, asked = await points.run(look(), point(), reply("done"))
    await points.decide(asked[0], "reject")
    assert not points.clicks() and "rejected" in points.told()


# --- a place without a name -----------------------------------------------------------------

CUT = {**EXAMPLE["picture"], "x": 160, "y": 90}
PLACE = {**SEEN, "what": "drawing without a name", "ask": True, "remember": True, "cut": CUT}


async def picture(client, setup, sid, name, headers=None):  # noqa: F811
    path = f"/api/v1/agent/sessions/{sid}/pictures/{name}"
    return await client.get(path, headers=headers or setup.headers)


@pytest.mark.parametrize("mode", ["agent", "autonomous"])
async def test_a_place_without_a_name_always_asks_and_shows_it(points, client, setup, mode):  # noqa: F811
    points.seen = PLACE
    _, _, asked = await points.run(look(), point(), reply("done"), mode=mode)
    (question,) = asked
    assert question["suggestions"] == [] and not points.clicks()
    place = question["place"]
    assert {k: place[k] for k in ("x", "y", "width", "height")} == {
        "x": 160,
        "y": 90,
        "width": WIDTH,
        "height": HEIGHT,
    }
    assert EXAMPLE["picture"]["base64"] not in json.dumps(question)
    got = await picture(client, setup, points.sid, place["picture_id"])
    assert got.json() == {"media_type": "image/png", "base64": EXAMPLE["picture"]["base64"]}
    session, _, _ = await points.decide(question)
    assert session["status"] == "idle" and points.clicks()[0]["cut"] == SHA


async def test_a_yes_never_becomes_a_rule_there(points):
    points.seen = PLACE
    _, _, asked = await points.run(look(), point(), point(2), reply("done"))
    session, _, asked = await points.decide(asked[0], remember=True)
    assert session["status"] == "awaiting_approval" and len(asked) == 2


async def test_no_yes_to_a_picture_that_is_gone(points, client, setup):  # noqa: F811
    points.seen = PLACE
    _, _, asked = await points.run(look(), point(), reply("done"))
    gallery.forget(uuid.UUID(points.sid))  # as after a restart
    path = f"/api/v1/agent/sessions/{points.sid}/approvals/{asked[0]['approval_id']}"
    no = await client.post(path, headers=setup.headers, json={"decision": "approve"})
    assert no.status_code == 409 and "is gone" in no.text
    session, _, _ = await points.decide(asked[0], "reject")
    assert session["status"] == "idle" and not points.clicks()


@pytest.mark.parametrize(
    "broken", [{"sha256": "0" * 64}, {"x": 1280}, {"y": -1}, {"x": "1"}, {"base64": "AAAA"}]
)
async def test_a_place_whose_picture_broke_is_not_asked_about(points, broken):
    points.seen = {**PLACE, "cut": {**CUT, **broken}}
    session, _, asked = await points.run(look(), point(), reply("done"))
    assert session["status"] == "idle" and not asked and not points.clicks()
    assert "didn't arrive whole" in points.told()


# --- the pictures in the chat (ADR-084) -----------------------------------------------------


async def test_the_user_gets_the_pictures_that_the_model_saw(points, client, setup):  # noqa: F811
    points.seen = {**SEEN, "ask": False}
    _, events, _ = await points.run(look(), point(), reply("done"))
    ids = [e["payload"]["picture_id"] for e in events if e["kind"] == "tool_result"]
    assert len(set(ids)) == 2 and EXAMPLE["picture"]["base64"] not in json.dumps(events)
    listed = await client.get(
        f"/api/v1/agent/sessions/{points.sid}/pictures", headers=setup.headers
    )
    assert listed.json() == {"pictures": ids}  # also after the turn, when the model has none
    got = await picture(client, setup, points.sid, ids[0])
    assert got.json()["base64"] == EXAMPLE["picture"]["base64"]
    assert got.headers["cache-control"] == "no-store"
    assert (await picture(client, setup, points.sid, "../x")).status_code == 404


async def test_nobody_else_gets_them_not_even_an_administrator(points, client, setup):  # noqa: F811
    _, events, _ = await points.run(look(), reply("done"))
    name = next(e["payload"]["picture_id"] for e in events if e["kind"] == "tool_result")
    other = bearer(await login(client, ADMIN_EMAIL))
    assert (await picture(client, setup, points.sid, name, other)).status_code == 404
    listed = await client.get(f"/api/v1/agent/sessions/{points.sid}/pictures", headers=other)
    assert listed.status_code == 404
    assert (await picture(client, setup, uuid.uuid4(), name)).status_code == 404


def test_only_the_newest_pictures_are_kept(monkeypatch):
    one, two = uuid.uuid4(), uuid.uuid4()
    names = [gallery.keep(one, f"p{n}") for n in range(gallery.PER_SESSION + 5)]
    assert gallery.names(one) == names[5:] and gallery.get(one, names[0]) is None
    monkeypatch.setattr(gallery, "MAX_CHARS", 100)
    big = gallery.keep(two, "x" * 99)  # all sessions together have a limit too
    assert gallery.get(two, big) and len(gallery.names(one)) == 0
    gallery.forget(two)
    assert gallery.names(two) == []


# --- to read is not to look -----------------------------------------------------------------


async def test_a_model_that_can_see_is_told_that_a_description_is_no_look(points):
    from app.llm.errors import InvalidRequestError

    def told_so():
        return ["unless you looked at it" in r.system for r in points.model.requests]

    await points.run(reply("done"))
    assert told_so() == [True]
    points.seen = {**SEEN, "ask": False}
    await points.run(look(), click(), reply("done"), refuses=InvalidRequestError(status=400))
    assert told_so()[0] and not told_so()[-1]  # its provider refused the picture: it can't
