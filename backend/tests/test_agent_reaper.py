"""Lease on agent turns (ADR-052): the ADR-034 lease applied to CLI agent
sessions. A turn runs as a background task in the worker that started it, so
a controller crash or restart used to leave the session `running` forever
(and the CLI session busy). Every worker renews `heartbeat_at` on the turns it
runs; the leader fails `running` sessions whose lease lapsed."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent_runtime import runtime
from app.agent_runtime.runtime import (
    STALE_SESSION_ERROR,
    heartbeat_live_sessions,
    reap_stale_sessions,
)
from app.models import AuditLog
from app.models.agent_session import AgentEvent, AgentSession

LONG_AGO = timedelta(hours=1)
JUST_NOW = timedelta(seconds=5)


async def _session(
    db: AsyncSession, owner, *, status="running", beat_age: timedelta | None = LONG_AGO
) -> AgentSession:
    session = AgentSession(
        owner_user_id=owner,
        title="Lab",
        mode="agent",
        model="qwen",
        workspace="/home/me/lab",
        status=status,
        state={"pending": [{"id": "c1"}], "iterations": 3},
    )
    db.add(session)
    await db.commit()
    now = datetime.now(UTC)
    values = {"updated_at": now - LONG_AGO}
    values["heartbeat_at"] = None if beat_age is None else now - beat_age
    await db.execute(update(AgentSession).where(AgentSession.id == session.id).values(**values))
    await db.commit()
    return session


async def _reload(sessionmaker_: async_sessionmaker, sid) -> AgentSession:
    async with sessionmaker_() as db:
        return (await db.execute(select(AgentSession).where(AgentSession.id == sid))).scalar_one()


async def test_an_orphaned_turn_is_failed_audited_and_shown(
    db_session: AsyncSession, sessionmaker_: async_sessionmaker, users
):
    session = await _session(db_session, users["operator"].id)

    assert await reap_stale_sessions(db_session) == 1

    reaped = await _reload(sessionmaker_, session.id)
    assert reaped.status == "failed"
    assert reaped.last_error == STALE_SESSION_ERROR
    assert "crashed or restarted" in reaped.last_error
    assert reaped.state["pending"] == [] and reaped.state["iterations"] == 0
    (event,) = (
        await db_session.execute(select(AgentEvent).where(AgentEvent.session_id == session.id))
    ).scalars()
    assert event.kind == "error" and event.payload["message"] == STALE_SESSION_ERROR
    (entry,) = (
        await db_session.execute(select(AuditLog).where(AuditLog.action == "agent.session.reaped"))
    ).scalars()
    assert entry.resource_id == str(session.id)
    assert entry.detail["stale_after_seconds"] == 120
    assert await reap_stale_sessions(db_session) == 0  # idempotent


async def test_a_session_from_before_the_lease_falls_back_to_updated_at(
    db_session: AsyncSession, sessionmaker_: async_sessionmaker, users
):
    session = await _session(db_session, users["operator"].id, beat_age=None)
    assert await reap_stale_sessions(db_session) == 1
    assert (await _reload(sessionmaker_, session.id)).status == "failed"


async def test_a_live_lease_waiting_or_finished_sessions_are_left_alone(
    db_session: AsyncSession, sessionmaker_: async_sessionmaker, users
):
    owner = users["operator"].id
    live = await _session(db_session, owner, beat_age=JUST_NOW)
    waiting = await _session(db_session, owner, status="awaiting_approval")
    idle = await _session(db_session, owner, status="idle")
    stopped = await _session(db_session, owner, status="stopped")
    assert await reap_stale_sessions(db_session) == 0
    for s, status in ((live, "running"), (waiting, "awaiting_approval"), (idle, "idle")):
        assert (await _reload(sessionmaker_, s.id)).status == status
    assert (await _reload(sessionmaker_, stopped.id)).status == "stopped"


async def test_this_workers_turns_are_renewed_and_never_reaped(
    db_session: AsyncSession, sessionmaker_: async_sessionmaker, users, monkeypatch
):
    session = await _session(db_session, users["operator"].id)
    gate = asyncio.Event()
    task = asyncio.get_running_loop().create_task(gate.wait())
    monkeypatch.setitem(runtime._tasks, session.id, task)
    try:
        assert runtime.live_sessions() == [session.id]
        # even with a lapsed lease, the worker running it never reaps it
        assert await reap_stale_sessions(db_session) == 0
        assert await heartbeat_live_sessions(db_session) == 1
        renewed = await _reload(sessionmaker_, session.id)
        assert renewed.status == "running"
        beat = renewed.heartbeat_at
        assert beat is not None
        if beat.tzinfo is None:
            beat = beat.replace(tzinfo=UTC)
        assert datetime.now(UTC) - beat < timedelta(seconds=30)
    finally:
        gate.set()
        await task
    assert runtime.live_sessions() == []
    assert await heartbeat_live_sessions(db_session) == 0


async def test_a_heartbeat_landing_mid_reap_keeps_the_turn(
    db_session: AsyncSession, sessionmaker_: async_sessionmaker, users, monkeypatch
):
    session = await _session(db_session, users["operator"].id)
    real_execute = db_session.execute
    renewed: list[bool] = []

    async def execute(statement, *args, **kwargs):
        result = await real_execute(statement, *args, **kwargs)
        if not renewed and getattr(statement, "is_select", False):
            renewed.append(True)  # another worker's tick, just in time
            await real_execute(
                update(AgentSession)
                .where(AgentSession.id == session.id)
                .values(heartbeat_at=datetime.now(UTC))
                .execution_options(synchronize_session=False)
            )
        return result

    monkeypatch.setattr(db_session, "execute", execute)
    assert await reap_stale_sessions(db_session) == 0
    await db_session.commit()
    assert (await _reload(sessionmaker_, session.id)).status == "running"


@pytest.mark.parametrize("unknown", [uuid.uuid4()])
async def test_nothing_running_means_nothing_to_renew(db_session: AsyncSession, unknown):
    assert unknown not in runtime.live_sessions()
    assert await heartbeat_live_sessions(db_session) == 0


async def test_the_shared_lease_tick_renews_and_the_leader_reaps(
    db_session: AsyncSession, sessionmaker_: async_sessionmaker, users, monkeypatch
):
    import fakeredis

    from app.core.leader import LeaderGate, set_leader_gate
    from app.db.session import set_sessionmaker_override
    from app.main import _lease_tick

    owner = users["operator"].id
    orphan = await _session(db_session, owner)
    mine = await _session(db_session, owner)
    server = fakeredis.FakeServer()
    leader = LeaderGate(fakeredis.FakeAsyncRedis(server=server), instance_id="worker-a")
    follower = LeaderGate(fakeredis.FakeAsyncRedis(server=server), instance_id="worker-b")
    set_sessionmaker_override(sessionmaker_)
    gate = asyncio.Event()
    task = asyncio.get_running_loop().create_task(gate.wait())
    try:
        assert await leader.try_lead("lease-reaper", ttl_seconds=60)
        monkeypatch.setitem(runtime._tasks, mine.id, task)  # a follower runs `mine`
        set_leader_gate(follower)
        await _lease_tick()
        assert (await _reload(sessionmaker_, orphan.id)).status == "running"
        monkeypatch.delitem(runtime._tasks, mine.id)  # the leader does not run it
        set_leader_gate(leader)
        await _lease_tick()
        assert (await _reload(sessionmaker_, orphan.id)).status == "failed"
        # kept only because the follower's tick renewed its lease
        assert (await _reload(sessionmaker_, mine.id)).status == "running"
    finally:
        gate.set()
        await task
        set_sessionmaker_override(None)
        set_leader_gate(None)
