"""An agent asks the user a question, and keeps a task list (Sprint 22, part D, ADR-078)."""

import asyncio
import json
import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import own_tools, runtime
from app.models import AgentApproval, AgentSession
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_agent_sessions import (
    AGENT,
    ScriptedModel,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
    tool_result,
)

QUESTION = {
    "question": "Which prices should go into the new list?",
    "options": [
        {"answer": "Only the drinks", "detail": "12 rows of the first sheet"},
        {"answer": "Drinks and cakes"},
    ],
}
STEPS = [
    {"text": "Read the price list", "status": "done"},
    {"text": "Write the new prices", "status": "working"},
    {"text": "Check them", "status": "open"},
]


def of_kind(events, kind):
    return [e["payload"] for e in events if e["kind"] == kind]


async def answer(client, s, sid, question_id, text):
    return await client.post(
        f"/api/v1/agent/sessions/{sid}/questions/{question_id}",
        headers=s.headers,
        json={"answer": text},
    )


@pytest.fixture
async def asked(client, setup, monkeypatch):  # noqa: F811
    """An agent that waits for the answer to its question."""

    async def go(*after, first=QUESTION, more=(), mode="agent"):
        model = ScriptedModel(monkeypatch, reply("", [("q1", "ask_user", first), *more]), *after)
        sid = (await new_session(client, setup, mock, mode=mode)).json()["id"]
        await say(client, setup, sid)
        session, events = await state(client, setup, sid)
        return model, sid, session, events

    with respx.mock(assert_all_called=False) as mock:
        go.mock = mock
        go.setup = setup
        yield go


# --- the question -------------------------------------------------------------------


async def test_the_agent_waits_and_the_answer_goes_to_the_model(client, asked):
    model, sid, session, events = await asked(reply("Drinks and cakes it is."))
    assert session["status"] == "awaiting_approval"
    [question] = of_kind(events, "question")
    assert question["question"] == QUESTION["question"]
    assert question["options"] == QUESTION["options"]
    assert of_kind(events, "approval_requested") == []

    response = await answer(client, asked.setup, sid, question["question_id"], "Drinks and cakes")
    assert response.status_code == 200, response.text
    await runtime.wait(uuid.UUID(sid))
    session, events = await state(client, asked.setup, sid)
    assert session["status"] == "idle"
    assert of_kind(events, "answer") == [
        {"question_id": question["question_id"], "call_id": "q1", "answer": "Drinks and cakes"}
    ]
    told = model.requests[1].messages[-1]
    assert told.role == "tool" and told.tool_call_id == "q1"
    assert json.loads(told.text())["result"]["answer"] == "Drinks and cakes"


async def test_the_page_knows_what_the_agent_waits_for(client, asked):
    async def asks():
        url = f"/api/v1/cli/workspaces/{asked.setup.workspace}/sessions"
        [session] = (await client.get(url, headers=asked.setup.headers)).json()
        return session["agent"]["asks"]

    _, sid, _, events = await asked(
        reply("", [("w1", "create_file", {"path": "x.txt", "content": "1"})])
    )
    assert await asks() == "question"
    question = of_kind(events, "question")[0]["question_id"]
    await answer(client, asked.setup, sid, question, "Only the drinks")
    await runtime.wait(uuid.UUID(sid))
    assert await asks() == "approval"
    await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=asked.setup.headers)
    assert await asks() is None


async def test_waiting_costs_no_tokens(client, asked, db_session):
    """However long it takes: no model is asked while the user has not answered."""
    model, sid, _, events = await asked(reply("done"))
    [question] = of_kind(events, "question")
    for _ in range(5):  # the page looks at it again and again, and the clock's work runs
        await state(client, asked.setup, sid)
        await runtime.heartbeat_live_sessions(db_session)
        await runtime.reap_stale_sessions(db_session)
        await asyncio.sleep(0.05)
    assert len(model.requests) == 1
    assert uuid.UUID(sid) not in runtime.live_sessions()  # nothing runs at all

    # a permission is over after ten minutes; a question isn't
    row = await db_session.scalar(select(AgentApproval))
    row.expires_at = row.expires_at.replace(year=2020)
    await db_session.commit()
    assert (
        await answer(client, asked.setup, sid, question["question_id"], "my own words")
    ).status_code == 200
    await runtime.wait(uuid.UUID(sid))
    assert "my own words" in model.requests[1].messages[-1].text()


