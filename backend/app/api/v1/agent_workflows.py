"""Runs of an agent workflow (ADR-058). Its agents, blocks and connections are
the sessions of a workspace, served by cli.py. A schedule or a webhook starts a
run too: triggers.py."""

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_runtime import runtime as agent_runtime
from app.agent_runtime import worktrees
from app.api.deps import DbDep, Principal
from app.api.v1.cli import (
    _AGENT_BUSY,
    OperatorDep,
    _agent_of,
    _clear,
    _ensure_idle,
    _locked_session,
    _owned_workspaces,
    _stays_home,
    _validate_agent,
    _workflow,
    add_session,
    add_workspace,
    answers_before,
    dispatch_prompt,
    list_sessions,
    sources,
    start_agent_prompt,
    take_next_model,
)
from app.db.session import get_runtime_sessionmaker
from app.llm.accounts import Actor
from app.llm.routing import LOCAL_ONLY, is_local_target
from app.models import (
    AgentWorkflowRun,
    CliSession,
    CliWorkspace,
    LLMProviderAccount,
    Task,
    TaskStatus,
    WorkflowBlock,
)
from app.models.agent_session import AgentSession
from app.models.user import ROLE_ADMIN
from app.schemas.attachments import Given
from app.schemas.blocks import TRIGGERS, BlockOut, HttpBlock, IfBlock, Rhythm, ScheduleBlock
from app.schemas.bot_groups import PlannedWorkflow
from app.schemas.cli import (
    AgentRunOut,
    BoardOut,
    ClearedOut,
    CliAgentSettings,
    CliSettings,
    CopyMerged,
    CopyOut,
    ModelForAll,
    ModelForAllOut,
    NeedsSetup,
    PositionsPut,
    RunStart,
    SessionCreate,
    WorkspaceCreate,
    WorkspaceOut,
)
from app.services import agent_workflow, attachments, workflow_blocks
from app.services.agent_workflow import Link, StepFailed, TryLater
from app.services.attachments import Pasted
from app.services.audit import audit
from app.services.workflow_blocks import BlockFailed

router = APIRouter(prefix="/cli", tags=["cli"])
POLL_SECONDS = 0.5
MAX_AGENTS = 50
MODEL_KEYS = (
    "provider",
    "route",
    "llm_account_id",
    "model",
    "model_runtime",
    "reasoning_effort",
)


async def _place(db: DbDep, session: CliSession) -> agent_workflow.Place:
    if await db.get(WorkflowBlock, session.id) is not None:
        return None
    settings = CliSettings.model_validate(session.settings)
    if settings.llm_account_id is not None:
        account = await db.get(LLMProviderAccount, settings.llm_account_id)
        return f"account:{account.id}" if account is not None and is_local_target(account) else None
    if settings.route is not None:
        return agent_workflow.ANY_COMPUTER if settings.route in LOCAL_ONLY else None
    if settings.provider != "ollama":
        return None
    return str(session.node_id) if session.node_id else agent_workflow.ANY_COMPUTER


async def _look(session_id: uuid.UUID) -> tuple[Any, agent_workflow.Place]:
    async with get_runtime_sessionmaker()() as db:
        session = await db.get(CliSession, session_id)
        if session is None:
            return None, None
        model = [str(session.settings.get(k)) for k in MODEL_KEYS] + [str(session.node_id)]
        return model, await _place(db, session)


def _failure(error: str, retry: Any) -> StepFailed:
    if isinstance(retry, dict):
        return TryLater(str(retry.get("reason")), retry.get("after"))
    return StepFailed(error)


async def _hide_refused_try(db: DbDep, session_id: uuid.UUID, prompt: str) -> None:
    """The agent's chat shows the prompt once, with its answer. The tries the
    model refused stay in the history."""
    last = await db.scalar(
        select(Task)
        .where(Task.cli_session_id == session_id)
        .order_by(Task.queued_at.desc())
        .limit(1)
    )
    if last is not None and last.status == TaskStatus.FAILED:
        if (last.result or {}).get("retry") and last.payload.get("prompt") == prompt:
            last.cli_session_id = None
            await db.commit()


