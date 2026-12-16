"""hardware_profile.v2 (Sprint 17 Phase B): what the Local Agent's probes found,
what the owner corrected, and the effective view every estimate uses.

The v2 document is additive: it rides next to the v1 HardwareProfile fields.
It is validated leniently (unknown keys are ignored, bad values dropped) so a
newer agent can never break registration.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Confidence = Literal["high", "medium", "low"]
Backend = Literal["cuda", "rocm", "metal", "vulkan", "none"]
MemoryKind = Literal["dedicated", "unified", "shared"]
# how sure we are about a value, as the desktop labels it
ValueState = Literal["detected", "estimated", "unknown", "set_by_you"]


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ProbeSummary(_Lenient):
    confidence: Confidence = "low"
    source: str = Field(default="", max_length=200)
    error: str | None = Field(default=None, max_length=500)


class HostV2(_Lenient):
    os: str | None = Field(default=None, max_length=50)
    os_version: str | None = Field(default=None, max_length=100)
    arch: str | None = Field(default=None, max_length=20)
    virtualization: Literal["none", "wsl", "container", "vm"] = "none"


class CpuV2(_Lenient):
    model: str | None = Field(default=None, max_length=200)
    arch: str | None = Field(default=None, max_length=20)
    logical_cores: int | None = Field(default=None, ge=1, le=4096)
    physical_cores: int | None = Field(default=None, ge=1, le=4096)
    sockets: int = Field(default=1, ge=1, le=64)
    numa_nodes: int = Field(default=1, ge=1, le=64)
    flags: list[str] = Field(default_factory=list, max_length=32)
    simd: str = Field(default="none", max_length=16)


class MemoryV2(_Lenient):
    total_gb: float | None = Field(default=None, gt=0, le=65536)
    available_gb: float | None = Field(default=None, ge=0, le=65536)
    limit_gb: float | None = Field(default=None, gt=0, le=65536)
    swap_gb: float = Field(default=0, ge=0)
    swap_counted: bool = False
    zram: bool = False
    pressure: bool = False


class GpuV2(_Lenient):
    key: str = Field(min_length=1, max_length=120)
    vendor: str = Field(default="other", max_length=20)
    name: str | None = Field(default=None, max_length=200)
    pci_id: str | None = Field(default=None, max_length=20)
    backend: Backend = "none"
    memory_gb: float | None = Field(default=None, gt=0, le=4096)
    memory_free_gb: float | None = Field(default=None, ge=0, le=4096)
    memory_kind: MemoryKind = "dedicated"
    unified: bool = False
    integrated: bool = False
    virtual: bool = False
    usable_by_ollama: bool | None = None
    reason: str | None = Field(default=None, max_length=300)
    compute: str | None = Field(default=None, max_length=20)
    confidence: Confidence = "low"
    source: str = Field(default="", max_length=200)


class NpuV2(_Lenient):
    key: str = Field(min_length=1, max_length=120)
    vendor: str = Field(default="other", max_length=20)
    name: str = Field(default="NPU", max_length=200)
    used_by_runtimes: bool = False
    note: str | None = Field(default=None, max_length=300)


class DiskV2(_Lenient):
    path: str | None = Field(default=None, max_length=1024)
    free_gb: float | None = Field(default=None, ge=0)
    total_gb: float | None = Field(default=None, gt=0)
    exists: bool = False


class LoadedModel(_Lenient):
    name: str = Field(max_length=200)
    size_gb: float | None = None
    vram_gb: float = 0
    on_gpu: bool = False


class OllamaRuntime(_Lenient):
    installed: bool = False
    running: bool = False
    version: str | None = Field(default=None, max_length=50)
    models: list[str] = Field(default_factory=list, max_length=500)
    loaded: list[LoadedModel] = Field(default_factory=list, max_length=50)


class RuntimeV2(_Lenient):
    ollama: OllamaRuntime = Field(default_factory=OllamaRuntime)


class HardwareProfileV2(_Lenient):
    schema_: Literal["hardware_profile.v2"] = Field(alias="schema")
    collected_at: str | None = Field(default=None, max_length=40)
    host: HostV2 = Field(default_factory=HostV2)
    cpu: CpuV2 = Field(default_factory=CpuV2)
    memory: MemoryV2 = Field(default_factory=MemoryV2)
    gpus: list[GpuV2] = Field(default_factory=list, max_length=64)
    npus: list[NpuV2] = Field(default_factory=list, max_length=16)
    disk: DiskV2 = Field(default_factory=DiskV2)
    runtime: RuntimeV2 = Field(default_factory=RuntimeV2)
    probes: dict[str, ProbeSummary] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list, max_length=50)

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    @field_validator("notes", mode="before")
    @classmethod
    def _short_notes(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [str(v)[:300] for v in value[:50]]
        return value


# --- owner overrides ----------------------------------------------------------


class HardwareOverrideIn(BaseModel):
    """One correction: change a detected device's memory, or add one the probes
    missed (`added=true`)."""

    model_config = ConfigDict(extra="forbid")

    device_key: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9:._\-]+$")
    memory_gb: float | None = Field(default=None, gt=0, le=4096)
    added: bool = False
    name: str | None = Field(default=None, max_length=200)
    vendor: Literal["nvidia", "amd", "intel", "apple", "qualcomm", "other"] | None = None
    backend: Backend | None = None
    memory_kind: MemoryKind | None = None
    note: str | None = Field(default=None, max_length=300)


class HardwareOverridesPut(BaseModel):
    """The node's complete override list (PUT replaces it)."""

    model_config = ConfigDict(extra="forbid")

    overrides: list[HardwareOverrideIn] = Field(default_factory=list, max_length=32)
    ram_gb: float | None = Field(default=None, gt=0, le=65536)


# --- the effective view --------------------------------------------------------


class DeviceOut(BaseModel):
    key: str
    vendor: str
    name: str
    backend: Backend
    memory_gb: float | None
    memory_state: ValueState
    detected_memory_gb: float | None
    memory_kind: MemoryKind
    unified: bool
    integrated: bool
    virtual: bool
    usable_by_ollama: bool | None
    reason: str | None
    compute: str | None
    confidence: Confidence
    source: str
    added_by_you: bool = False
    note: str | None = None


class NodeHardwareOut(BaseModel):
    node_id: str
    schema_version: Literal["v1", "v2"]
    collected_at: str | None
    host: HostV2
    cpu: CpuV2
    ram_gb: float | None
    ram_state: ValueState
    detected_ram_gb: float | None
    available_ram_gb: float | None
    memory: MemoryV2
    devices: list[DeviceOut]
    npus: list[NpuV2]
    disk: DiskV2
    runtime: RuntimeV2
    probes: dict[str, ProbeSummary]
    notes: list[str]
    overrides: list[HardwareOverrideIn]