async def test_an_answer_is_no_permission(client, asked):
    """The user says yes to the question; the change still asks."""
    may_i = {
        "question": "May I write the file?",
        "options": [{"answer": "Yes, do it without asking"}, {"answer": "No"}],
    }
    write = ("w1", "create_file", {"path": "x.txt", "content": "1"})
    model, sid, _, events = await asked(reply("", [write]), reply("done"), first=may_i)
    execute = asked.mock.post(f"{AGENT}/tools/execute")
    [question] = of_kind(events, "question")
    await answer(client, asked.setup, sid, question["question_id"], "Yes, do it without asking")
    await runtime.wait(uuid.UUID(sid))
    session, events = await state(client, asked.setup, sid)
    assert session["status"] == "awaiting_approval" and not execute.called
    assert of_kind(events, "approval_requested")[0]["tool"] == "create_file"
    assert "no permission" in model.requests[1].messages[-1].text()


async def test_a_question_cannot_be_approved_and_a_permission_cannot_be_answered(client, asked):
    _, sid, _, events = await asked(
        reply("", [("w1", "create_file", {"path": "x.txt", "content": "1"})])
    )
    [question] = of_kind(events, "question")
    url = f"/api/v1/agent/sessions/{sid}/approvals/{question['question_id']}"
    for decision in ("approve", "reject"):
        response = await client.post(url, headers=asked.setup.headers, json={"decision": decision})
        assert response.status_code == 409, response.text
    await answer(client, asked.setup, sid, question["question_id"], "Only the drinks")
    await runtime.wait(uuid.UUID(sid))
    _, events = await state(client, asked.setup, sid)
    approval = of_kind(events, "approval_requested")[0]["approval_id"]
    assert (await answer(client, asked.setup, sid, approval, "yes")).status_code == 409


async def test_two_answers_that_arrive_together_count_once(client, asked, users, sessionmaker_):
    model, sid, _, events = await asked(reply("done"))
    question = uuid.UUID(of_kind(events, "question")[0]["question_id"])
    actor = runtime.Actor(role="operator", user_id=users["operator"].id)
    async with sessionmaker_() as one, sessionmaker_() as two:
        first = await one.get(AgentSession, uuid.UUID(sid))
        second = await two.get(AgentSession, uuid.UUID(sid))
        assert first.status == second.status == "awaiting_approval"  # both read it
        await runtime.answer_question(one, first, actor, question, "one")
        with pytest.raises(runtime.RuntimeError_, match="already decided"):
            await runtime.answer_question(two, second, actor, question, "two")
    await runtime.wait(uuid.UUID(sid))
    _, events = await state(client, asked.setup, sid)
    assert [a["answer"] for a in of_kind(events, "answer")] == ["one"]
    assert len(model.requests) == 2


async def test_only_the_owner_answers(client, asked, users):
    _, sid, _, events = await asked()
    [question] = of_kind(events, "question")
    other = bearer(await login(client, ADMIN_EMAIL))
    response = await client.post(
        f"/api/v1/agent/sessions/{sid}/questions/{question['question_id']}",
        headers=other,
        json={"answer": "x"},
    )
    assert response.status_code == 404


@pytest.mark.parametrize("text", ["", "   ", "x" * 2001])
async def test_an_empty_or_endless_answer_is_refused(client, asked, text):
    _, sid, _, events = await asked()
    [question] = of_kind(events, "question")
    response = await answer(client, asked.setup, sid, question["question_id"], text)
    assert response.status_code == 422
    assert (await state(client, asked.setup, sid))[0]["status"] == "awaiting_approval"


async def test_stop_ends_the_question(client, asked):
    model, sid, _, events = await asked(reply("never"))
    [question] = of_kind(events, "question")
    stopped = await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=asked.setup.headers)
    assert stopped.json()["status"] == "stopped"
    late = await answer(client, asked.setup, sid, question["question_id"], "too late")
    assert late.status_code == 409 and len(model.requests) == 1