async def _do_block(
    principal: Principal, session_id: uuid.UUID, run_input: str, without: set[Link]
) -> str | None:
    """A block's part of a run. Returns the side an If block took."""
    async with get_runtime_sessionmaker()() as db:
        session, row = await db.get(CliSession, session_id), await db.get(WorkflowBlock, session_id)
        if session is None or row is None:
            raise StepFailed("This card was deleted.")
        block = workflow_blocks.parse(row)
        if not isinstance(block, IfBlock | HttpBlock):
            return None  # it only starts a run
        answers = "\n\n".join(a for _, a in await answers_before(db, session, without))
        if isinstance(block, IfBlock):
            text = answers if await sources(db, session, without) else run_input
            side = "yes" if workflow_blocks.judge(block, text) else "no"
            workflow_blocks.did(row, "succeeded", side)
            await db.commit()
            return side
        try:
            headers = workflow_blocks.headers_of(row)
        except BlockFailed as exc:
            raise StepFailed(str(exc)) from None
    output, failed = None, None
    try:
        output = await workflow_blocks.call_http(
            block,
            headers,
            {"answer": answers, "input": run_input},
            workflow_blocks.policy_for(principal.role == ROLE_ADMIN),
        )
    except BlockFailed as exc:
        failed = exc
    async with get_runtime_sessionmaker()() as db:
        if (row := await db.get(WorkflowBlock, session_id)) is not None:
            status = "failed" if failed else "succeeded"
            workflow_blocks.did(row, status, output, str(failed) if failed else None)
            await db.commit()
    if failed is not None and failed.after is not None:
        raise TryLater(str(failed).removesuffix("."), failed.after or None)
    if failed is not None:
        raise StepFailed(str(failed))
    return None


async def _ask(
    principal: Principal,
    session_id: uuid.UUID,
    prompt: str,
    again: bool,
    without: set[Link],
    alone: bool,
    pasted: Sequence[Pasted] = (),
) -> str | None:
    """One card's part of a run; an agent gets the same prompt its own input box
    sends. `again`: its model had too many requests the last time. `without`: the
    connections the run doesn't use. `alone`: a schedule or a webhook started it."""
    async with get_runtime_sessionmaker()() as db:
        session = await db.get(CliSession, session_id)
        if session is None:
            raise StepFailed("This agent was deleted.")
        if session.next_model is not None and not again:
            await _ensure_idle(db, session_id)
            await take_next_model(db, principal, session)
            await db.commit()
        block = await db.get(WorkflowBlock, session_id) is not None
    if block:
        whole = attachments.in_place(prompt, pasted)
        return await _do_block(principal, session_id, whole, without)
    async with get_runtime_sessionmaker()() as db:
        chat = CliSettings.model_validate(session.settings).agent.mode == "chat"
        try:
            if not chat:
                _, agent = await start_agent_prompt(
                    db, principal, session_id, prompt, again, without, alone, pasted=pasted
                )
                agent_id = agent.id
            elif again:
                await _hide_refused_try(db, session_id, prompt)
        except HTTPException as exc:
            raise StepFailed(str(exc.detail)) from None
    if chat:
        try:
            task = await dispatch_prompt(principal, session_id, prompt, without, pasted=pasted)
        except HTTPException as exc:
            raise StepFailed(str(exc.detail)) from None
        if task.status != TaskStatus.SUCCEEDED:
            raise _failure(task.error or "The task failed.", (task.result or {}).get("retry"))
        return None
    while True:  # an approval can take the user as long as they like
        await asyncio.sleep(POLL_SECONDS)
        async with get_runtime_sessionmaker()() as db:
            agent = await db.get(AgentSession, agent_id)
        if agent is None:
            raise StepFailed("This agent was deleted.")
        if agent.status in _AGENT_BUSY:
            continue
        if agent.status != "idle":
            error = agent.last_error or f"The agent was {agent.status}."
            raise _failure(error, agent.state.get("retry") if agent.status == "failed" else None)
        return None


