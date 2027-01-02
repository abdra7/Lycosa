import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.llm.types import Effort, TokenTotals
from app.models.task import TaskType
from app.schemas.attachments import MAX_MESSAGE_CHARS, AttachmentInfos, WithAttachments
from app.schemas.blocks import Block, BlockOut, Side
from app.schemas.task import LLM_ROUTE_PATTERN, NonBlankText, TaskCreate, TaskOut
from app.schemas.waiting import WaitingOut

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


AgentMode = Literal["chat", "plan", "agent", "autonomous"]


class CliAgentSettings(BaseModel):
    """Where the session's agent works (Sprint 17 §13). Chat keeps the plain
    task path; the other modes run the agent loop with workspace tools."""

    model_config = ConfigDict(extra="forbid")

    mode: AgentMode = "chat"
    # the execution target: a computer and one folder its owner allowed
    node_id: uuid.UUID | None = None
    workspace: str | None = Field(default=None, min_length=1, max_length=1024)
    # sending workspace content to a cloud model needs the user's explicit yes
    cloud_consent: bool = False
    # work in a copy of its own, a Git worktree, instead of the folder (ADR-061)
    worktree: bool = False
    # the browser of that computer, if its owner turned it on (ADR-075). Not said:
    # an agent of a workflow has none, sessions and bots have it
    browser: bool | None = None

    @model_validator(mode="after")
    def target_for_tools(self) -> "CliAgentSettings":
        if self.mode != "chat" and (self.node_id is None or self.workspace is None):
            raise ValueError("Agent modes need a computer and a workspace folder")
        return self


class CliSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = "ollama"
    route: str | None = Field(default=None, pattern=LLM_ROUTE_PATTERN)
    llm_account_id: uuid.UUID | None = None
    model: str | None = Field(default=None, max_length=255)
    model_runtime: str | None = Field(default=None, max_length=50)  # see TaskCreate
    reasoning_effort: Effort | None = None  # with an account (ADR-069)
    type: TaskType | None = None
    knowledge_query: str | None = Field(default=None, max_length=10000)
    knowledge_collection: str | None = Field(default=None, max_length=100)
    agent: CliAgentSettings = Field(default_factory=CliAgentSettings)

    def task_fields(self) -> dict:
        """The settings a plain (chat-mode) task takes."""
        return self.model_dump(exclude={"agent"})

    @model_validator(mode="after")
    def valid_target(self) -> "CliSettings":
        TaskCreate(prompt="Validate session settings", **self.task_fields())
        return self


# the CLI's workspaces, or the Workflows page's agent workflows (ADR-058)
WorkspaceKind = Literal["cli", "workflow"]


class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    kind: WorkspaceKind = "cli"


# tokens since a chat's model last began to remember (ADR-092); 0 is off
TokenLimit = Annotated[int, Field(ge=0, le=100_000_000)]


class WorkspacePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    token_limit: TokenLimit | None = None

    @model_validator(mode="after")
    def non_null_name(self) -> "WorkspacePatch":
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        return self


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    token_limit: int | None = None  # of its agents, when they have none of their own
    created_at: datetime


def _once(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(ids))


Purpose = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$", to_lower=True)]
DependsOn = Annotated[list[uuid.UUID], Field(max_length=10), AfterValidator(_once)]


class Position(BaseModel):
    """Where the card is on the board, in its own pixels."""

    model_config = ConfigDict(extra="forbid")
    x: int = Field(ge=-100_000, le=100_000)
    y: int = Field(ge=-100_000, le=100_000)


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    # an agent of a workflow (ADR-058)
    purpose: Purpose | None = None
    color: Color | None = None
    depends_on: DependsOn = Field(default_factory=list)
    # which side of an If block before it leads here; "yes" when it isn't named
    branches: dict[uuid.UUID, Side] = Field(default_factory=dict, max_length=10)
    position: Position | None = None
    # makes the card a block instead of an agent (ADR-062)
    block: Block | None = None
    node_id: uuid.UUID | None = None
    settings: CliSettings = Field(default_factory=CliSettings)


class SessionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    archived: bool | None = None
    node_id: uuid.UUID | None = None
    settings: CliSettings | None = None
    purpose: Purpose | None = None
    color: Color | None = None
    depends_on: DependsOn | None = None
    branches: Annotated[dict[uuid.UUID, Side], Field(max_length=10)] | None = None
    position: Position | None = None
    block: Block | None = None
    token_limit: TokenLimit | None = None  # null: as the workflow says

    @model_validator(mode="after")
    def non_null_fields(self) -> "SessionPatch":
        for field in ("name", "archived", "settings", "depends_on", "branches", "block"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class AgentCopy(BaseModel):
    """Where an agent with its own copy of the project works (ADR-061)."""

    path: str
    branch: str


class AgentStatusOut(BaseModel):
    """The session's agent, when it has one; its timeline is read from
    /agent/sessions/{session_id}/events."""

    session_id: uuid.UUID
    mode: str
    status: str
    # what it waits for while it is `awaiting_approval`: a permission, or an answer
    asks: Literal["approval", "question"] | None = None
    last_error: str | None
    events: int = 0  # how far its timeline goes: a whole turn can lie between two looks
    # tokens of the agent's model calls in this session
    tokens: TokenTotals | None = None
    worktree: AgentCopy | None = None


class ClearOut(BaseModel):
    """From here on its model knows nothing of what was said before."""

    at: datetime
    by: Literal["user", "limit"]
    limit: int | None = None


class MemoryOut(BaseModel):
    """What its model used since it last began to remember."""

    used: int
    estimated: bool
    limit: int | None  # its own or the workflow's
    since: datetime | None


class ContextOut(BaseModel):
    """How much its model held with its last answer. How much it can hold, its provider or its
    computer says with its models."""

    used: int
    estimated: bool = False
    model: str
    provider: str = ""  # empty: a program on a computer
    node: uuid.UUID | None = None


class NextModelOut(BaseModel):
    """It takes these when its work is done."""

    model: str | None
    mode: AgentMode


class SessionOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    archived: bool
    node_id: uuid.UUID | None
    settings: CliSettings
    tasks: list[TaskOut]
    agent: AgentStatusOut | None = None
    # every turn of the session, the plain ones and the agent's; null: no model
    # has answered yet
    tokens: TokenTotals | None = None
    purpose: str | None
    color: str | None
    depends_on: list[uuid.UUID]
    branches: dict[uuid.UUID, Side] = Field(default_factory=dict)
    position: Position | None
    block: BlockOut | None = None
    waiting: list[WaitingOut] = Field(default_factory=list)
    token_limit: int | None = None
    memory: MemoryOut | None = None
    context: ContextOut | None = None
    clears: list[ClearOut] = Field(default_factory=list)
    next_model: NextModelOut | None = None
    created_at: datetime
    used_at: datetime  # when something last happened in it


class SessionPrompt(WithAttachments):
    model_config = ConfigDict(extra="forbid")
    prompt: NonBlankText = Field(max_length=MAX_MESSAGE_CHARS)

    def written(self) -> str:
        return self.prompt


class CommandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: NonBlankText = Field(max_length=20_000)


class CopyFile(BaseModel):
    path: str
    change: str  # created | modified | deleted | renamed
    added: int = 0
    removed: int = 0
    diff: str = ""  # empty for a file that isn't text


class CopyOut(AgentCopy):
    """What an agent changed in its own copy, and hasn't merged yet."""

    into: str | None  # the branch that is open in the user's folder
    files: list[CopyFile]
    file_count: int
    conflicts: list[str]  # files with conflict marks still in them
    uncommitted: int  # changes in the user's folder that the copy doesn't have


class CopyMerged(BaseModel):
    merged: bool  # False: there was nothing new
    into: str
    files: int


class RunStart(WithAttachments):
    model_config = ConfigDict(extra="forbid")
    input: NonBlankText = Field(max_length=MAX_MESSAGE_CHARS)
    # only this agent and the ones after it
    start_at: uuid.UUID | None = None

    def written(self) -> str:
        return self.input


class RunStep(BaseModel):
    name: str
    status: Literal["waiting", "running", "succeeded", "failed", "skipped", "stopped"]
    error: str | None = None
    # a waiting agent whose model had too many requests (`error`) is asked again then
    retry_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    took: Side | None = None  # the side an If block took
    off: bool = False  # skipped, because the run took the other side


class AgentRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    workspace_id: uuid.UUID
    input: str
    attachments: AttachmentInfos = Field(default_factory=list)
    status: Literal["running", "succeeded", "failed", "stopped"]
    steps: dict[uuid.UUID, RunStep]
    error: str | None
    started_by: str | None = None  # the schedule or webhook that started it
    started_at: datetime
    finished_at: datetime | None


class BoardOut(BaseModel):
    """All the page shows, in one request: it asks every two seconds, and a
    client has 120 requests a minute (ADR-008)."""

    agents: list[SessionOut]
    run: AgentRunOut | None  # the latest


class PositionsPut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # null gives a card's place back to the page
    positions: dict[uuid.UUID, Position | None] = Field(min_length=1, max_length=500)


class ModelForAll(BaseModel):
    """This agent's model and mode for all others. `cloud_consent`: what they read may go to
    its provider, which the user was asked for all of them together."""

    model_config = ConfigDict(extra="forbid")
    agent_id: uuid.UUID
    cloud_consent: bool = False


class NeedsSetup(BaseModel):
    id: uuid.UUID
    why: str


class ModelForAllOut(BaseModel):
    changed: list[uuid.UUID]
    queued: list[uuid.UUID]  # they work now, and take it afterwards
    needs_setup: list[NeedsSetup]  # as they were


class ClearedOut(BaseModel):
    cleared: list[uuid.UUID]
    working: list[uuid.UUID]  # as they were