async def test_what_came_with_the_question_runs_after_the_answer(client, asked):
    read = ("r1", "read_file", {"path": "a.txt"})
    execute = asked.mock.post(f"{AGENT}/tools/execute").mock(
        return_value=httpx.Response(200, json=tool_result("r1", "read_file"))
    )
    model, sid, _, events = await asked(reply("done"), more=[read])
    assert not execute.called
    [question] = of_kind(events, "question")
    await answer(client, asked.setup, sid, question["question_id"], "Only the drinks")
    await runtime.wait(uuid.UUID(sid))
    assert execute.call_count == 1
    assert [m.tool_call_id for m in model.requests[1].messages if m.role == "tool"] == ["q1", "r1"]


async def test_the_fourth_question_of_a_task_is_not_asked(client, asked):
    more = [reply("", [(f"q{n}", "ask_user", QUESTION)]) for n in (2, 3, 4)]
    model, sid, _, _ = await asked(*more, reply("I assumed the drinks."))
    for _ in range(3):
        _, events = await state(client, asked.setup, sid)
        await answer(
            client, asked.setup, sid, of_kind(events, "question")[-1]["question_id"], "drinks"
        )
        await runtime.wait(uuid.UUID(sid))
    session, events = await state(client, asked.setup, sid)
    assert session["status"] == "idle" and len(of_kind(events, "question")) == 3
    assert "assumed" in model.requests[-1].messages[-1].text()
    # the next task may ask again
    model.replies = [reply("", [("q5", "ask_user", QUESTION)])]
    await say(client, asked.setup, sid, "the next one")
    assert (await state(client, asked.setup, sid))[0]["status"] == "awaiting_approval"


@pytest.mark.parametrize(
    "wrong",
    [
        {"question": "One answer?", "options": [{"answer": "a"}]},
        {"question": "Five?", "options": [{"answer": c} for c in "abcde"]},
        {"question": "Empty?", "options": [{"answer": " "}, {"answer": "b"}]},
        {"question": "", "options": [{"answer": "a"}, {"answer": "b"}]},
        {"options": [{"answer": "a"}, {"answer": "b"}]},
    ],
)
async def test_a_question_that_makes_no_sense_goes_back_to_the_model(client, asked, wrong):
    model, sid, session, events = await asked(reply("sorry"), first=wrong)
    assert session["status"] == "idle" and of_kind(events, "question") == []
    assert json.loads(model.requests[1].messages[-1].text())["status"] == "failed"


async def test_answers_written_as_plain_words_are_understood(client, asked):
    """What a small model sends."""
    _, _, session, events = await asked(first={"question": "Tea?", "options": ["Yes", "No"]})
    assert session["status"] == "awaiting_approval"
    assert of_kind(events, "question")[0]["options"] == [{"answer": "Yes"}, {"answer": "No"}]


async def test_plan_mode_may_ask_and_chat_has_no_tools(client, asked):
    _, _, session, _ = await asked(mode="plan")
    assert session["status"] == "awaiting_approval"


# --- a run that nobody watches --------------------------------------------------------


