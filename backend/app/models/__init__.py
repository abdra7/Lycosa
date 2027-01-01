"""All ORM models. Importing this package registers every table on Base.metadata
(required for Alembic autogenerate and metadata.create_all in tests)."""

from app.models.agent_session import AgentApproval, AgentCommandRule, AgentEvent, AgentSession
from app.models.attachment import Attachment
from app.models.audit import AuditLog
from app.models.bot import Bot
from app.models.bot_group import BotGroup, BotGroupMember, BotGroupMessage, BotGroupRun
from app.models.cli import AgentWorkflowRun, CliSession, CliWorkspace, WorkflowBlock
from app.models.knowledge import (
    Document,
    DocumentStatus,
    EmbeddingJob,
    JobStatus,
    KnowledgeCollection,
    RetrievalRequest,
)
from app.models.llm import LLMCredential, LLMProviderAccount, LLMRoutingPolicy, LLMUsage
from app.models.node import Agent, AgentCapability, Node, NodeStatus
from app.models.node_hardware import NodeHardwareOverride
from app.models.task import ExecutionStatus, Task, TaskExecution, TaskStatus, TaskType
from app.models.user import ApiKey, Role, Session, User
from app.models.waiting import WaitingMessage
from app.models.workflow import (
    RunStatus,
    StepRunStatus,
    Workflow,
    WorkflowRun,
    WorkflowStepRun,
)

__all__ = [
    "WaitingMessage",
    "AgentApproval",
    "AgentCommandRule",
    "AgentEvent",
    "AgentSession",
    "Agent",
    "AgentCapability",
    "ApiKey",
    "Attachment",
    "AuditLog",
    "AgentWorkflowRun",
    "Bot",
    "BotGroup",
    "BotGroupMember",
    "BotGroupMessage",
    "BotGroupRun",
    "CliSession",
    "CliWorkspace",
    "Document",
    "DocumentStatus",
    "EmbeddingJob",
    "ExecutionStatus",
    "JobStatus",
    "KnowledgeCollection",
    "LLMCredential",
    "LLMProviderAccount",
    "LLMRoutingPolicy",
    "LLMUsage",
    "Node",
    "NodeHardwareOverride",
    "NodeStatus",
    "RetrievalRequest",
    "Role",
    "RunStatus",
    "Session",
    "StepRunStatus",
    "Task",
    "TaskExecution",
    "TaskStatus",
    "TaskType",
    "User",
    "Workflow",
    "WorkflowBlock",
    "WorkflowRun",
    "WorkflowStepRun",
]
