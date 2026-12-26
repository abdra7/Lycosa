"""F-06: a chat that changes between Chat and a tool mode is one conversation. Each
side gets what was said on the other: messages and answers, not what the agent
read. What an agent said stays at home as its folder does."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from app.llm import catalog
from app.models import Task
from app.models.agent_session import AgentEvent, AgentSession
from app.services import chat_history
from tests.llm_helpers import make_account
from tests.test_agent_sessions import (
    AGENT,
    agent_settings,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
    tool_result,
)

READ = ("r1", "read_file", {"path": "plan.txt"})
SECRET = "RENT-IN-THE-FILE-900"


@pytest.fixture
def model(monkeypatch):
    """Every provider's model: it answers from the list, and keeps what it was sent."""

    class Model:
        replies, requests = [], []

    async def generate(self, conn, request):
        Model.requests.append(request)
        return Model.replies.pop(0) if Model.replies else reply("ok")

    for provider in ("ollama", "openai"):
        monkeypatch.setattr(type(catalog.get(provider)), "generate", generate)
    Model.replies, Model.requests = [], []
    return Model


@pytest.fixture
def computer():
    with respx.mock(assert_all_called=False) as mock:
        content = {"result": {"content": SECRET}}
        mock.post(f"{AGENT}/tools/execute").mock(
            side_effect=lambda r: httpx.Response(
                200, json=tool_result(json.loads(r.content)["call_id"], "read_file", **content)
            )
        )
        yield mock


@pytest.fixture
def mode(client, setup, sessionmaker_):  # noqa: F811
    """Change the chat's mode. SQLite's clock counts seconds, so what was said
    before moves a minute into the past; PostgreSQL's counts microseconds."""

    async def change(cli, name, **settings):
        minute = timedelta(minutes=1)
        async with sessionmaker_() as db:
            for task in await db.scalars(select(Task)):
                task.queued_at -= minute
            for said in await db.scalars(select(AgentEvent)):
                said.created_at -= minute
            for agent in await db.scalars(select(AgentSession)):
                if until := agent.state.get("heard_until"):
                    until = (datetime.fromisoformat(until) - minute).isoformat()
                    agent.state = {**agent.state, "heard_until": until}
            await db.commit()
        await _set_mode(client, setup, cli, name, **settings)

    return change


async def _set_mode(client, s, cli, name, **settings):
    body = agent_settings(s, name, **settings)
    done = await client.patch(
        f"/api/v1/cli/sessions/{cli}", headers=s.headers, json={"settings": body}
    )
    assert done.status_code == 200, done.text


async def chat(client, s, cli, text):
    done = await client.post(
        f"/api/v1/cli/sessions/{cli}/tasks", headers=s.headers, json={"prompt": text}
    )
    assert done.status_code == 201 and done.json()["status"] == "succeeded", done.text


def heard(request):
    return [(m.role, m.text()) for m in request.messages]


async def test_an_agent_hears_the_chat_and_the_chat_hears_the_agent(
    client,
    setup,  # noqa: F811
    model,
    computer,
    mode,
):
    created = (await new_session(client, setup, computer, mode="plan")).json()
    sid, cli = created["id"], created["cli"]
    await mode(cli, "chat")
    model.replies = [reply("I keep 4711 in mind.")]
    await chat(client, setup, cli, "My lucky number is 4711.")

    await mode(cli, "plan")
    model.replies = [reply("I look.", [READ]), reply("The plan says bluebird.")]
    await say(client, setup, sid, "What does the plan say?")
    before = [
        ("user", "My lucky number is 4711."),
        ("assistant", "I keep 4711 in mind."),
        ("user", "What does the plan say?"),
    ]
    assert heard(model.requests[1]) == before

    await mode(cli, "chat")
    await chat(client, setup, cli, "Which word was it, and my number?")
    [(role, asked)] = heard(model.requests[3])
    assert role == "user"
    parts = [
        "User: My lucky number is 4711.\nAssistant: I keep 4711 in mind.",
        "User: What does the plan say?\nAssistant: The plan says bluebird.",
        "User: Which word was it, and my number?\nAssistant:",
    ]
    assert asked.endswith("\n\n".join(parts))
    assert SECRET not in asked and "I look." not in asked

    # back again: only the new part, once
    await mode(cli, "plan")
    await say(client, setup, sid, "Thank you")
    await say(client, setup, sid, "Bye")
    texts = [text for _, text in heard(model.requests[-1])]
    assert texts[:3] == [text for _, text in before]
    assert [t for t in texts[3:] if SECRET not in t] == [
        "I look.",
        "The plan says bluebird.",
        "Which word was it, and my number?",
        "ok",
        "Thank you",
        "ok",
        "Bye",
    ]


