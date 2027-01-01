"""Runs an agent workflow (ADR-058): every agent after the ones it is connected
to, agents that don't wait for each other side by side. The run is a background
task of one worker, so it goes on when the page or the app is closed. Its row
is the state: Stop works by changing it, and a lease (as ADR-034) lets the
leader fail a run whose worker crashed.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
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
# A model with too many requests is asked again when its provider says so. If it
# names no time, the waits double from FIRST_WAIT to LONGEST_WAIT seconds.
FIRST_WAIT = 15.0
LONGEST_WAIT = 300.0
PATIENCE = 15 * 60.0  # all waits of one agent together; then it counts as failed
STALE_ERROR = (
    "The run was interrupted (Lycosa was closed or restarted). Nothing more of it will run."
)

# The computer that answers for an agent; None for a cloud model. A task on a
# computer has a time limit, so it gets one agent of the run after the other.
Place = str | None
ANY_COMPUTER = "any"  # Lycosa picks one, which could be any of them

Link = tuple[uuid.UUID, uuid.UUID]  # a card, and one it is connected to before it
# Prompts one agent, or lets a block do its part, and returns when it is done;
# raises StepFailed. The flag is set when its model had too many requests the last
# time. The set holds the connections this run doesn't use (ADR-062). An If
# block returns the side it took, "yes" or "no".
Work = Callable[[uuid.UUID, bool, set[Link]], Coroutine[Any, Any, str | None]]
# For each card, the sides of the If blocks before it that lead to it.
Sides = dict[uuid.UUID, dict[uuid.UUID, str]]
# The model an agent has now, in any form that changes with it, and its place.
Look = Callable[[uuid.UUID], Awaitable[tuple[Any, Place]]]
_live: dict[uuid.UUID, asyncio.Task[None]] = {}


class StepFailed(Exception):
    pass


class TryLater(StepFailed):
    """The model can answer later, after the seconds its provider asks for (None:
    it named no time)."""

    def __init__(self, reason: str, after: float | None) -> None:
        super().__init__(reason)
        self.after = after


@dataclass
class _Rest:
    """How long one agent has waited for its model."""

    times: int = 0
    seconds: float = 0.0
    until: float = 0.0  # time.monotonic()
    model: Any = None  # the one that had too many requests

    def again_in(self, after: float | None) -> float | None:
        """Seconds until the next try; None when the run doesn't wait that long."""
        wait = min(FIRST_WAIT * 2**self.times, LONGEST_WAIT)
        if after is not None:  # a time that was too short once is not trusted alone
            wait = max(after, wait) if self.times else after
        if self.seconds + wait > PATIENCE:
            return None
        self.times += 1
        self.seconds += wait
        self.until = time.monotonic() + wait
        return wait

    def gave_up(self, error: TryLater) -> str:
        why = f"{error}."
        if error.after is not None and error.after > PATIENCE:
            why += f" Its provider says to wait {_about(error.after)}."
        elif self.times:
            why = f"{error}, also after waiting {_about(self.seconds)}."
        return f"{why} Run again from here later, or give this agent another model."


def _about(seconds: float) -> str:
    for unit, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        if seconds >= 1.5 * size or size == 1:
            count = max(1, round(seconds / size))
            return f"{count} {unit}{'' if count == 1 else 's'}"
    raise AssertionError


