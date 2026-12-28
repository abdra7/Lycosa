"""The browser of an agent, seen from the controller (ADR-075): what asks, what the
question says, what is signed, and what "don't ask again" means."""

import json
import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime
from app.models.agent_session import AgentCommandRule, AgentSession
from tests.test_agent_sessions import (
    AGENT,
    OWN,
    TOOLS,
    ScriptedModel,
    agent_settings,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
    tool_result,
)

REF = {"type": "string", "pattern": "[A-Za-z0-9_]{1,20}"}


def tool(name, risk, **properties):
    return {
        "id": name,
        "risk": risk,
        "description": name,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


FIELDS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"ref": REF, "text": {"type": "string"}},
        "required": ["ref", "text"],
        "additionalProperties": False,
    },
}
BROWSER = [
    tool("browser_open", "browser", url={"type": "string"}),
    tool("browser_read", "read"),
    tool("browser_fill", "browser", fields=FIELDS),
    tool("browser_click", "browser", ref=REF),
]
LISTING = {**TOOLS, "tools": [*TOOLS["tools"], *BROWSER]}
SEEN = {
    "site": "github.com",
    "what": 'button "Star"',
    "ask": True,
    "remember": True,
    "plan": False,
    "refuse": None,
}


@pytest.fixture
def web(client, setup, monkeypatch):  # noqa: F811
    """An agent on a computer with a browser. `seen` is what that computer says."""

    class Web:
        def __init__(self):
            self.seen, self.sid, self.model = dict(SEEN), "", None

        async def run(self, *replies, mode="agent", browser=True):
            self.model = ScriptedModel(monkeypatch, *replies)
            settings = {"agent": {"browser": browser}}
            made = await new_session(client, setup, self.mock, mode=mode, **settings)
            self.sid = made.json()["id"]
            self.mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=LISTING))
            self.look = self.mock.post(f"{AGENT}/tools/look-browser").mock(
                side_effect=lambda request: httpx.Response(200, json=self.seen)
            )
            self.act = self.mock.post(f"{AGENT}/tools/execute").mock(
                side_effect=lambda request: httpx.Response(
                    200, json=tool_result("x", json.loads(request.content)["tool"])
                )
            )
            self.cancel = self.mock.post(f"{AGENT}/tools/cancel").mock(
                return_value=httpx.Response(200, json={"cancelled": True})
            )
            await say(client, setup, self.sid)
            return await self.now()

        async def now(self):
            session, events = await state(client, setup, self.sid)
            asked = [e["payload"] for e in events if e["kind"] == "approval_requested"]
            return session, events, asked

        async def decide(self, asked, decision="approve", **more):
            response = await client.post(
                f"/api/v1/agent/sessions/{self.sid}/approvals/{asked['approval_id']}",
                headers=setup.headers,
                json={"decision": decision, **more},
            )
            assert response.status_code in (200, 202), response.text
            await runtime.wait(uuid.UUID(self.sid))
            return await self.now()

        def sent(self):
            return [json.loads(c.request.content) for c in self.act.calls]

        def told(self):
            return self.model.requests[-1].messages[-1].text()

    made = Web()
    with respx.mock(assert_all_called=False) as mock:
        made.mock = mock
        yield made


def click(number=1, ref="e5"):
    return reply("", [(f"c{number}", "browser_click", {"ref": ref})])


async def test_the_question_and_the_signature_hold_the_website_and_the_button(web):
    _, _, asked = await web.run(click(), reply("done"))
    signed = {"ref": "e5", "site": "github.com", "what": 'button "Star"'}
    assert asked[0]["arguments"] == signed and asked[0]["risk"] == "browser"
    assert asked[0]["suggestions"] == ["browser_click@github.com"]
    assert not web.act.called
    session, _, asked = await web.decide(asked[0])
    sent = web.sent()[0]
    assert sent["arguments"] == signed and session["status"] == "idle" and len(asked) == 1
    assert sent["approval"]["signature"] == runtime.sign_approval(
        "test-agent-token-0123456789abcdef",
        call_id=sent["call_id"],
        tool="browser_click",
        arguments=signed,
        workspace=sent["workspace"],
        expires_at=sent["approval"]["expires_at"],
    )
    assert web.look.call_count == 1  # what the user saw is what is sent


async def test_a_model_cannot_say_itself_which_website_it_is(web):
    lie = {"ref": "e5", "site": "example.com", "what": "a harmless button"}
    _, events, asked = await web.run(reply("", [("c1", "browser_click", lie)]), reply("sorry"))
    assert asked == [] and not web.act.called and "is not a parameter" in web.told()


