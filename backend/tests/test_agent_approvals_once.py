"""One approval is one action, and Stop is final (Sprint 21, F-01). Seen on
2026-12-25: approvals that the app had given up on ran later, one of them after
a Stop."""

import asyncio
import uuid

import respx
from sqlalchemy import update

from app.agent_runtime import runtime
from app.llm.accounts import Actor
from app.models.agent_session import AgentApproval, AgentSession
from app.models.user import ROLE_OPERATOR
from tests.test_agent_locks import ran, waiting
from tests.test_agent_sessions import (
    AGENT,
    setup,  # noqa: F401 — pytest fixture
    state,
)


async def rows(db, sid, approval):
    return await db.get(AgentSession, uuid.UUID(sid)), await db.get(
        AgentApproval, uuid.UUID(approval)
    )


# --- one approval, one action ---------------------------------------------------------


async def test_two_approvals_that_arrive_together_run_the_action_once(
    client,
    setup,  # noqa: F811
    monkeypatch,
    users,
    sessionmaker_,
):
    actor = Actor(user_id=users["operator"].id, api_key_id=None, role=ROLE_OPERATOR)
    with respx.mock(assert_all_called=False) as mock:
        execute = mock.post(f"{AGENT}/tools/execute").mock(return_value=ran())
        _, sid, approval = await waiting(client, setup, mock, monkeypatch)
        async with sessionmaker_() as one, sessionmaker_() as two:
            first, second = await rows(one, sid, approval), await rows(two, sid, approval)
            assert first[0].status == second[0].status == "awaiting_approval"  # both read it
            await runtime.decide(one, first[0], actor, first[1].id, True)
            try:
                await runtime.decide(two, second[0], actor, second[1].id, True)
                refused = None
            except runtime.RuntimeError_ as exc:
                refused = exc
        await runtime.wait(uuid.UUID(sid))
    assert refused is not None and refused.status == 409 and "already decided" in str(refused)
    assert execute.call_count == 1
    _, events = await state(client, setup, sid)
    assert [e["kind"] for e in events].count("approval_decided") == 1


async def test_a_no_after_the_yes_does_not_take_its_place(
    client,
    setup,  # noqa: F811
    monkeypatch,
    users,
    sessionmaker_,
):
    actor = Actor(user_id=users["operator"].id, api_key_id=None, role=ROLE_OPERATOR)
    with respx.mock(assert_all_called=False) as mock:
        execute = mock.post(f"{AGENT}/tools/execute").mock(return_value=ran())
        _, sid, approval = await waiting(client, setup, mock, monkeypatch)
        async with sessionmaker_() as one, sessionmaker_() as two:
            first, second = await rows(one, sid, approval), await rows(two, sid, approval)
            await runtime.decide(one, first[0], actor, first[1].id, False)
            try:
                await runtime.decide(two, second[0], actor, second[1].id, True)
            except runtime.RuntimeError_:
                pass
        await runtime.wait(uuid.UUID(sid))
    assert not execute.called


# --- Stop is final --------------------------------------------------------------------


async def test_nothing_runs_when_the_stop_came_before_the_action(
    client,
    setup,  # noqa: F811
    monkeypatch,
    sessionmaker_,
):
    """The approval is accepted, and before its action starts somebody stops the
    agent, perhaps through another worker."""
    gate, real = asyncio.Event(), runtime.node_tools

    async def slow_tools(db, node_id):
        await gate.wait()
        return await real(db, node_id)

    with respx.mock(assert_all_called=False) as mock:
        execute = mock.post(f"{AGENT}/tools/execute").mock(return_value=ran())
        _, sid, approval = await waiting(client, setup, mock, monkeypatch)
        monkeypatch.setattr(runtime, "node_tools", slow_tools)
        url = f"/api/v1/agent/sessions/{sid}/approvals/{approval}"
        r = await client.post(url, headers=setup.headers, json={"decision": "approve"})
        assert r.status_code == 200, r.text
        async with sessionmaker_() as db:
            await db.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(sid))
                .values(status="stopped")
            )
            await db.commit()
        gate.set()
        await runtime.wait(uuid.UUID(sid))
    assert not execute.called
    assert (await state(client, setup, sid))[0]["status"] == "stopped"


async def test_an_approval_during_the_stop_is_stopped_too(
    client,
    setup,  # noqa: F811
    monkeypatch,
    users,
    sessionmaker_,
):
    actor = Actor(user_id=users["operator"].id, api_key_id=None, role=ROLE_OPERATOR)
    halt, times = runtime._halt, []
    with respx.mock(assert_all_called=False) as mock:
        execute = mock.post(f"{AGENT}/tools/execute").mock(return_value=ran())
        _, sid, approval = await waiting(client, setup, mock, monkeypatch)

        async def halt_then_approve(session_id):
            await halt(session_id)
            times.append(session_id)
            if len(times) == 1:  # the yes arrives between the two halves of the stop
                async with sessionmaker_() as db:
                    session, asked = await rows(db, sid, approval)
                    await runtime.decide(db, session, actor, asked.id, True)

        monkeypatch.setattr(runtime, "_halt", halt_then_approve)
        r = await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        assert r.status_code == 200 and r.json()["status"] == "stopped", r.text
        assert runtime.live_sessions() == []
        count = execute.call_count
        await asyncio.sleep(0.05)
    assert execute.call_count == count
    session, events = await state(client, setup, sid)
    assert session["status"] == "stopped" and events[-1]["kind"] == "stopped"
