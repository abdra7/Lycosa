import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response

from app.agent_runtime import runtime as agent_runtime
from app.api.v1 import events, waiting
from app.api.v1.router import api_v1_router
from app.api.v1.triggers import run_due_schedules
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.core.leader import get_leader_gate
from app.core.logging import request_id_var, setup_logging
from app.core.metrics import HTTP_DURATION, HTTP_REQUESTS, metrics_app
from app.core.phantom_privacy import PhantomPrivacyMiddleware, is_phantom
from app.core.ratelimit import RateLimitMiddleware
from app.db.session import get_runtime_sessionmaker, get_sessionmaker
from app.llm.provider_catalog import load_catalog as load_provider_catalog
from app.llm.vault import get_cipher
from app.services.agent_workflow import heartbeat_live_agent_runs, reap_stale_agent_runs
from app.services.bot_groups import heartbeat_live_group_runs, reap_stale_group_runs
from app.services.knowledge.ingestion import (
    heartbeat_live_ingestions,
    reap_stale_ingestions,
    reindex_outdated_collections,
)
from app.services.llm_recommendation import load_catalog_v2
from app.services.node import sweep_offline_nodes
from app.services.node_link import check_due_nodes
from app.services.orchestrator import heartbeat_live_tasks, reap_stale_tasks
from app.services.provider_registry import registry
from app.services.workflow import heartbeat_live_runs, reap_stale_runs
from app.version import APP_VERSION

logger = logging.getLogger("lycosa.lifespan")

settings = get_settings()
registry()  # fail startup on invalid deployment-owned provider aliases
load_catalog_v2()  # fail startup on an invalid model catalog (Sprint 17 Phase C)
load_provider_catalog()  # and on an invalid provider catalog (Phase D, ADR-051)
get_cipher()  # load (or create, once, across workers) the LLM credential key
setup_logging(settings.log_level)


async def _offline_sweeper() -> None:
    """Background loop: mark nodes offline when heartbeats stop (ADR-011).
    Under multiple workers only the leader sweeps (ADR-028); the others keep
    bidding each interval and take over if the leader's lock expires."""
    while True:
        interval = get_settings().offline_sweep_interval_seconds
        await asyncio.sleep(interval)
        try:
            if not await get_leader_gate().try_lead(
                "offline-sweeper", ttl_seconds=max(15, interval * 3)
            ):
                continue
            async with get_sessionmaker()() as db:
                flipped = await sweep_offline_nodes(db)
                if flipped:
                    logger.info("marked %d node(s) offline", flipped)
        except Exception:
            logger.exception("offline sweep failed; will retry next interval")


async def _reachability_loop() -> None:
    """Background loop: test the way back to each online node (Sprint 18),
    by the leader only. A node can be online and still get no tasks."""
    while True:
        interval = get_settings().offline_sweep_interval_seconds
        await asyncio.sleep(interval)
        try:
            # the lock outlives a slow round of checks
            if await get_leader_gate().try_lead("node-reachability", ttl_seconds=60):
                await check_due_nodes(get_runtime_sessionmaker())
        except Exception:
            logger.exception("checking the nodes' connections failed; will retry")


async def _lease_tick() -> None:
    """Every worker renews the lease on the workflow runs, tasks and agent
    turns it is executing; only the leader reaps the ones whose lease lapsed
    (ADR-034, ADR-035, ADR-052)."""
    interval = get_settings().workflow_heartbeat_interval_seconds
    async with get_runtime_sessionmaker()() as db:
        await heartbeat_live_runs(db)
        await heartbeat_live_tasks(db)
        await agent_runtime.heartbeat_live_sessions(db)
        await heartbeat_live_agent_runs(db)
        await heartbeat_live_group_runs(db)
    if not await get_leader_gate().try_lead("lease-reaper", ttl_seconds=max(15, interval * 3)):
        return
    async with get_runtime_sessionmaker()() as db:
        reaped = await reap_stale_runs(db)
        if reaped:
            logger.warning("marked %d orphaned workflow run(s) failed", reaped)
    async with get_runtime_sessionmaker()() as db:
        reaped = await reap_stale_tasks(db)
        if reaped:
            logger.warning("marked %d orphaned task(s) failed", reaped)
    async with get_runtime_sessionmaker()() as db:
        reaped = await agent_runtime.reap_stale_sessions(db)
        if reaped:
            logger.warning("marked %d orphaned agent turn(s) failed", reaped)
    async with get_runtime_sessionmaker()() as db:
        reaped = await reap_stale_agent_runs(db)
        if reaped:
            logger.warning("marked %d orphaned agent workflow run(s) failed", reaped)
    async with get_runtime_sessionmaker()() as db:
        reaped = await reap_stale_group_runs(db)
        if reaped:
            logger.warning("marked %d orphaned group run(s) failed", reaped)


