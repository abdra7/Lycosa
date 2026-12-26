"""An agent that waits, for its model or for a tool, holds up nobody (Sprint 21,
F-02). Its open transaction kept its own row locked for as long as the model
thought. The lease of all sessions then stood still at that row, and with it the
approvals and turns of the other agents."""

import sqlite3
import uuid
from types import SimpleNamespace

import httpx
import respx
from sqlalchemy import event, func, select
from sqlalchemy.dialects import postgresql

from app.agent_runtime import runtime
from app.models.agent_session import AgentSession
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

WRITE = ("c1", "create_file", {"path": "a.txt", "content": "1"})


def ran(name="create_file", call="c1"):
    return httpx.Response(200, json=tool_result(call, name))


async def waiting(client, s, mock, monkeypatch, *more):
    """An agent that asks before it writes. Returns its id and the approval's."""
    model = ScriptedModel(monkeypatch, reply("", [WRITE]), *more)
    sid = (await new_session(client, s, mock, mode="agent")).json()["id"]
    await say(client, s, sid)
    session, events = await state(client, s, sid)
    assert session["status"] == "awaiting_approval"
    asked = next(e for e in events if e["kind"] == "approval_requested")
    return model, sid, asked["payload"]["approval_id"]


def write_from_outside(engine, sid):
    """Another connection writes to the agent's row, as the lease and another
    agent's approval do. It gives up at once when the row is locked."""
    path = engine.url.database
    with sqlite3.connect(path, timeout=0.1) as other:
        other.execute(
            "UPDATE agent_sessions SET heartbeat_at = CURRENT_TIMESTAMP WHERE id = ?",
            (uuid.UUID(sid).hex,),
        )
        return other.total_changes


async def test_no_lock_is_held_while_the_model_thinks(client, setup, monkeypatch, db_engine):  # noqa: F811
    written = []

    async def generate(db, ctx, request, targets):
        await db.scalar(select(func.count()).select_from(AgentSession))  # it reads the account
        written.append(write_from_outside(db_engine, sid))
        return SimpleNamespace(response=reply("done"))

    monkeypatch.setattr(runtime.gateway, "generate", generate)
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert written == [1], session["last_error"]
    assert session["status"] == "idle"


async def test_no_lock_is_held_while_a_tool_works(client, setup, monkeypatch, db_engine):  # noqa: F811
    written = []

    def execute(request):
        written.append(write_from_outside(db_engine, sid))
        return ran()

    reads = [("r1", "read_file", {"path": "a"}), ("r2", "read_file", {"path": "b"})]
    ScriptedModel(monkeypatch, reply("", [WRITE]), reply("", reads), reply("done"))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        mock.post(f"{AGENT}/tools/execute").mock(side_effect=execute)
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert written == [1, 1, 1], session["last_error"]
    assert session["status"] == "idle"


async def test_the_lease_never_waits_for_one_session_with_the_others_locked(
    db_engine, sessionmaker_, users, monkeypatch
):
    """One statement for all of them locks row after row. On PostgreSQL it then
    stood still at the first that was in use, and kept the ones before it."""
    sid = uuid.uuid4()
    monkeypatch.setattr(runtime, "live_sessions", lambda: [sid])
    seen = []

    def look(conn, statement, multiparams, params, options):
        seen.append(str(statement.compile(dialect=postgresql.dialect())))

    event.listen(db_engine.sync_engine, "before_execute", look)
    async with sessionmaker_() as db:
        db.add(
            AgentSession(
                id=sid, owner_user_id=users["operator"].id, title="x", mode="agent",
                model="m", workspace="w", status="running", state={},
            )
        )  # fmt: skip
        await db.commit()
        seen.clear()
        assert await runtime.heartbeat_live_sessions(db) == 1
    assert any("FOR UPDATE SKIP LOCKED" in s for s in seen), seen


async def test_after_a_stop_every_tool_call_has_a_result(client, setup, monkeypatch):  # noqa: F811
    """Providers refuse a conversation in which a tool call has no result."""
    with respx.mock(assert_all_called=False) as mock:
        execute = mock.post(f"{AGENT}/tools/execute").mock(return_value=ran())
        model, sid, _ = await waiting(client, setup, mock, monkeypatch, reply("All right."))
        await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        await say(client, setup, sid, "do something else")
    assert not execute.called
    sent = model.requests[-1].messages
    assert [m.role for m in sent] == ["user", "assistant", "tool", "user"]
    assert sent[2].tool_call_id == sent[1].tool_calls[0].id
    assert "not run" in sent[2].content
