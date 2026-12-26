"""Detected hardware + the owner's corrections = the effective machine
(Sprint 17 Phase B).

Detected values come from the agent's hardware_profile.v2, or from the v1
fields when an older agent sent no v2. Overrides replace a device's memory,
add a device the probes missed, or correct system RAM; everything they touch
is labelled "set_by_you" so no estimate passes a user value off as detected.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.node import Node
from app.models.node_hardware import RAM_OVERRIDE_KEY, NodeHardwareOverride
from app.schemas.hardware import (
    CpuV2,
    DeviceOut,
    DiskV2,
    GpuV2,
    HardwareOverrideIn,
    HardwareOverridesPut,
    HardwareProfileV2,
    HostV2,
    MemoryV2,
    NodeHardwareOut,
    OllamaRuntime,
    ProbeSummary,
    RuntimeV2,
    ValueState,
)
from app.services.model_fit import Machine, machine_from


def detected_v2(profile: dict[str, Any] | None) -> HardwareProfileV2 | None:
    raw = (profile or {}).get("v2")
    if not isinstance(raw, dict):
        return None
    try:
        return HardwareProfileV2.model_validate(raw)
    except ValidationError:
        return None


def _v1_backend(name: str) -> str:
    lower = name.lower()
    if "nvidia" in lower or "geforce" in lower or "rtx" in lower or "quadro" in lower:
        return "cuda"
    if "apple" in lower:
        return "metal"
    return "vulkan"


def v2_from_v1(profile: dict[str, Any]) -> HardwareProfileV2:
    """An older agent's v1 profile, shown in the v2 shape with lower confidence."""
    os_info = profile.get("os") or {}
    gpus = []
    for index, gpu in enumerate(profile.get("gpus") or []):
        name = str(gpu.get("model") or "GPU")
        for copy in range(int(gpu.get("count") or 1)):
            gpus.append(
                GpuV2(
                    key=f"v1:{index}:{copy}",
                    vendor="nvidia" if _v1_backend(name) == "cuda" else "other",
                    name=name,
                    backend=_v1_backend(name),
                    memory_gb=gpu.get("vram_gb"),
                    usable_by_ollama=True,
                    confidence="medium",
                    source="reported by an older agent (v1)",
                )
            )
    ollama = next(
        (r for r in profile.get("runtimes") or [] if str(r.get("name", "")).lower() == "ollama"),
        None,
    )
    return HardwareProfileV2.model_validate(
        {
            "schema": "hardware_profile.v2",
            "host": HostV2(os=os_info.get("name"), arch=os_info.get("arch")),
            "cpu": CpuV2(model=profile.get("cpu_model"), logical_cores=profile.get("cpu_cores")),
            "memory": MemoryV2(total_gb=profile.get("ram_gb")),
            "gpus": gpus,
            "disk": DiskV2(total_gb=profile.get("storage_gb")),
            "runtime": RuntimeV2(
                ollama=OllamaRuntime(
                    installed=ollama is not None,
                    running=ollama is not None,
                    version=(ollama or {}).get("version"),
                    models=(ollama or {}).get("models") or [],
                )
            ),
            "probes": {
                "gpus": ProbeSummary(confidence="medium", source="v1 profile (NVIDIA only)"),
            },
            "notes": ["This computer's agent is older; update it for full hardware detection."],
        }
    )


def _state(value: float | None, confidence: str) -> ValueState:
    if value is None:
        return "unknown"
    return "detected" if confidence == "high" else "estimated"