async def _runs(db: DbDep, workspace_id: uuid.UUID, limit: int) -> list[AgentRunOut]:
    runs = await db.scalars(
        select(AgentWorkflowRun)
        .where(AgentWorkflowRun.workspace_id == workspace_id)
        .order_by(AgentWorkflowRun.started_at.desc())
        .limit(limit)
    )
    return [AgentRunOut.model_validate(r) for r in runs]


@router.get("/workspaces/{workspace_id}/board", response_model=BoardOut)
async def get_board(workspace_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> BoardOut:
    await _workflow(db, workspace_id, principal)
    latest = await _runs(db, workspace_id, 1)
    agents = await list_sessions(workspace_id, db, principal)
    return BoardOut(agents=agents, run=latest[0] if latest else None)


@router.put("/workspaces/{workspace_id}/positions", status_code=status.HTTP_204_NO_CONTENT)
async def put_positions(
    workspace_id: uuid.UUID, body: PositionsPut, db: DbDep, principal: OperatorDep
) -> None:
    """Move many cards at once. A card deleted in the meantime is left out."""
    await _workflow(db, workspace_id, principal)
    for session in await db.scalars(
        select(CliSession).where(
            CliSession.workspace_id == workspace_id, CliSession.id.in_(body.positions)
        )
    ):
        place = body.positions[session.id]
        session.position = place and place.model_dump()
    await db.commit()


@router.post("/workspaces/{workspace_id}/model", response_model=ModelForAllOut)
async def use_model_for_all(
    workspace_id: uuid.UUID, body: ModelForAll, db: DbDep, principal: OperatorDep
) -> ModelForAllOut:
    """Give all other agents this agent's model and mode. Each keeps its own computer for
    its tools, its folder and its copy. One that works now takes them when it is done; one
    that can't work so stays as it is, and the answer says why (ADR-092)."""
    await _workflow(db, workspace_id, principal)
    source = await db.scalar(
        select(CliSession).where(
            CliSession.workspace_id == workspace_id, CliSession.id == body.agent_id
        )
    )
    if source is None or await db.get(WorkflowBlock, source.id) is not None:
        raise HTTPException(404, "Agent not found")
    chosen = CliSettings.model_validate(source.settings)
    leaves = not await _stays_home(db, source.node_id, chosen)
    tools = chosen.agent.mode != "chat"
    if tools and leaves and not body.cloud_consent:
        raise HTTPException(
            422,
            "This model runs in the cloud: confirm that what these agents read in their "
            "folders, and pictures of web pages, may be sent to the provider (cloud_consent)",
        )
    agent = {"mode": chosen.agent.mode, **({"cloud_consent": True} if tools and leaves else {})}
    after = {
        "settings": {k: source.settings.get(k) for k in MODEL_KEYS},
        "agent": agent,
        "node_id": str(source.node_id) if source.node_id else None,
    }
    out = ModelForAllOut(changed=[], queued=[], needs_setup=[])
    others = select(CliSession.id).where(
        CliSession.workspace_id == workspace_id,
        CliSession.id != source.id,
        CliSession.archived.is_(False),
        CliSession.id.not_in(select(WorkflowBlock.session_id)),
    )
    for session_id in list(await db.scalars(others.order_by(CliSession.created_at))):
        session = await _locked_session(db, session_id, principal)
        own = session.settings.get("agent") or {}
        try:
            wanted = CliSettings.model_validate(
                {**session.settings, **after["settings"], "agent": {**own, **agent}}
            )
            await _validate_agent(db, principal, source.node_id, wanted)
        except ValidationError:
            why = "It has no computer or folder for its tools yet."
            out.needs_setup.append(NeedsSetup(id=session_id, why=why))
            continue
        except HTTPException as exc:
            out.needs_setup.append(NeedsSetup(id=session_id, why=str(exc.detail)))
            continue
        session.next_model = after
        try:
            await _ensure_idle(db, session_id)
        except HTTPException:
            out.queued.append(session_id)
            continue
        await take_next_model(db, principal, session)
        out.changed.append(session_id)
    await audit(
        db,
        action="agent_workflow.model",
        **principal.audit_actor(),
        resource_type="cli_workspace",
        resource_id=str(workspace_id),
        detail={
            "mode": chosen.agent.mode,
            "changed": len(out.changed),
            "queued": len(out.queued),
            "needs_setup": len(out.needs_setup),
        },
    )
    await db.commit()
    return out


@router.post("/workspaces/{workspace_id}/clear", response_model=ClearedOut)
async def clear_all(workspace_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> ClearedOut:
    """The models of all agents that rest forget what was said (ADR-092)."""
    await _workflow(db, workspace_id, principal)
    out = ClearedOut(cleared=[], working=[])
    agents = select(CliSession.id).where(
        CliSession.workspace_id == workspace_id,
        CliSession.archived.is_(False),
        CliSession.id.not_in(select(WorkflowBlock.session_id)),
    )
    for session_id in list(await db.scalars(agents.order_by(CliSession.created_at))):
        session = await _locked_session(db, session_id, principal)
        try:
            await _ensure_idle(db, session_id)
        except HTTPException:
            out.working.append(session_id)
            continue
        await _clear(db, principal, session)
        out.cleared.append(session_id)
    await db.commit()
    return out


@router.post(
    "/workspaces/{workspace_id}/runs",
    response_model=AgentRunOut,
    status_code=status.HTTP_201_CREATED,
)
async def start_run(
    workspace_id: uuid.UUID, body: RunStart, db: DbDep, principal: OperatorDep
) -> AgentRunOut:
    """Run the workflow: every agent gets the input, its own job and the
    answers of the agents connected to it. Returns at once."""
    workflow = await _workflow(db, workspace_id, principal)
    run = await launch(db, principal, workflow, body.input, body.start_at, given=body.attachments)
    return AgentRunOut.model_validate(run)


_MODES = {"none": "chat", "read": "plan", "change": "agent"}


async def build_plan(
    db: AsyncSession,
    principal: Principal,
    plan: dict[str, Any],
    *,
    settings: dict[str, Any],
    node_id: str | uuid.UUID | None,
    folder: tuple[str | uuid.UUID | None, str | None],
    schedule: Rhythm | None,
    cloud_consent: bool,
) -> CliWorkspace:
    """The workflow of a plan that a model proposed, in one piece: all of it, or nothing. It
    passes the checks that a workflow made by hand passes. `folder`: its computer and path."""
    workflow = await add_workspace(
        db, principal, WorkspaceCreate(name=plan["name"], kind="workflow")
    )
    cards: list[CliSession] = []
    now = datetime.now(UTC)

    async def add(**fields: Any) -> None:
        body = SessionCreate(depends_on=[card.id for card in cards[-1:]], **fields)
        card, _, _ = await add_session(db, principal, workflow, body)
        # the database gives all of them one time, and lists go by it
        card.created_at = now + timedelta(milliseconds=len(cards))
        cards.append(card)

    if schedule is not None:
        block = ScheduleBlock(type="schedule", text=plan["text"], **schedule.model_dump())
        await add(name="Schedule", block=block)
    for step in plan["steps"]:
        agent = CliAgentSettings()
        if step["folder"] != "none":
            agent = CliAgentSettings(
                mode=_MODES[step["folder"]],
                node_id=folder[0],
                workspace=folder[1],
                cloud_consent=cloud_consent,
            )
        await add(
            name=step["name"],
            purpose=step["job"],
            node_id=node_id,
            settings=CliSettings(**settings, agent=agent),
        )
    return workflow


@router.post(
    "/workspaces/from-plan", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED
)
async def from_plan(body: PlannedWorkflow, db: DbDep, principal: OperatorDep) -> CliWorkspace:
    """A workflow that the voice assistant prepared and the user looked at (ADR-097)."""
    settings = body.settings.model_dump(mode="json", include=set(MODEL_KEYS))
    workflow = await build_plan(
        db,
        principal,
        body.plan.model_dump(mode="json"),
        settings=settings,
        node_id=body.node_id,
        folder=(body.folder_node_id, body.folder),
        schedule=body.plan.schedule,
        cloud_consent=body.cloud_consent,
    )
    await db.commit()
    if body.run:
        await launch(db, principal, workflow, body.plan.text, None)
    await db.refresh(workflow)
    return workflow


async def launch(
    db: DbDep,
    principal: Principal,
    workflow: CliWorkspace,
    text: str,
    start_at: uuid.UUID | None,
    started_by: str | None = None,
    given: Sequence[Given] = (),
) -> AgentWorkflowRun:
    """`started_by`: the schedule or webhook that starts it, not the user. `given`: pasted
    texts of its input (ADR-088)."""
    workspace_id = workflow.id
    # a write lock, so two clicks can't start two runs
    await db.execute(
        update(CliWorkspace).where(CliWorkspace.id == workspace_id).values(name=workflow.name)
    )
    running = await db.scalar(
        select(AgentWorkflowRun.id).where(
            AgentWorkflowRun.workspace_id == workspace_id, AgentWorkflowRun.status == "running"
        )
    )
    if running is not None:
        raise HTTPException(409, "This workflow is already running.")
    agents = list(
        await db.scalars(
            select(CliSession)
            .where(CliSession.workspace_id == workspace_id, CliSession.archived.is_(False))
            .order_by(CliSession.created_at, CliSession.id)
        )
    )
    if not agents:
        raise HTTPException(409, "Add an agent first.")
    if len(agents) > MAX_AGENTS:
        raise HTTPException(409, f"A run takes at most {MAX_AGENTS} agents.")
    if start_at is not None and start_at not in {a.id for a in agents}:
        raise HTTPException(422, "That agent is not in this workflow.")
    text = text.strip()
    unused: set[Link] = set()
    if started_by is not None:  # what another trigger got earlier has no part in this run
        triggers = await db.scalars(
            select(WorkflowBlock.session_id).where(
                WorkflowBlock.session_id.in_([a.id for a in agents]),
                WorkflowBlock.type.in_(TRIGGERS),
                WorkflowBlock.session_id != start_at,
            )
        )
        unused = {(a.id, t) for t in triggers for a in agents}
    await audit(
        db,
        action="agent_workflow.run.start",
        **principal.audit_actor(),
        resource_type="cli_workspace",
        resource_id=str(workspace_id),
        detail={"name": workflow.name} | ({"started_by": started_by} if started_by else {}),
    )
    pasted = await attachments.keep(db, principal, workspace_id, given)
    return await agent_workflow.start(
        db,
        workspace_id,
        workflow.name,
        text,
        agents,
        agent_workflow.plan(agents, start_at),
        {a.id: await _place(db, a) for a in agents},
        lambda card, again, without: _ask(
            principal,
            card,
            text,
            again,
            without | unused,
            alone=started_by is not None,
            pasted=pasted,
        ),
        _look,
        started_by,
        **attachments.infos(pasted),
    )


@router.post("/sessions/{session_id}/webhook", response_model=BlockOut)
async def new_webhook_address(session_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> BlockOut:
    """Give a webhook a new address. The old one stops working at once."""
    await _locked_session(db, session_id, principal)
    row = await db.get(WorkflowBlock, session_id)
    if row is None or row.type != "webhook":
        raise HTTPException(404, "This card is not a webhook.")
    workflow_blocks.new_address(row)
    await audit(
        db,
        action="agent_workflow.webhook.new_address",
        **principal.audit_actor(),
        resource_type="cli_session",
        resource_id=str(session_id),
    )
    await db.commit()
    await db.refresh(row)
    return workflow_blocks.out(row)


@router.get("/workspaces/{workspace_id}/runs", response_model=list[AgentRunOut])
async def list_runs(
    workspace_id: uuid.UUID, db: DbDep, principal: OperatorDep
) -> list[AgentRunOut]:
    """The latest 20 runs, newest first."""
    await _workflow(db, workspace_id, principal)
    return await _runs(db, workspace_id, 20)


@router.post("/runs/{run_id}/stop", response_model=AgentRunOut)
async def stop_run(run_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> AgentRunOut:
    """Start no more agents, and stop the ones working with tools. A chat
    answer that is on its way still arrives."""
    run = await db.scalar(
        select(AgentWorkflowRun).where(
            AgentWorkflowRun.id == run_id,
            AgentWorkflowRun.workspace_id.in_(_owned_workspaces(principal)),
        )
    )
    if run is None:
        raise HTTPException(404, "Run not found")
    for session_id in await agent_workflow.stop(db, run):
        agent = await _agent_of(db, session_id)
        if agent is not None and agent.status in _AGENT_BUSY:
            await agent_runtime.stop(db, agent, Actor.from_principal(principal))
    await db.refresh(run)
    return AgentRunOut.model_validate(run)


# --- an agent's own copy of the project (ADR-061) ----------------------------------


async def _agent_with_copy(
    db: DbDep, session_id: uuid.UUID, principal: Principal, *, idle: bool
) -> AgentSession:
    await _locked_session(db, session_id, principal)  # 404 unless it is the user's own
    if idle:
        await _ensure_idle(db, session_id)
    agent = await _agent_of(db, session_id)
    if agent is None or not agent.state.get("worktree"):
        raise HTTPException(404, "This agent has no copy of the project yet.")
    return agent


@router.get("/sessions/{session_id}/copy", response_model=CopyOut)
async def get_copy(session_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> CopyOut:
    """What the agent changed in its copy since it was last merged."""
    agent = await _agent_with_copy(db, session_id, principal, idle=False)
    await db.rollback()  # only read: don't hold the lock while Git works
    await db.refresh(agent)
    try:
        return CopyOut.model_validate(await worktrees.status(db, agent))
    except agent_runtime.RuntimeError_ as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.post("/sessions/{session_id}/copy/merge", response_model=CopyMerged)
async def merge_copy(session_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> CopyMerged:
    """Bring the agent's work into the user's folder, as a commit on the branch
    that is open there. On a conflict the folder stays as it is."""
    agent = await _agent_with_copy(db, session_id, principal, idle=True)
    try:
        done = await worktrees.merge(db, agent)
    except agent_runtime.RuntimeError_ as exc:
        raise HTTPException(exc.status, str(exc)) from None
    await _audit_copy(db, principal, agent, "merge", into=done.get("into"), files=done.get("files"))
    return CopyMerged.model_validate(done)


@router.delete("/sessions/{session_id}/copy", status_code=status.HTTP_204_NO_CONTENT)
async def discard_copy(session_id: uuid.UUID, db: DbDep, principal: OperatorDep) -> None:
    """Throw away what the agent did since the last merge. Its next prompt
    starts from the folder again."""
    agent = await _agent_with_copy(db, session_id, principal, idle=True)
    try:
        await worktrees.remove(db, agent, discard=True)
    except agent_runtime.RuntimeError_ as exc:
        raise HTTPException(exc.status, str(exc)) from None
    await _audit_copy(db, principal, agent, "discard")


async def _audit_copy(
    db: DbDep, principal: Principal, agent: AgentSession, what: str, **detail: Any
) -> None:
    await audit(
        db,
        action=f"agent.copy.{what}",
        **principal.audit_actor(),
        resource_type="agent_session",
        resource_id=str(agent.id),
        detail={"workspace": agent.workspace, **detail},
    )
    await db.commit()