async def test_a_run_that_a_schedule_started_never_asks(client, setup, monkeypatch, db_session):  # noqa: F811
    model = ScriptedModel(
        monkeypatch, reply("", [("q1", "ask_user", QUESTION)]), reply("I assumed the drinks.")
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        session = await db_session.get(AgentSession, uuid.UUID(sid))
        actor = runtime.Actor(role="operator", user_id=session.owner_user_id)
        await runtime.start_turn(db_session, session, actor, "every morning", alone=True)
        await runtime.wait(session.id)
        shown, events = await state(client, setup, sid)
        assert shown["status"] == "idle" and of_kind(events, "question") == []
        first = model.requests[0]
        assert "ask_user" not in {t.name for t in first.tools} and "assumed" in first.system
        assert "update_plan" in {t.name for t in first.tools}
        # the user's own next message is one again that somebody waits for
        await say(client, setup, sid)
    assert "ask_user" in {t.name for t in model.requests[-1].tools}
    assert "assumed" not in model.requests[-1].system


# --- the task list ----------------------------------------------------------------------


async def test_the_newest_task_list_is_kept_and_shown(client, setup, monkeypatch, db_session):  # noqa: F811
    model = ScriptedModel(
        monkeypatch,
        reply("", [("p1", "update_plan", {"steps": STEPS})]),
        reply("", [("p2", "update_plan", {"steps": STEPS[:1]})]),
        reply("done"),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute")
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and not execute.called
    assert [p["steps"] for p in of_kind(events, "plan")] == [STEPS, STEPS[:1]]
    assert of_kind(events, "tool_call") == []  # the list itself is what the user sees
    row = await db_session.get(AgentSession, uuid.UUID(sid))
    assert row.state["plan"] == STEPS[:1]
    assert json.loads(model.requests[1].messages[-1].text())["status"] == "succeeded"


@pytest.mark.parametrize(
    "steps",
    [
        [],
        [{"text": "x", "status": "finished"}],
        [{"text": " ", "status": "open"}],
        [{"text": "x", "status": "open"}] * 21,
    ],
)
async def test_a_wrong_task_list_changes_nothing(client, setup, monkeypatch, steps):  # noqa: F811
    model = ScriptedModel(monkeypatch, reply("", [("p1", "update_plan", {"steps": steps})]))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, sid)
    _, events = await state(client, setup, sid)
    assert of_kind(events, "plan") == []
    assert json.loads(model.requests[1].messages[-1].text())["status"] == "failed"


def test_a_long_task_keeps_its_list_when_old_messages_are_gone():
    session = AgentSession(state={"plan": STEPS, "messages": []}, mode="agent")
    runtime._append(session, runtime.Message(role="user", content="a long task"))
    for n in range(runtime.MAX_MESSAGES):
        call = runtime.ToolCall(id=f"c{n}", name="read_file", arguments={"path": "a"})
        runtime._append(session, runtime.Message(role="assistant", tool_calls=[call]))
        runtime._append(
            session,
            runtime.Message(role="tool", tool_call_id=call.id, name="read_file", content="x"),
        )
    sent, _ = runtime._shortened(session, [])
    assert "a long task" in sent[0].text() and "[working] Write the new prices" in sent[0].text()
    assert runtime._shortened(session, [])[0][0].text() == sent[0].text()  # the same at every step
    # as long as the model's own call is there, nothing is said twice
    plan = runtime.ToolCall(id="p", name="update_plan", arguments={"steps": STEPS})
    runtime._append(session, runtime.Message(role="assistant", tool_calls=[plan]))
    runtime._append(
        session, runtime.Message(role="tool", tool_call_id="p", name="update_plan", content="ok")
    )
    assert "[working]" not in runtime._shortened(session, [])[0][0].text()


@pytest.mark.parametrize(("steps", "stays"), [(STEPS, True), (STEPS[:1], False)])
async def test_a_finished_list_goes_with_the_next_task(client, setup, monkeypatch, steps, stays):  # noqa: F811
    ScriptedModel(
        monkeypatch, reply("", [("p1", "update_plan", {"steps": steps})]), reply("a"), reply("b")
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, sid)
        await say(client, setup, sid, "next")
    _, events = await state(client, setup, sid)
    assert (of_kind(events, "plan")[-1]["steps"] == steps) is stays
    if not stays:
        assert of_kind(events, "plan")[-1]["steps"] == []


async def test_a_stopped_task_takes_its_list_along(client, setup, monkeypatch):  # noqa: F811
    ScriptedModel(
        monkeypatch,
        reply("", [("p1", "update_plan", {"steps": STEPS}), ("q1", "ask_user", QUESTION)]),
        reply("hello"),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, sid)
        await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        await say(client, setup, sid, "something else")
    _, events = await state(client, setup, sid)
    assert of_kind(events, "plan")[-1]["steps"] == []


# --- what it costs ------------------------------------------------------------------------


def test_the_two_descriptions_stay_short():
    size = len(json.dumps([s.model_dump() for s in own_tools.specs(alone=False)]))
    assert size < 1900
