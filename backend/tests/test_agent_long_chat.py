"""F-23: a chat keeps its newest 200 messages. What is kept has to be a
conversation that a provider takes: from a prompt on, each result with its call."""

import json
import uuid

import httpx
import pytest
import respx

from app.agent_runtime import runtime
from app.models.agent_session import AgentSession
from tests.test_agent_sessions import (
    AGENT,
    TOOLS,
    ScriptedModel,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
)


def fault(messages):
    """What OpenAI, Anthropic or Gemini would say about these messages."""
    if messages[0].role != "user":
        return f"begins with a message of the {messages[0].role}"
    waiting = set()
    for message in messages:
        if message.role == "tool":
            if message.tool_call_id not in waiting:
                return "a result without its call"
            waiting.discard(message.tool_call_id)
            continue
        if waiting:
            return "a call without its result"
        waiting = {c.id for c in message.tool_calls}
    return None


def turn(n, calls):
    """A prompt, one step with so many calls side by side, and the answer."""
    ids = [f"t{n}c{i}" for i in range(calls)]
    step = {"role": "assistant", "content": "", "tool_calls": []}
    step["tool_calls"] = [{"id": i, "name": "list_directory", "arguments": {}} for i in ids]
    results = [
        {"role": "tool", "tool_call_id": i, "name": "list_directory", "content": "{}"} for i in ids
    ]
    return [
        {"role": "user", "content": f"prompt {n}"},
        *([step, *results] if calls else []),
        {"role": "assistant", "content": "done"},
    ]


@pytest.mark.parametrize("extra", range(7))
async def test_a_long_chat_goes_on(client, setup, monkeypatch, db_session, extra):  # noqa: F811
    model = ScriptedModel(
        monkeypatch,
        reply("", [("a", "list_directory", {}), ("b", "list_directory", {})]),
        reply("Done."),
    )
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(client, setup, mock)
        sid = created.json()["id"]
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        mock.post(f"{AGENT}/tools/execute").mock(
            side_effect=lambda request: httpx.Response(
                200,
                json={
                    "call_id": json.loads(request.content)["call_id"],
                    "status": "succeeded",
                    "result": {},
                },
            )
        )
        session = await db_session.get(AgentSession, uuid.UUID(sid))
        old = [m for n in range(80) for m in turn(n, (n + extra) % 4)]
        session.state = {**session.state, "messages": old[-(200 - extra) :]}
        await db_session.commit()
        await say(client, setup, sid, "and now?")
    current, _ = await state(client, setup, sid)
    assert current["status"] == "idle", current
    for request in model.requests:
        assert fault(request.messages) is None
        assert 150 < len(request.messages) <= runtime.MAX_MESSAGES
        assert any(m.text() == "and now?" for m in request.messages)


def test_one_very_long_turn_keeps_what_it_was_asked():
    step = turn(0, 9)[1:-1]
    messages = [{"role": "user", "content": "old"}, {"role": "user", "content": "the task"}]
    for _ in range(40):
        messages = runtime._newest([*messages, *step])
    assert messages[0]["content"] == "the task" and messages[1]["role"] == "assistant"
    assert 180 < len(messages) <= runtime.MAX_MESSAGES
