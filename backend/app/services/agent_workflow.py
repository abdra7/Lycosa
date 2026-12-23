"""Runs an agent workflow (ADR-058): every agent after the ones it is connected
to, agents that don't wait for each other side by side. The run is a background
task of one worker, so it goes on when the page or the app is closed. Its row
is the state: Stop works by changing it, and a lease (as ADR-034) lets the
leader fail a run whose worker crashed.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.events import get_event_bus
from app.db.session import get_runtime_sessionmaker
from app.models import AgentWorkflowRun, CliSession
from app.services.audit import audit

logger = logging.getLogger("lycosa.agent_workflow")

SIDE_BY_SIDE = 4  # agents of one run that work at the same time
STALE_ERROR = (
    "The run was interrupted (Lycosa was closed or restarted). Nothing more of it will run."
)

# The computer that answers for an agent; None for a cloud model. A task on a
# computer has a time limit, so it gets one agent of the run after the other.
Place = str | None
ANY_COMPUTER = "any"  # Lycosa picks one, which could be any of them

# Prompts one agent and returns when it has answered; raises StepFailed.
Work = Callable[[uuid.UUID], Awaitable[None]]
_live: dict[uuid.UUID, asyncio.Task[None]] = {}


class StepFailed(Exception):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


def plan(agents: list[CliSession], start_at: uuid.UUID | None) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Which agents run, and for each the ones of them it waits for."""
    ids = {a.id for a in agents}
    before = {a.id: [i for d in a.depends_on or [] if (i := uuid.UUID(d)) in ids] for a in agents}
    if start_at is None:
        return before
    chosen = {start_at}
    while more := {a for a, needs in before.items() if a not in chosen and chosen & set(needs)}:
        chosen |= more
    return {a: [d for d in before[a] if d in chosen] for a in before if a in chosen}


def _free(place: Place, taken: list[Place]) -> bool:
    if place is None:
        return True
    return not any(t is not None and (t == place or ANY_COMPUTER in (t, place)) for t in taken)