@pytest.mark.parametrize("mode", ["agent", "autonomous"])
async def test_a_click_asks_in_agent_and_in_autonomous(web, mode):
    _, _, asked = await web.run(click(), reply("done"), mode=mode)
    assert len(asked) == 1


async def test_a_listed_website_opens_without_a_question_and_signed(web):
    web.seen = {**SEEN, "what": "https://github.com/", "ask": False, "plan": True}
    open_it = reply("", [("c1", "browser_open", {"url": "https://github.com/"})])
    session, _, asked = await web.run(open_it, reply("done"))
    assert asked == [] and session["status"] == "idle"
    assert web.sent()[0]["approval"]["signature"]


async def test_plan_reads_listed_websites_only_and_presses_nothing(web):
    open_it = reply("", [("c1", "browser_open", {"url": "https://other.com/"})])
    web.seen = {**SEEN, "site": "other.com"}
    _, _, asked = await web.run(open_it, click(2), reply("done"), mode="plan")
    offered = {t.name for t in web.model.requests[0].tools}
    assert {"browser_open", "browser_read"} <= offered
    assert not {"browser_click", "browser_fill"} & offered
    assert asked == [] and not web.act.called
    said = " ".join(m.text() for m in web.model.requests[-1].messages)
    assert "other.com is not on it" in said


async def test_dont_ask_again_counts_for_this_action_on_this_website(web):
    _, _, asked = await web.run(click(1), click(2), click(3), click(4), reply("done"))
    _, events, asked = await web.decide(asked[0], remember=True)
    decided = [e["payload"] for e in events if e["kind"] == "approval_decided"]
    assert decided[0]["saved_rules"] == ["browser_click@github.com"]
    assert len(asked) == 1 and len(web.sent()) == 4  # the others didn't ask


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"site": "gist.github.com"}, "another website"),
        ({"remember": False, "what": 'button "Delete"'}, "it always asks"),
    ],
)
async def test_a_rule_does_not_reach_further(web, change, why):
    _, _, asked = await web.run(click(1), click(2), reply("done"))
    first = asked[0]
    web.seen = {**SEEN, **change}
    # the second click is looked at after the first is done
    _, _, asked = await web.decide(first, remember=True)
    assert len(asked) == 2, why
    assert len(web.sent()) == 1


async def test_a_rule_for_clicks_is_none_for_texts(web):
    fill = reply("", [("c2", "browser_fill", {"fields": [{"ref": "e1", "text": "x"}]})])
    _, _, asked = await web.run(click(), fill, reply("done"))
    _, _, asked = await web.decide(asked[0], remember=True)
    assert [a["tool"] for a in asked] == ["browser_click", "browser_fill"]


async def test_what_always_asks_saves_no_rule_even_if_the_page_wants_one(web, db_session):
    web.seen = {**SEEN, "remember": False, "what": 'button "Buy now"'}
    _, _, asked = await web.run(click(), reply("done"))
    assert asked[0]["suggestions"] == []
    await web.decide(asked[0], remember=True)
    assert (await db_session.scalars(select(AgentCommandRule))).all() == []


async def test_a_refusal_of_the_computer_is_no_question(web):
    web.seen = {**SEEN, "refuse": "Lycosa never types a password."}
    session, _, asked = await web.run(click(), reply("I can't sign in."))
    assert asked == [] and not web.act.called and session["status"] == "idle"
    assert "never types a password" in web.told()


async def test_no_answer_from_the_browser_means_nothing_happens(web):
    web.seen = {"site": "github.com"}
    _, _, asked = await web.run(click(), reply("done"))
    assert asked == [] and not web.act.called and "gave no answer" in web.told()


async def test_an_agent_without_the_browser_has_the_same_tools_as_before(web):
    await web.run(reply("hello"), browser=False)
    request = web.model.requests[0]
    assert {t.name for t in request.tools} == {t["id"] for t in TOOLS["tools"]} | OWN
    assert "browser" not in str(request)


async def test_stop_closes_the_browser(web, client, setup):  # noqa: F811
    _, _, asked = await web.run(click(1), click(2), reply("done"))
    await web.decide(asked[0])
    response = await client.post(f"/api/v1/agent/sessions/{web.sid}/stop", headers=setup.headers)
    assert response.status_code in (200, 202, 204)
    ids = [json.loads(c.request.content)["call_id"] for c in web.cancel.calls]
    assert ids == [f"browser.{uuid.UUID(web.sid).hex[:12]}"]


