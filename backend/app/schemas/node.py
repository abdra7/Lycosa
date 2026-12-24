import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, ValidationError, field_validator

from app.core.agenturl import normalize_agent_url
from app.models.node import NodeRole, NodeStatus
from app.schemas.hardware import HardwareProfileV2


class GpuInfo(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    vram_gb: float = Field(gt=0)
    count: int = Field(default=1, ge=1)


class OsInfo(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    version: str | None = Field(default=None, max_length=50)
    arch: str | None = Field(default=None, max_length=20)


class ModelDetails(BaseModel):
    """One model, as the program that runs it describes it; None = it didn't say."""

    name: str = Field(min_length=1, max_length=255)
    size_bytes: int | None = Field(default=None, ge=0)
    family: str | None = Field(default=None, max_length=100)
    parameters: str | None = Field(default=None, max_length=50)
    quantization: str | None = Field(default=None, max_length=50)
    context_length: int | None = Field(default=None, ge=0)
    capabilities: list[str] | None = Field(default=None, max_length=50)
    remote: bool = False  # answers on somebody else's servers


def _clipped(length: int) -> BeforeValidator:
    """Text for a person: a long one is cut, never a reason to refuse the node."""
    return BeforeValidator(lambda v: v[:length] if isinstance(v, str) else None)


class RuntimeInfo(BaseModel):
    """A program that runs models on this computer. `name` tells two of them
    apart, also two of the same kind."""

    name: str = Field(min_length=1, max_length=50)  # "ollama", "lmstudio", "llamacpp-8081"
    version: str | None = Field(default=None, max_length=50)
    models: list[str] = []
    # additive (Sprint 18, phase 3a). What it is, how to call it, its state
    # (ready, no_models, not_answering, needs_key, wrong_key, not_allowed, ...)
    # and what to do about it, in the agent's words
    kind: Annotated[str | None, _clipped(50)] = None
    api: Annotated[str | None, _clipped(20)] = None  # how it is called: ollama or openai
    label: Annotated[str | None, _clipped(100)] = None
    state: Annotated[str | None, _clipped(30)] = None
    message: Annotated[str | None, _clipped(1000)] = None
    # additive (Sprint 18); unreadable details are dropped rather than failing
    # the registration
    details: list[ModelDetails] = []

    @field_validator("details", mode="wrap")
    @classmethod
    def _lenient_details(cls, value: Any, handler: Any) -> list[ModelDetails]:
        try:
            return handler(value)
        except ValidationError:
            return []


class HardwareProfile(BaseModel):
    cpu_model: str = Field(min_length=1, max_length=200)
    cpu_cores: int = Field(ge=1, description="Logical cores")
    ram_gb: float = Field(gt=0)
    gpus: list[GpuInfo] = []  # empty list = CPU-only node
    storage_gb: float = Field(gt=0)
    storage_type: str | None = Field(default=None, max_length=20)  # nvme / ssd / hdd
    os: OsInfo
    runtimes: list[RuntimeInfo] = []
    extra: dict[str, Any] = {}  # forward-compat escape hatch
    # additive smart-detection profile (Sprint 17 Phase B); a malformed v2 is
    # dropped rather than failing the registration
    v2: HardwareProfileV2 | None = None

    @field_validator("v2", mode="wrap")
    @classmethod
    def _lenient_v2(cls, value: Any, handler: Any) -> HardwareProfileV2 | None:
        if value is None:
            return None
        try:
            return handler(value)
        except ValidationError:
            return None


class NodeRegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    hardware_profile: HardwareProfile
    # exec API contact info (sent by the Local Agent; ADR-011)
    agent_url: str | None = Field(default=None, max_length=255)
    agent_token: str | None = Field(default=None, min_length=16, max_length=128)

    @field_validator("agent_url")
    @classmethod
    def _bare_origin(cls, value: str | None) -> str | None:
        return None if value is None else normalize_agent_url(value)


class GpuMetrics(BaseModel):
    index: int | None = Field(default=None, ge=0)
    vendor: str | None = None
    name: str | None = None
    available: bool = True
    utilization_percent: float | None = Field(default=None, ge=0, le=100)
    memory_used_mb: float | None = Field(default=None, ge=0)
    memory_total_mb: float | None = Field(default=None, gt=0)
    memory_percent: float | None = Field(default=None, ge=0, le=100)
    temperature_c: float | None = None
    util_percent: float | None = Field(default=None, ge=0, le=100)
    mem_used_gb: float | None = Field(default=None, ge=0)
    temp_c: float | None = None


class NodeMetrics(BaseModel):
    runtime_health: dict[str, bool | None] = {}
    ram_available_mb: float | None = Field(default=None, ge=0)
    gpu_unavailable_reason: str | None = None
    cpu_percent: float = Field(ge=0, le=100)
    ram_percent: float = Field(ge=0, le=100)
    ram_used_gb: float | None = Field(default=None, ge=0)
    disk_percent: float | None = Field(default=None, ge=0, le=100)
    gpus: list[GpuMetrics] = []
    running_tasks: int = Field(default=0, ge=0)


class HeartbeatRequest(BaseModel):
    metrics: NodeMetrics


class HeartbeatResponse(BaseModel):
    status: str = "ok"
    heartbeat_interval_seconds: int


class ModelChoice(BaseModel):
    """Two programs can hold a model of the same name, so both identify it."""

    model_config = {"extra": "forbid"}

    runtime: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=255)


class NodePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    role: NodeRole | None = None
    # sent as null: no default, so Lycosa picks the first model that can chat
    default_model: ModelChoice | None = None


ModelAbility = Literal["completion", "tools", "vision", "thinking"]


class ModelAbilitiesPut(ModelChoice):
    """What the user says a model can do; null forgets it."""

    abilities: list[ModelAbility] | None = Field(max_length=4)


class NodeModelOut(BaseModel):
    """What the program that runs it said, or else the user; None = unknown."""

    name: str
    can_chat: bool | None
    tools: bool | None
    vision: bool | None
    thinking: bool | None
    remote: bool
    size_gb: float | None
    context_length: int | None
    parameters: str | None
    quantization: str | None
    set_by_you: bool = False  # the program doesn't say what it can do, the user did
    # whether it fits this computer's memory: gpu, partial, cpu or no; None = unknown
    fit: str | None = None


class NodeRuntimeOut(BaseModel):
    name: str
    version: str | None
    models: list[NodeModelOut]
    label: str  # its name for people
    answering: bool | None  # None: nobody asked it yet
    message: str | None  # why its models can't be used now, and what to do


class NodeModelsOut(BaseModel):
    default_model: ModelChoice | None  # chosen by the user
    default_installed: bool
    used_when_blank: ModelChoice | None  # what runs when a task names no model
    runtimes: list[NodeRuntimeOut]
    # its owner lets Lycosa use only some of its models
    limited: bool = False


class ModelInstallRequest(BaseModel):
    model: str = Field(min_length=1, max_length=100)  # Ollama tag, e.g. "llama3.1:8b"


class ModelRescanResponse(BaseModel):
    models: list[str]  # models the node's programs report as installed
    problems: list[str] = []  # programs whose models can't be used now, and why


class ModelInstallResponse(BaseModel):
    status: str  # "succeeded"
    models: list[str]  # models now installed on the node


class NodeOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    status: NodeStatus
    role: str | None
    recommended_role: str | None
    recommendation_confidence: float | None
    recommendation_rationale: list[str] | None
    cpu_cores: int | None
    ram_gb: float | None
    gpu_count: int | None
    gpu_vram_gb: float | None
    storage_gb: float | None
    os_name: str | None
    hardware_profile: dict[str, Any] | None
    last_heartbeat_at: datetime | None
    metrics: dict[str, Any] | None
    agent_url: str | None  # agent_token is deliberately never exposed
    # {ok, code, message, checked_at}: whether tasks can reach this computer
    reachability: dict[str, Any] | None = None
    # why an online computer can't receive tasks; null: it can, or it isn't known
    unreachable: str | None = None
    # why agents can't use files and commands there (its models they can); null:
    # they can, once a folder is allowed
    tools_refused: str | None = None
    # the version of its lycosa-agent, and whether the controller is newer
    agent_version: str | None = None
    agent_outdated: bool = False
    default_model: ModelChoice | None = None
    # whether it has a local model that can answer now; None = it can't have one
    # (it runs no agent) or isn't online
    has_model: bool | None = None
    created_at: datetime
    updated_at: datetime
