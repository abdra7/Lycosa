"""Several bots in one chat (ADR-087): what goes in and out."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.schemas.attachments import MAX_MESSAGE_CHARS, AttachmentInfos, WithAttachments
from app.schemas.blocks import Rhythm
from app.schemas.cli import CliSettings, Name, Purpose
from app.schemas.task import NonBlankText
from app.schemas.waiting import WaitingOut
from app.services.group_turns import RoutingMode, Why

MIN_BOTS, MAX_BOTS = 2, 8
Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class Participant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_id: uuid.UUID
    # without an @, the bot whose words stand in the message answers
    words: list[Word] = Field(default_factory=list, max_length=20)
    sums_up: bool = False


def _a_group(participants: list[Participant]) -> list[Participant]:
    if len({p.bot_id for p in participants}) != len(participants):
        raise ValueError("A bot can be in a group only once")
    if sum(p.sums_up for p in participants) > 1:
        raise ValueError("Only one bot can sum up")
    return participants


# in the order in which they answer
Participants = Annotated[
    list[Participant], Field(min_length=MIN_BOTS, max_length=MAX_BOTS), AfterValidator(_a_group)
]
MaxHops = Annotated[int, Field(ge=1, le=10)]


class GroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    participants: Participants
    routing_mode: RoutingMode = "fitting"
    max_hops: MaxHops = 3  # answers to one message, at most
    may_ask_each_other: bool = False
    # answers with content of a folder may go to the other bots' providers
    share_folder_content: bool = False


class GroupPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    participants: Participants | None = None
    routing_mode: RoutingMode | None = None
    max_hops: MaxHops | None = None
    may_ask_each_other: bool | None = None
    share_folder_content: bool | None = None

    @model_validator(mode="after")
    def non_null_fields(self) -> "GroupPatch":
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class GroupMessageIn(WithAttachments):
    model_config = ConfigDict(extra="forbid")
    text: NonBlankText = Field(max_length=MAX_MESSAGE_CHARS)

    def written(self) -> str:
        return self.text


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    job: Annotated[Purpose, Field(min_length=1)]
    # what it may do in the bot's folder. "none": it has no tools and only writes
    folder: Literal["none", "read", "change"] = "none"


class WorkflowPlan(BaseModel):
    """A workflow that a bot proposes: its steps, one after the other."""

    model_config = ConfigDict(extra="forbid")
    name: Name
    text: NonBlankText = Field(max_length=10_000)  # what the steps are asked to do
    steps: list[PlanStep] = Field(min_length=1, max_length=5)
    schedule: Rhythm | None = None


class PlannedWorkflow(BaseModel):
    """A plan that the user looked at, with what it runs on. Only the model of `settings`
    counts: what a step may do stands in the plan."""

    model_config = ConfigDict(extra="forbid")
    plan: WorkflowPlan
    settings: CliSettings
    node_id: uuid.UUID | None = None
    folder_node_id: uuid.UUID | None = None
    folder: str | None = None
    cloud_consent: bool = False
    run: bool = False


class PlanOut(WorkflowPlan):
    model_config = ConfigDict(extra="ignore")
    id: uuid.UUID
    state: Literal["waiting", "approved", "discarded"]
    model: str | None  # the bot's, as it was when it proposed the plan
    folder: str | None  # where its steps work; None: they only write
    # whose servers get what the steps read there; None: it stays in the user's network
    leaves_to: str | None
    workflow_id: uuid.UUID | None


class PlanApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # as the user's card shows it, so that nothing else can be approved
    schedule: Rhythm | None
    # the user's yes for `leaves_to`: the bot's own is never copied
    cloud_consent: bool = False


class MemberOut(BaseModel):
    bot_id: uuid.UUID
    name: str
    description: str
    icon: str | None
    color: str | None
    words: list[str]
    sums_up: bool
    # running is "switched on", as on the bot's card
    state: Literal["running", "stopped", "working", "waiting", "next"]


class TurnOut(BaseModel):
    bot_id: uuid.UUID
    name: str
    why: Why
    status: Literal["waiting", "running", "succeeded", "failed", "stopped", "skipped"]
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class GroupRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    message_id: int  # the user's message
    status: Literal["running", "waiting", "succeeded", "failed", "stopped", "max_hops_reached"]
    hops: int
    max_hops: int
    turns: list[TurnOut]
    error: str | None
    started_at: datetime
    finished_at: datetime | None


class StepsOut(BaseModel):
    """Where the bot's steps for one answer stand: /agent/sessions/{session_id}/events,
    after `after`, up to `until`."""

    session_id: uuid.UUID
    after: int
    until: int


class GroupMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    message_id: int
    kind: Literal["user", "bot", "note"]
    bot_id: uuid.UUID | None
    name: str | None
    icon: str | None
    color: str | None
    text: str
    attachments: AttachmentInfos = Field(default_factory=list)
    # what the bot did for it, in numbers: files_read, documents, files_changed, …
    did: dict[str, int] | None
    steps: StepsOut | None
    plan: PlanOut | None
    created_at: datetime


class GroupQuestion(BaseModel):
    """What a bot waits for: the event of its timeline that asks. The answer goes the way
    of today, /agent/sessions/{session_id}/approvals or /questions."""

    bot_id: uuid.UUID
    session_id: uuid.UUID
    folder: str  # where it works
    event: dict[str, Any]


class GroupOut(BaseModel):
    id: uuid.UUID
    name: str
    routing_mode: RoutingMode
    max_hops: int
    may_ask_each_other: bool
    share_folder_content: bool
    members: list[MemberOut]
    run: GroupRunOut | None  # the latest
    created_at: datetime
    updated_at: datetime


class GroupPage(BaseModel):
    """All that the page shows, in one request: a client has 120 a minute (ADR-008)."""

    group: GroupOut
    messages: list[GroupMessageOut]
    older: bool  # there are messages before these
    # by the number of its message, what became of each plan: the only thing that changes in
    # a message which a client has already
    plans: dict[int, PlanOut]
    question: GroupQuestion | None
    waiting: list[WaitingOut] = Field(default_factory=list)
