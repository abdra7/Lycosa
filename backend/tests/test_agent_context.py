"""F-40: an agent sends its whole conversation again at every step. Long results from
before go short; the model can ask for one of them again, and nothing is lost."""

import uuid

import httpx
import respx

from app.agent_runtime import context
from app.llm.types import Message, ToolCall
from app.models.agent_session import AgentSession
from tests.test_agent_long_chat import fault
from tests.test_agent_sessions import (
    AGENT,
    OWN,
    TOOLS,
    ScriptedModel,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
)


def page(name, size=12_000):
    return f"START-{name} " + "word " * (size // 5) + f" END-{name}"


def step(name, size=12_000):
    call = ToolCall(id=f"call_{name}", name="read_file", arguments={"path": name})
    return [
        Message(role="assistant", tool_calls=[call]),
        Message(role="tool", tool_call_id=call.id, name="read_file", content=page(name, size)),
    ]


def chars(messages):
    return sum(len(m.text()) for m in messages)


def test_what_a_turn_works_with_stays_whole():
    """Three pages that go into one table: the model needs all of them."""
    talk = [Message(role="user", content="compare"), *step("a"), *step("b"), *step("c")]
    assert context.shorten(talk, []) == (talk, [])


def test_long_results_of_earlier_turns_go_short_and_the_newest_stays():
    talk = [Message(role="user", content="read"), *step("a"), *step("b"), *step("c")]
    talk += [Message(role="assistant", content="done"), Message(role="user", content="hello")]
    sent, short = context.shorten(talk, [])
    assert short == ["call_a", "call_b"]
    assert sent[6].text() == page("c")
    assert sent[2].text().startswith("[Lycosa sends only the beginning and the end")
    assert (
        "START-a" in sent[2].text() and "END-a" in sent[2].text() and "number 1" in sent[2].text()
    )
    assert chars(sent) < chars(talk) / 2.5 and fault(sent) is None
    assert talk[2].text() == page("a")  # what is kept doesn't change


def test_a_very_long_turn_is_shortened_in_batches():
    """Each change costs the cache of what comes after it, so there are few."""
    talk, short, changes, most = [Message(role="user", content="read all")], [], 0, 0
    for n in range(20):
        talk += step(str(n))
        sent, now = context.shorten(talk, short)
        assert now[: len(short)] == short  # what is short stays short
        changes += now != short
        short, most = now, max(most, chars(sent))
        assert sent[-1].text() == page(str(n))
    assert changes <= 8 and most < 70_000 < chars(talk) / 3


def test_short_results_are_left_alone():
    talk = [Message(role="user", content="go")]
    for n in range(50):
        talk += step(str(n), size=1_000)
    talk.append(Message(role="user", content="next"))
    assert context.shorten(talk, []) == (talk, [])


async def test_the_model_can_have_a_shortened_result_again(client, setup, monkeypatch, db_session):  # noqa: F811
    model = ScriptedModel(
        monkeypatch,
        reply("", [("a", "earlier_result", {"number": 1})]),
        reply("", [("b", "earlier_result", {"number": 9})]),
        reply("Done."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        ran = mock.post(f"{AGENT}/tools/execute").mock(return_value=httpx.Response(500))
        session = await db_session.get(AgentSession, uuid.UUID(sid))
        old = [Message(role="user", content="read"), *step("a"), *step("b"), *step("c")]
        old.append(Message(role="assistant", content="done"))
        kept = [m.model_dump(mode="json", exclude_none=True) for m in old]
        session.state = {**session.state, "messages": kept}
        await db_session.commit()
        await say(client, setup, sid, "what was in a?")
    first, second, third = model.requests
    assert "earlier_result" in {t.name for t in first.tools}
    assert "END-a" in first.messages[2].text() and len(first.messages[2].text()) < 1_500
    assert second.messages[-1].text() == page("a")
    assert "no earlier result" in third.messages[-1].text()
    assert not ran.called  # the computer isn't asked, and neither is the user
    done, events = await state(client, setup, sid)
    assert done["status"] == "idle"
    assert [e["payload"]["tool"] for e in events if e["kind"] == "tool_result"] == [
        "earlier_result"
    ] * 2
    await db_session.refresh(session)
    assert session.state["messages"][2]["content"] == page("a")


async def test_an_agent_without_long_results_gets_no_other_tool(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(monkeypatch, reply("Hello."))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, sid)
    assert {t.name for t in model.requests[0].tools} == {t["id"] for t in TOOLS["tools"]} | OWN