async def start(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    name: str,
    run_input: str,
    agents: list[CliSession],
    needs: dict[uuid.UUID, list[uuid.UUID]],
    places: dict[uuid.UUID, Place],
    work: Work,
) -> AgentWorkflowRun:
    names = {a.id: a.name for a in agents}
    run = AgentWorkflowRun(
        workspace_id=workspace_id,
        input=run_input,
        status="running",
        steps={str(a): {"name": names[a], "status": "waiting"} for a in needs},
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    get_event_bus().publish("workflow.started", {"run_id": str(run.id), "name": name})
    task = asyncio.create_task(_drive(run.id, dict(run.steps), needs, places, work))
    _live[run.id] = task
    task.add_done_callback(lambda _: _live.pop(run.id, None))
    return run


async def _save(run_id: uuid.UUID, steps: dict[str, Any], **values: Any) -> bool:
    """False when the run is no longer running: somebody stopped it."""
    async with get_runtime_sessionmaker()() as db:
        saved = await db.execute(
            update(AgentWorkflowRun)
            .where(AgentWorkflowRun.id == run_id, AgentWorkflowRun.status == "running")
            .values(steps=steps, heartbeat_at=datetime.now(UTC), **values)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        return bool(getattr(saved, "rowcount", 0))


async def _drive(
    run_id: uuid.UUID,
    steps: dict[str, Any],
    needs: dict[uuid.UUID, list[uuid.UUID]],
    places: dict[uuid.UUID, Place],
    work: Work,
) -> None:
    working: dict[asyncio.Task[None], uuid.UUID] = {}

    def put(agent: uuid.UUID, **values: Any) -> None:
        steps[str(agent)] = {**steps[str(agent)], **values}

    def state(agent: uuid.UUID) -> str:
        return steps[str(agent)]["status"]

    try:
        while True:
            for agent, before in needs.items():  # skipping one can skip the next
                if state(agent) != "waiting":
                    continue
                lost = next((b for b in before if state(b) in ("failed", "skipped")), None)
                if lost is not None:
                    put(agent, status="skipped", error=f"{steps[str(lost)]['name']} didn't finish")
                elif (
                    len(working) < SIDE_BY_SIDE
                    and all(state(b) == "succeeded" for b in before)
                    and _free(places.get(agent), [places.get(w) for w in working.values()])
                ):
                    put(agent, status="running", started_at=_now())
                    working[asyncio.create_task(work(agent))] = agent
            if not working and any(state(a) == "waiting" for a in needs):
                if not await _save(run_id, dict(steps)):
                    return
                continue  # an agent before one that was skipped in this round
            if not working:
                break
            if not await _save(run_id, dict(steps)):
                return
            done, _ = await asyncio.wait(working, timeout=1.0, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                agent = working.pop(task)
                error = task.exception()
                if error is None:
                    put(agent, status="succeeded", finished_at=_now())
                    continue
                if not isinstance(error, StepFailed):
                    logger.error("an agent of run %s broke", run_id, exc_info=error)
                    error = StepFailed("Something went wrong in Lycosa. Look at its log.")
                put(agent, status="failed", error=str(error)[:2000], finished_at=_now())
        failed = [s["name"] for s in steps.values() if s["status"] == "failed"]
        status = "failed" if failed else "succeeded"
        problem = f"{', '.join(failed)} didn't finish" if failed else None
        if await _save(run_id, steps, status=status, error=problem, finished_at=datetime.now(UTC)):
            _announce(run_id, status, problem)
    except Exception:
        logger.exception("run %s of an agent workflow broke", run_id)
        problem = "Something went wrong in Lycosa. Look at its log."
        await _save(run_id, steps, status="failed", error=problem, finished_at=datetime.now(UTC))
    finally:
        for task in working:
            task.cancel()


def _announce(run_id: uuid.UUID, status: str, problem: str | None) -> None:
    bus = get_event_bus()
    bus.publish("workflow.finished", {"run_id": str(run_id), "status": status, "error": problem})
    if status == "failed":
        message = f"Workflow run failed: {problem}"
        bus.publish("alert.created", {"severity": "warning", "message": message})


async def wait(run_id: uuid.UUID) -> None:
    """Until this worker's run is over (tests)."""
    if (task := _live.get(run_id)) is not None:
        await task


def _closed(steps: dict[str, Any], running: str, error: str | None = None) -> dict[str, Any]:
    ended: dict[str, Any] = {}
    for agent, step in steps.items():
        if step["status"] == "running":
            step = {**step, "status": running, "error": error, "finished_at": _now()}
        elif step["status"] == "waiting":
            step = {**step, "status": "skipped"}
        ended[agent] = step
    return ended


async def stop(db: AsyncSession, run: AgentWorkflowRun) -> list[uuid.UUID]:
    """End the run and return the agents that were at work. The worker that
    runs it sees the new status and starts nothing more."""
    at_work = [uuid.UUID(a) for a, s in run.steps.items() if s["status"] == "running"]
    claimed = await db.execute(
        update(AgentWorkflowRun)
        .where(AgentWorkflowRun.id == run.id, AgentWorkflowRun.status == "running")
        .values(status="stopped", steps=_closed(run.steps, "stopped"), finished_at=func.now())
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    await db.refresh(run)
    if not getattr(claimed, "rowcount", 0):
        return []
    _announce(run.id, "stopped", None)
    return at_work


async def heartbeat_live_agent_runs(db: AsyncSession) -> None:
    if _live:
        await db.execute(
            update(AgentWorkflowRun)
            .where(AgentWorkflowRun.id.in_(list(_live)), AgentWorkflowRun.status == "running")
            .values(heartbeat_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        await db.commit()


async def reap_stale_agent_runs(db: AsyncSession) -> int:
    """Fail the runs whose worker is gone. Returns how many."""
    cutoff = datetime.now(UTC) - timedelta(seconds=get_settings().workflow_stale_after_seconds)
    last_beat = func.coalesce(AgentWorkflowRun.heartbeat_at, AgentWorkflowRun.started_at)
    stale = (AgentWorkflowRun.status == "running", last_beat < cutoff)
    reaped = 0
    for run in (await db.scalars(select(AgentWorkflowRun).where(*stale))).all():
        if run.id in _live:
            continue
        claimed = await db.execute(  # compare-and-set: a late heartbeat keeps it
            update(AgentWorkflowRun)
            .where(AgentWorkflowRun.id == run.id, *stale)
            .values(
                status="failed",
                error=STALE_ERROR,
                steps=_closed(run.steps, "failed", STALE_ERROR),
                finished_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        if getattr(claimed, "rowcount", 0) != 1:
            continue
        await audit(
            db,
            action="agent_workflow.run.reaped",
            resource_type="agent_workflow_run",
            resource_id=str(run.id),
        )
        await db.commit()
        reaped += 1
    return reaped
