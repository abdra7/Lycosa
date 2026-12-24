"""What starts a workflow without the user (ADR-062): a schedule that is due,
and another app that calls a webhook's address.

A run started this way does what a click on Run does, for the same user and
with the same rights: an agent that has to ask before it acts still asks. The
task is always the one the owner wrote on the card. What a caller sends is only
material for the next cards, so knowing the address doesn't let anybody tell
the agents what to do.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbDep, Principal
from app.api.v1.agent_workflows import launch
from app.db.session import get_runtime_sessionmaker
from app.models import CliSession, CliWorkspace, User, WorkflowBlock
from app.models.user import ROLE_ADMIN, ROLE_OPERATOR
from app.schemas.blocks import ScheduleBlock, WebhookBlock
from app.services import workflow_blocks

router = APIRouter(prefix="/hooks", tags=["hooks"])
logger = logging.getLogger("lycosa.triggers")

MAX_BODY_BYTES = 256 * 1024
# A time of day that passed while Lycosa was off is not made up for.
TOO_LATE = timedelta(minutes=10)


async def _start(db: AsyncSession, row: WorkflowBlock, text: str) -> None:
    """Run what comes after this card, for the owner of its workflow. Raises
    HTTPException with the reason when it can't."""
    card = await db.get(CliSession, row.session_id)
    workflow = card and await db.get(CliWorkspace, card.workspace_id)
    if card is None or workflow is None or card.archived:
        raise HTTPException(404, "This card is not in a workflow any more.")
    owner = await db.get(User, workflow.owner_id) if workflow.owner_type == "user" else None
    if owner is None or not owner.is_active or owner.role.name not in (ROLE_ADMIN, ROLE_OPERATOR):
        raise HTTPException(409, "The owner of this workflow may not run it any more.")
    principal = Principal(type="user", id=owner.id, role=owner.role.name, email=owner.email)
    await launch(db, principal, workflow, text, card.id, started_by=card.name)


@router.post("/{token}", status_code=status.HTTP_202_ACCEPTED)
async def call_webhook(token: str, request: Request, db: DbDep) -> dict[str, str]:
    """Start the workflow of the webhook with this address. The address is the
    key: there is no login. The body goes to the cards after it."""
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY_BYTES:
            raise HTTPException(413, "Send at most 256 KB.")
    row = await db.scalar(
        select(WorkflowBlock).where(
            WorkflowBlock.type == "webhook",
            WorkflowBlock.hook_hash == workflow_blocks.hash_of(token),
        )
    )
    if row is None:
        raise HTTPException(404, "There is no webhook with this address.")
    block = workflow_blocks.parse(row)
    assert isinstance(block, WebhookBlock)
    if not block.enabled:
        raise HTTPException(409, "This webhook is switched off.")
    got = data.decode("utf-8", "replace").replace("\0", "").strip()
    # Only together with the run: one that is under way still reads the old one.
    workflow_blocks.did(row, "succeeded", workflow_blocks.shorten(got))
    await _start(db, row, block.text)
    return {"status": "started"}


async def run_due_schedules(now: datetime | None = None) -> int:
    """Start the workflows whose time has come. Returns how many."""
    now = now or datetime.now(UTC)
    async with get_runtime_sessionmaker()() as db:
        due = list(
            await db.scalars(
                select(WorkflowBlock.session_id).where(
                    WorkflowBlock.type == "schedule", WorkflowBlock.next_run_at <= now
                )
            )
        )
    started = 0
    for session_id in due:
        try:
            started += await _run_schedule(session_id, now)
        except Exception:
            logger.exception("the schedule of card %s broke", session_id)
    return started


async def _run_schedule(session_id: uuid.UUID, now: datetime) -> bool:
    async with get_runtime_sessionmaker()() as db:
        row = await db.get(WorkflowBlock, session_id)
        if row is None or row.next_run_at is None:
            return False
        block, was_due = workflow_blocks.parse(row), row.next_run_at
        assert isinstance(block, ScheduleBlock)
        # Take this time before anything else, so that it is used once, also when
        # two workers look at it or Lycosa stops halfway.
        taken = await db.execute(
            update(WorkflowBlock)
            .where(WorkflowBlock.session_id == session_id, WorkflowBlock.next_run_at == was_due)
            .values(next_run_at=workflow_blocks.next_time(block, now, was_due))
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        if not getattr(taken, "rowcount", 0):
            return False
        await db.refresh(row)
        if was_due.tzinfo is None:  # SQLite
            was_due = was_due.replace(tzinfo=UTC)
        problem = None
        if block.at is not None and now - was_due > TOO_LATE:
            problem = "Lycosa was not running at that time."
        else:
            workflow_blocks.did(row, "succeeded")
            try:
                await _start(db, row, block.text)
                return True
            except HTTPException as exc:
                problem = str(exc.detail)
                await db.rollback()
        await db.refresh(row)
        workflow_blocks.did(row, "skipped", error=problem)
        await db.commit()
        return False
