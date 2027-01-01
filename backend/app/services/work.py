"""How much works right now, for an update that stops all of it (ADR-094). Only numbers, and of
every user: the services on this computer stop for all of them."""

from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BotGroupRun, EmbeddingJob, Task, WorkflowRun
from app.models.agent_session import AgentSession
from app.models.cli import AgentWorkflowRun
from app.models.knowledge import JobStatus
from app.models.workflow import RunStatus
from app.services import bot_groups, orchestrator

AGENT_BUSY = ("running", "awaiting_approval")

pulls = 0  # models that a computer downloads now; the request waits for the end of it


class Work(BaseModel):
    agents: int  # a chat that gets its answer, in a session, a bot, a group or a workflow
    workflows: int
    groups: int
    documents: int
    downloads: int


async def now(db: AsyncSession) -> Work:
    async def count(model: type[Any], *where: Any) -> int:
        return await db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    unfinished = Task.status.in_(orchestrator._UNFINISHED)
    answers = await db.scalars(select(Task.cli_session_id).where(unfinished))
    steps = await db.scalars(
        select(AgentSession.cli_session_id).where(AgentSession.status.in_(AGENT_BUSY))
    )
    chats = [*answers, *steps]
    # an agent's turn has both; work from outside the app has no chat
    agents = len({c for c in chats if c is not None}) + sum(c is None for c in chats)
    return Work(
        agents=agents,
        workflows=await count(AgentWorkflowRun, AgentWorkflowRun.status == "running")
        + await count(WorkflowRun, WorkflowRun.status == RunStatus.RUNNING),
        groups=await count(BotGroupRun, BotGroupRun.status.in_(bot_groups.ACTIVE)),
        documents=await count(EmbeddingJob, EmbeddingJob.status == JobStatus.RUNNING),
        downloads=pulls,
    )