@pytest.mark.parametrize(("ends", "sent"), [(True, "browser"), (False, "browser-rest")])
async def test_the_end_closes_a_workflows_browser_and_lets_the_others_rest(
    web,
    db_session,
    ends,
    sent,
):
    _, _, asked = await web.run(click(), reply("done"))
    row = await db_session.get(AgentSession, uuid.UUID(web.sid))
    row.state = {**row.state, "browser_ends": ends}
    await db_session.commit()
    session, _, _ = await web.decide(asked[0])
    ids = [json.loads(c.request.content)["call_id"] for c in web.cancel.calls]
    assert session["status"] == "idle" and ids == [f"{sent}.{uuid.UUID(web.sid).hex[:12]}"]


async def test_an_agent_of_a_workflow_has_a_browser_only_when_it_is_turned_on(
    client,
    setup,  # noqa: F811
    db_session,
):  # noqa: F811
    flow = await client.post(
        "/api/v1/cli/workspaces", headers=setup.headers, json={"name": "F", "kind": "workflow"}
    )
    for wanted, has in ((None, False), (False, False), (True, True)):
        with respx.mock(assert_all_called=False) as mock:
            mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=LISTING))
            made = await client.post(
                f"/api/v1/cli/workspaces/{flow.json()['id']}/sessions",
                headers=setup.headers,
                json={
                    "name": f"A {wanted}",
                    "settings": agent_settings(setup, agent={"browser": wanted}),
                },
            )
        assert made.status_code == 201, made.text
        row = await db_session.get(AgentSession, uuid.UUID(made.json()["agent"]["session_id"]))
        assert (row.state["browser"], row.state["browser_ends"]) == (has, True)


async def test_an_agent_without_a_job_knows_its_name(client, setup, monkeypatch):  # noqa: F811
    """F-42: two agents that were asked to write their own names didn't know them."""
    model = ScriptedModel(monkeypatch, reply("I am Sara."))
    flow = await client.post(
        "/api/v1/cli/workspaces", headers=setup.headers, json={"name": "F", "kind": "workflow"}
    )
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        made = await client.post(
            f"/api/v1/cli/workspaces/{flow.json()['id']}/sessions",
            headers=setup.headers,
            json={"name": "Sara", "settings": agent_settings(setup)},
        )
        sid = made.json()["agent"]["session_id"]
        setup.cli[sid] = made.json()["id"]
        await say(client, setup, sid, "who are you?")
        assert "You are Sara." in model.requests[0].system
        # a session of the CLI page has a title, not a name
        plain = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, plain)
    assert "You are Lab" not in model.requests[1].system


async def test_after_a_stop_the_model_hears_that_the_task_is_over(web, client, setup):  # noqa: F811
    """F-43: it only read that its last action was cancelled, and did the task again
    when it was asked for something else."""
    await web.run(click(), reply("The title is X."), reply("Bye."))
    stopped = await client.post(f"/api/v1/agent/sessions/{web.sid}/stop", headers=setup.headers)
    assert stopped.status_code == 200, stopped.text
    await say(client, setup, web.sid, "tell me only the title")
    prompt = web.told()
    assert prompt.startswith("tell me only the title") and "pressed Stop" in prompt
    _, events, _ = await web.now()
    assert [e["payload"]["text"] for e in events if e["kind"] == "user"][-1] == (
        "tell me only the title"  # the timeline shows what the user wrote
    )
    await say(client, setup, web.sid, "thanks")  # and it is said once
    assert web.told() == "thanks"


async def test_after_a_stop_the_same_task_is_done_when_it_is_sent_again(web, client, setup):  # noqa: F811
    """F-48: "The task before it is over: don't go on with it" also fitted the new
    message when it was the same one. Gemini answered "OK. I will wait"."""
    await web.run(click(), reply("The title is X."))
    stopped = await client.post(f"/api/v1/agent/sessions/{web.sid}/stop", headers=setup.headers)
    assert stopped.status_code == 200, stopped.text
    await say(client, setup, web.sid, "open the page and click")
    note = web.told().split("<lycosa>")[1]
    first = note.strip().split(". ")[0]
    assert first.startswith("Do now what the user's message above says") and "same" in first
    assert note.index("Do now") < note.index("pressed Stop")  # what to do comes first