def effective_hardware(node: Node, overrides: list[NodeHardwareOverride]) -> NodeHardwareOut:
    profile = node.hardware_profile or {}
    v2 = detected_v2(profile)
    schema_version = "v2"
    if v2 is None:
        v2 = v2_from_v1(profile)
        schema_version = "v1"
    by_key = {o.device_key: o for o in overrides}

    devices: list[DeviceOut] = []
    for gpu in v2.gpus:
        override = by_key.get(gpu.key)
        memory, state = gpu.memory_gb, _state(gpu.memory_gb, gpu.confidence)
        note = None
        if override and override.memory_gb:
            memory, state, note = override.memory_gb, "set_by_you", override.note
        devices.append(
            DeviceOut(
                key=gpu.key,
                vendor=gpu.vendor,
                name=gpu.name or "GPU",
                backend=gpu.backend,
                memory_gb=memory,
                memory_state=state,
                detected_memory_gb=gpu.memory_gb,
                memory_kind=gpu.memory_kind,
                unified=gpu.unified,
                integrated=gpu.integrated,
                virtual=gpu.virtual,
                usable_by_ollama=gpu.usable_by_ollama,
                reason=gpu.reason,
                compute=gpu.compute,
                confidence=gpu.confidence,
                source=gpu.source,
                note=note,
            )
        )
    detected_keys = {g.key for g in v2.gpus}
    for override in overrides:
        if not override.added or override.device_key in detected_keys:
            continue
        backend = override.backend or "vulkan"
        devices.append(
            DeviceOut(
                key=override.device_key,
                vendor=override.vendor or "other",
                name=override.name or "GPU (added by you)",
                backend=backend,
                memory_gb=override.memory_gb,
                memory_state="set_by_you",
                detected_memory_gb=None,
                memory_kind=override.memory_kind or "dedicated",
                unified=(override.memory_kind or "dedicated") != "dedicated",
                integrated=False,
                virtual=False,
                usable_by_ollama=backend != "none",
                reason="added by you; Lycosa could not detect it",
                compute=None,
                confidence="low",
                source="set by you",
                added_by_you=True,
                note=override.note,
            )
        )

    ram_override = by_key.get(RAM_OVERRIDE_KEY)
    detected_ram = v2.memory.total_gb
    mem_conf = v2.probes.get("memory", ProbeSummary(confidence="medium")).confidence
    ram: float | None
    ram_state: ValueState
    if ram_override and ram_override.memory_gb:
        ram, ram_state = ram_override.memory_gb, "set_by_you"
    else:
        ram, ram_state = detected_ram, _state(detected_ram, mem_conf)

    return NodeHardwareOut(
        node_id=str(node.id),
        schema_version=schema_version,
        collected_at=v2.collected_at,
        host=v2.host,
        cpu=v2.cpu,
        ram_gb=ram,
        ram_state=ram_state,
        detected_ram_gb=detected_ram,
        available_ram_gb=v2.memory.available_gb,
        memory=v2.memory,
        devices=devices,
        npus=v2.npus,
        disk=v2.disk,
        runtime=v2.runtime,
        probes=v2.probes,
        notes=v2.notes,
        overrides=[_override_out(o) for o in overrides],
    )


def _override_out(o: NodeHardwareOverride) -> HardwareOverrideIn:
    return HardwareOverrideIn(
        device_key=o.device_key,
        memory_gb=o.memory_gb,
        added=bool(o.added),
        name=o.name,
        vendor=o.vendor,
        backend=o.backend,
        memory_kind=o.memory_kind,
        note=o.note,
    )


async def list_overrides(db: AsyncSession, node_id: uuid.UUID) -> list[NodeHardwareOverride]:
    rows = await db.execute(
        select(NodeHardwareOverride)
        .where(NodeHardwareOverride.node_id == node_id)
        .order_by(NodeHardwareOverride.device_key)
    )
    return list(rows.scalars())


async def machine_of(db: AsyncSession, node: Node) -> Machine:
    """What the estimates use of this computer, with the owner's corrections."""
    return machine_from(effective_hardware(node, await list_overrides(db, node.id)))


async def replace_overrides(
    db: AsyncSession,
    node_id: uuid.UUID,
    body: HardwareOverridesPut,
    user_id: uuid.UUID | None,
) -> list[NodeHardwareOverride]:
    """PUT semantics: the body is the node's whole override list."""
    await db.execute(delete(NodeHardwareOverride).where(NodeHardwareOverride.node_id == node_id))
    rows = []
    for item in body.overrides:
        if item.device_key == RAM_OVERRIDE_KEY:
            raise ValueError("'ram' is reserved; use ram_gb")
        if item.memory_gb is None and not item.added:
            continue  # nothing to correct
        if item.added and item.memory_gb is None:
            raise ValueError(f"an added device needs its memory ({item.device_key})")
        rows.append(
            NodeHardwareOverride(
                node_id=node_id,
                device_key=item.device_key,
                memory_gb=item.memory_gb,
                added=item.added,
                name=item.name,
                vendor=item.vendor,
                backend=item.backend,
                memory_kind=item.memory_kind,
                note=item.note,
                updated_by_user_id=user_id,
            )
        )
    if len({r.device_key for r in rows}) != len(rows):
        raise ValueError("each device may appear once")
    if body.ram_gb is not None:
        rows.append(
            NodeHardwareOverride(
                node_id=node_id,
                device_key=RAM_OVERRIDE_KEY,
                memory_gb=body.ram_gb,
                added=False,
                updated_by_user_id=user_id,
            )
        )
    db.add_all(rows)
    await db.flush()
    return rows