async def _end_group_runs_from_before() -> None:
    """The only worker has just started: what a group did before is over. At once, not when
    its lease lapses, or a yes to a question from before would still start something."""
    if get_settings().workers > 1:
        return
    try:
        async with get_runtime_sessionmaker()() as db:
            await reap_stale_group_runs(db, all_of_them=True)
    except Exception:
        logger.exception("ending the groups' runs from before failed; the lease does it")


async def _lease_loop() -> None:
    await _end_group_runs_from_before()
    while True:
        await asyncio.sleep(get_settings().workflow_heartbeat_interval_seconds)
        try:
            await _lease_tick()
        except Exception:
            logger.exception("lease tick failed; will retry next interval")


async def _waiting_loop() -> None:
    """Background loop: send what waited until an agent was done (ADR-089)."""
    while True:
        await asyncio.sleep(1)
        try:
            await waiting.look()
        except Exception:
            logger.exception("looking at the waiting messages failed; will retry")


async def _schedule_loop() -> None:
    """Background loop: start the workflows whose schedule is due (ADR-062), by
    the leader only."""
    while True:
        await asyncio.sleep(15)
        try:
            if await get_leader_gate().try_lead("workflow-schedules", ttl_seconds=60):
                await run_due_schedules()
        except Exception:
            logger.exception("looking at the schedules failed; will retry")


async def _ingest_lease_tick() -> None:
    """Every worker renews the lease on the ingestions it is running; only the
    leader reaps `running` embedding jobs whose lease lapsed (ADR-036). This
    replaces the one-shot startup recovery (E2E-02), which a worker respawned
    after its lock expired ran against ingestions other workers still had in
    flight."""
    interval = get_settings().ingest_heartbeat_interval_seconds
    async with get_runtime_sessionmaker()() as db:
        await heartbeat_live_ingestions(db)
    if not await get_leader_gate().try_lead("ingest-reaper", ttl_seconds=max(15, interval * 3)):
        return
    async with get_runtime_sessionmaker()() as db:
        reaped = await reap_stale_ingestions(db)
        if reaped:
            logger.warning("marked %d orphaned document ingestion(s) failed", reaped)


async def _ingest_lease_loop() -> None:
    while True:
        await asyncio.sleep(get_settings().ingest_heartbeat_interval_seconds)
        try:
            await _ingest_lease_tick()
        except Exception:
            logger.exception("ingest lease tick failed; will retry next interval")


async def _reindex_knowledge() -> None:
    """Once per start, by one worker: re-index keyword collections from an
    older version (ADR-055). Retried until it succeeds, since the vector store
    may come up after the API."""
    while True:
        try:
            if await get_leader_gate().try_lead("knowledge-reindex", ttl_seconds=600):
                async with get_runtime_sessionmaker()() as db:
                    updated = await reindex_outdated_collections(db)
                if updated:
                    logger.info("re-indexed %d knowledge chunk(s) for keyword search", updated)
                return
        except Exception:
            logger.exception("re-indexing knowledge failed; will retry")
        await asyncio.sleep(get_settings().ingest_heartbeat_interval_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    tasks = [
        asyncio.create_task(_offline_sweeper()),
        asyncio.create_task(_reachability_loop()),
        asyncio.create_task(_lease_loop()),
        asyncio.create_task(_schedule_loop()),
        asyncio.create_task(_waiting_loop()),
        asyncio.create_task(_ingest_lease_loop()),
        asyncio.create_task(_reindex_knowledge()),
    ]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(
    title="Lycosa Control Plane",
    description="Distributed multi-agent AI orchestration platform — control plane API.",
    version=APP_VERSION,
    lifespan=lifespan,
)

register_error_handlers(app)
app.add_middleware(RateLimitMiddleware)


@app.middleware("http")
async def observability_middleware(request: Request, call_next) -> Response:
    """Request id for log correlation + HTTP metrics per route template."""
    if is_phantom(request.url.path):
        return await call_next(request)
    request_id = uuid.uuid4().hex[:16]
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    route = request.scope.get("route")
    path = getattr(route, "path", "unmatched")
    HTTP_REQUESTS.labels(request.method, path, str(response.status_code)).inc()
    HTTP_DURATION.labels(request.method, path).observe(time.perf_counter() - started)
    response.headers["X-Request-ID"] = request_id
    return response


app.add_middleware(PhantomPrivacyMiddleware)


app.include_router(api_v1_router)
app.include_router(events.router, prefix="/api/v1")
app.mount("/metrics", metrics_app())


@app.get("/healthz", tags=["health"])
async def healthz() -> dict[str, str]:
    """Liveness probe. Returns 200 when the API process is up."""
    return {"status": "ok", "version": APP_VERSION}
