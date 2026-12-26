"""F-25: a Word, Excel or UTF-16 file, a picture and some commands hold zero
characters. PostgreSQL keeps none in JSON (SQLite, which the tests use, does), so an
agent that printed such a file "stopped unexpectedly"."""

import json

import respx
from sqlalchemy import select, text

from app.db.base import storable
from app.models import AuditLog
from app.models.agent_session import AgentEvent
from tests.test_agent_sessions import (
    ScriptedModel,
    decide,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
)
from tests.test_agent_terminal import Node, ran, session

UTF16 = "p\x00r\x00i\x00c\x00e\x00 \x003\x00"


async def test_what_a_command_prints_is_kept_without_them(client, setup, monkeypatch, db_session):  # noqa: F811
    model = ScriptedModel(monkeypatch, ran("cat utf16.txt"), reply("It says price\x00 3 \ud83d."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        Node(mock, output=UTF16)
        await say(client, setup, sid, "what does it\x00 say?")
    current, events = await state(client, setup, sid)
    assert current["status"] == "idle", current
    result = next(e for e in events if e["kind"] == "tool_result")["payload"]
    assert result["command"]["output"] == "price 3"
    assert "price 3" in model.requests[1].messages[-1].text()
    assert events[-2]["payload"]["text"] == "It says price 3 \ufffd."
    kept = [
        *await db_session.scalars(select(AgentEvent.payload)),
        *await db_session.scalars(select(AuditLog.detail)),
        *(
            json.loads(s)
            for s in await db_session.scalars(text("select state from agent_sessions"))
        ),
    ]
    assert kept and all(k == storable(k) for k in kept)


async def test_an_approval_still_fits_its_action(client, setup, monkeypatch):  # noqa: F811
    ScriptedModel(monkeypatch, ran("printf 'a\x00b' | tool"), reply("Done."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        node = Node(mock)
        await say(client, setup, sid)
        await decide(client, setup, sid, decision="approve")
    assert [c["arguments"]["command"] for c in node.calls] == ["printf 'ab' | tool"]


def test_only_what_cant_be_kept_is_taken_out():
    whole = {"a": ["☕", "قهوة", "\ud83d\ude00".encode("utf-16", "surrogatepass").decode("utf-16")]}
    assert storable(whole) == whole and storable(whole["a"][0]) is whole["a"][0]
    assert storable({"k\x00": ("\ud83d\ude00", 1, None, True)}) == {"k": ["😀", 1, None, True]}