@pytest.mark.parametrize(
    ("home", "consent", "included"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
async def test_what_an_agent_said_reaches_a_cloud_model_only_with_consent(
    client,
    setup,  # noqa: F811
    users,
    db_session,
    model,
    computer,
    mode,
    home,
    consent,
    included,
):
    created = (await new_session(client, setup, computer, mode="plan")).json()
    model.replies = [reply("The rent is 900.")]
    await say(client, setup, created["id"], "What is the rent?")
    cloud = await make_account(db_session, "openai", owner=users["operator"].id)
    await mode(
        created["cli"],
        "chat",
        account_id=setup.account.id if home else cloud.id,
        cloud_consent=consent,
    )
    await chat(client, setup, created["cli"], "And in a year?")
    asked = heard(model.requests[-1])[0][1]
    assert ("The rent is 900." in asked) is included
    assert (chat_history.NOT_SENT in asked) is not included
    assert "And in a year?" in asked


async def test_a_chat_from_before_keeps_its_order(client, setup, model, computer, mode, db_session):  # noqa: F811
    created = (await new_session(client, setup, computer, mode="plan")).json()
    sid, cli = created["id"], created["cli"]
    await mode(cli, "chat")
    await chat(client, setup, cli, "first")
    await mode(cli, "plan")
    await say(client, setup, sid, "second")
    await mode(cli, "chat")
    await chat(client, setup, cli, "third")
    # as an older Lycosa left it: the agent never heard the first one
    agent = await db_session.scalar(select(AgentSession))
    old = {k: v for k, v in agent.state.items() if k != "heard_until"}
    agent.state = {**old, "messages": old["messages"][2:]}
    await db_session.commit()
    await mode(cli, "plan")
    await say(client, setup, sid, "fourth")
    asked = [text for role, text in heard(model.requests[-1]) if role == "user"]
    assert asked == ["first", "second", "third", "fourth"]


async def test_an_answer_that_never_came_is_left_out(client, setup, model, computer, mode):  # noqa: F811
    created = (await new_session(client, setup, computer, mode="plan")).json()
    sid, cli = created["id"], created["cli"]
    model.replies = [reply("")]  # nothing: a plain answer without text fails
    await mode(cli, "chat")
    failed = await client.post(
        f"/api/v1/cli/sessions/{cli}/tasks", headers=setup.headers, json={"prompt": "lost"}
    )
    assert failed.json()["status"] == "failed"
    await mode(cli, "plan")
    await say(client, setup, sid, "hello")
    assert heard(model.requests[-1]) == [("user", "hello")]
    current, _ = await state(client, setup, sid)
    assert current["status"] == "idle"


def test_the_newest_turns_are_kept():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    turns = [chat_history.Turn(start + timedelta(minutes=i), f"q{i}", "a") for i in range(30)]
    kept = chat_history.newest(turns[::-1])
    assert [t.question for t in kept] == [f"q{i}" for i in range(10, 30)]
    long = chat_history.Turn(start, "q", "a" * chat_history.MAX_CHARS)
    assert chat_history.newest([long, turns[5]]) == [turns[5]]