def _now(later: float = 0.0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=later)).isoformat()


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
    look: Look,
    started_by: str | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> AgentWorkflowRun:
    names = {a.id: a.name for a in agents}
    run = AgentWorkflowRun(
        workspace_id=workspace_id,
        input=run_input,
        attachments=attachments,
        status="running",
        steps={str(a): {"name": names[a], "status": "waiting"} for a in needs},
        started_by=started_by,
    )
    sides = {a.id: {uuid.UUID(d): s for d, s in (a.branches or {}).items()} for a in agents}
    db.add(run)
    await db.commit()
    await db.refresh(run)
    get_event_bus().publish("workflow.started", {"run_id": str(run.id), "name": name})
    task = asyncio.create_task(_drive(run.id, dict(run.steps), needs, sides, places, work, look))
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
    sides: Sides,
    places: dict[uuid.UUID, Place],
    work: Work,
    look: Look,
) -> None:
    working: dict[asyncio.Task[str | None], uuid.UUID] = {}
    rests: dict[uuid.UUID, _Rest] = {}

    def put(agent: uuid.UUID, **values: Any) -> None:
        steps[str(agent)] = {**steps[str(agent)], **values}

    def state(agent: uuid.UUID) -> str:
        return steps[str(agent)]["status"]

    def off(agent: uuid.UUID) -> bool:
        """The run went past it: an If block took the other side."""
        return state(agent) == "skipped" and bool(steps[str(agent)].get("off"))

    def closed(before: uuid.UUID, agent: uuid.UUID) -> bool:
        """The run doesn't come this way from the card before."""
        side, took = sides.get(agent, {}).get(before), steps[str(before)].get("took")
        return off(before) or (side is not None and took is not None and side != took)

    try:
        while True:
            now = time.monotonic()
            for agent, rest in rests.items():
                if state(agent) == "waiting" and rest.until > now:
                    model, places[agent] = await look(agent)
                    if model != rest.model:  # the user gave it another one: no need to wait
                        rests[agent] = _Rest()
            starting: list[uuid.UUID] = []
            for agent, before in needs.items():  # skipping one can skip the next
                if state(agent) != "waiting":
                    continue
                lost = next(
                    (b for b in before if state(b) in ("failed", "skipped") and not off(b)), None
                )
                if lost is not None:
                    put(agent, status="skipped", error=f"{steps[str(lost)]['name']} didn't finish")
                elif before and all(closed(b, agent) for b in before):
                    put(agent, status="skipped", off=True)
                elif (
                    len(working) + len(starting) < SIDE_BY_SIDE
                    and all(state(b) == "succeeded" or off(b) for b in before)
                    and _free(
                        places.get(agent), [places.get(w) for w in (*working.values(), *starting)]
                    )
                    and (agent not in rests or rests[agent].until <= now)
                ):
                    put(agent, status="running", started_at=_now(), error=None, retry_at=None)
                    starting.append(agent)
            left = [r.until - now for a, r in rests.items() if state(a) == "waiting"]
            pause = min([1.0, *(seconds for seconds in left if seconds > 0)])
            idle = not working and not starting
            if idle and any(state(a) == "waiting" for a in needs):
                if not await _save(run_id, dict(steps)):
                    return
                if left:
                    await asyncio.sleep(pause)
                continue  # after a rest, or an agent before one that was skipped in this round
            if idle:
                break
            if not await _save(run_id, dict(steps)):
                return
            for agent in starting:  # only now: Stop goes by what is saved
                unused = {(a, b) for a, bs in needs.items() for b in bs if closed(b, a)}
                working[asyncio.create_task(work(agent, agent in rests, unused))] = agent
            done, _ = await asyncio.wait(
                working, timeout=pause, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                agent = working.pop(task)
                error = task.exception()
                if error is None:
                    side = {"took": task.result()} if task.result() else {}
                    put(agent, status="succeeded", finished_at=_now(), **side)
                    continue
                if isinstance(error, TryLater):
                    rest = rests.setdefault(agent, _Rest())
                    rest.model = (await look(agent))[0]
                    if (seconds := rest.again_in(error.after)) is not None:
                        put(agent, status="waiting", error=f"{error}.", retry_at=_now(seconds))
                        continue
                    error = StepFailed(rest.gave_up(error))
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
        await asyncio.gather(*working, return_exceptions=True)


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
        if step["status"] == "running" or step.get("retry_at"):
            step = {**step, "status": running, "error": error, "finished_at": _now()}
            step["retry_at"] = None
        elif step["status"] == "waiting":
            step = {**step, "status": "skipped"}
        ended[agent] = step
    return ended


async def stop(db: AsyncSession, run: AgentWorkflowRun) -> list[uuid.UUID]:
    """End the run and return the agents that were at work. This worker's part of
    it is over then: an agent that was just being started either works, so the
    caller can stop it, or never will. Another worker sees the new status."""
    await db.refresh(run, with_for_update=True)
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
    if (task := _live.get(run.id)) is not None:
        task.cancel()
        await asyncio.wait({task})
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
