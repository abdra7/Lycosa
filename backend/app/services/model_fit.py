"""Will this model run on this machine, and how? (Sprint 17 Phase C)

    memory = weights (the file) + KV cache + runtime overhead
    KV cache = Σ groups: layers × KV heads × head dim × 2 (K and V)
                         × tokens (context, or the sliding window) × 2 bytes (f16)

The machine's GPU memory comes only from devices on one backend Ollama can
split a model across (never summed across backends). Results are ranges with
a confidence level, a speed class (fast / usable / slow, never tokens per
second) and a plain explanation. Values the owner set are labelled.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

from app.schemas.hardware import DeviceOut, NodeHardwareOut
from app.schemas.model_catalog import CatalogModel, Quant

Verdict = Literal["gpu", "partial", "cpu", "no"]
Speed = Literal["fast", "usable", "slow"]

GIB_PER_GB = 1e9 / 2**30  # Ollama lists sizes in decimal GB
KV_BYTES = 2  # f16 cache, Ollama's default
DISK_MARGIN_GIB = 1.0
MULTI_GPU_OVERHEAD_GIB = 0.3
VERDICT_RANK = {"gpu": 0, "partial": 1, "cpu": 2, "no": 3}
SPEED_RANK = {"fast": 0, "usable": 1, "slow": 2}
STRONG_BACKENDS = ("cuda", "rocm", "metal")


@dataclass
class GpuPool:
    backend: str
    devices: list[DeviceOut]
    usable_gib: float
    unified: bool  # comes out of system RAM (Apple, APUs, iGPUs)
    integrated: bool
    uses_your_settings: bool

    @property
    def names(self) -> list[str]:
        return [d.name for d in self.devices]


@dataclass
class Machine:
    """The parts of a node's effective hardware the estimate uses."""

    ram_gib: float
    ram_usable_gib: float
    available_gib: float | None
    pool: GpuPool | None
    disk_free_gib: float | None
    simd: str
    confidence: Literal["high", "medium", "low"]
    uses_your_settings: bool
    notes: list[str] = field(default_factory=list)


def _device_usable(device: DeviceOut) -> float:
    memory = device.memory_gb or 0.0
    if device.memory_kind == "dedicated" and not device.unified:
        return max(memory * 0.95 - 0.3, 0.0)  # display, driver and fragmentation
    if device.memory_kind == "shared":
        return max(memory * 0.8, 0.0)  # Windows' iGPU share is an upper bound
    return max(memory - 0.5, 0.0)  # unified: the Metal limit already leaves room


def os_reserve(ram_gib: float) -> float:
    return max(2.0, ram_gib * 0.15)


def machine_from(hw: NodeHardwareOut) -> Machine:
    notes: list[str] = []
    usable = [
        d
        for d in hw.devices
        if d.usable_by_ollama and not d.virtual and d.memory_gb and d.memory_gb > 0
    ]
    unknown = [
        d
        for d in hw.devices
        if d.usable_by_ollama is not False and not d.virtual and not d.memory_gb
    ]
    for device in unknown:
        notes.append(f"{device.name}: memory unknown, so it isn't counted. Set it with Edit.")
    pools: list[GpuPool] = []
    for backend in sorted({d.backend for d in usable}):
        members = [d for d in usable if d.backend == backend]
        # an iGPU never joins a pool with a dedicated card of the same backend
        dedicated = [d for d in members if not d.integrated]
        group = dedicated or members[:1]
        total = sum(_device_usable(d) for d in group)
        total -= MULTI_GPU_OVERHEAD_GIB * (len(group) - 1)
        pools.append(
            GpuPool(
                backend=backend,
                devices=group,
                usable_gib=round(max(total, 0.0), 2),
                unified=any(d.unified for d in group),
                integrated=all(d.integrated for d in group),
                uses_your_settings=any(d.memory_state == "set_by_you" for d in group),
            )
        )
    pool = max(
        pools,
        key=lambda p: (not p.integrated, p.backend in STRONG_BACKENDS, p.usable_gib),
        default=None,
    )
    if pool and pool.integrated and pool.backend == "vulkan":
        notes.append(f"{pool.names[0]} is integrated: Ollama may use it through Vulkan.")

    ram = hw.ram_gb or 0.0
    states = [hw.ram_state] + ([d.memory_state for d in pool.devices] if pool else [])
    if "unknown" in states or not ram:
        confidence: Literal["high", "medium", "low"] = "low"
    elif all(s == "detected" for s in states):
        confidence = "high"
    else:
        confidence = "medium"
    disk = hw.disk.free_gb if hw.disk else None
    return Machine(
        ram_gib=ram,
        ram_usable_gib=round(max(ram - os_reserve(ram), 0.0), 2),
        available_gib=hw.available_ram_gb,
        pool=pool,
        disk_free_gib=disk,
        simd=hw.cpu.simd if hw.cpu else "none",
        confidence=confidence,
        uses_your_settings=hw.ram_state == "set_by_you" or bool(pool and pool.uses_your_settings),
        notes=notes,
    )


def fit_of_file(size_bytes: int, machine: Machine) -> Verdict | None:
    """A rough verdict for a model the catalog doesn't know, from the size of its
    file alone. None when this computer's memory isn't known."""
    if machine.confidence == "low" and not machine.ram_gib:
        return None
    needs = size_bytes / 2**30 * 1.1 + 1.0  # context and runtime on top of the weights
    pool = machine.pool
    if pool and needs <= pool.usable_gib:
        return "gpu"
    beside = 0.0 if pool is None or pool.unified else pool.usable_gib
    if needs <= machine.ram_usable_gib:
        return "partial" if beside > 1.0 else "cpu"
    return "partial" if beside > 1.0 and needs <= machine.ram_usable_gib + beside else "no"


# --- the estimate ---------------------------------------------------------------


def kv_cache_gib(model: CatalogModel, context: int) -> float:
    total = 0
    for group in model.architecture.attention:
        tokens = min(context, group.window) if group.window else context
        total += group.layers * group.kv_heads * group.head_dim * 2 * tokens * KV_BYTES
    return total / 2**30


def overhead_gib(context: int) -> float:
    """Runtime + compute buffers; grows with the context's batch buffers."""
    return 0.5 + 0.02 * context / 1024


@dataclass
class Fit:
    quant: Quant
    context: int
    weights_gib: float
    kv_gib: float
    overhead_gib: float
    low_gib: float
    high_gib: float
    verdict: Verdict
    speed: Speed | None
    gpu_layers: int
    total_layers: int
    disk_ok: bool | None
    headroom_gib: float
    why: str
    warnings: list[str]


def _fmt(value: float) -> str:
    return f"{value:.1f}"


def _speed_up(speed: Speed) -> Speed:
    return "fast" if speed == "usable" else "usable" if speed == "slow" else speed


def estimate(model: CatalogModel, quant: Quant, machine: Machine, context: int) -> Fit:
    ctx = min(context, model.architecture.max_context)
    warnings: list[str] = []
    if context > model.architecture.max_context:
        warnings.append(f"{model.name} supports up to {model.architecture.max_context:,} tokens")
    weights = quant.size_gb * GIB_PER_GB
    kv = kv_cache_gib(model, ctx)
    over = overhead_gib(ctx)
    mid = weights + kv + over
    low = weights + kv + over * 0.5
    high = weights * 1.05 + kv + over * 1.5
    layers = model.architecture.layers
    pool = machine.pool
    ram_usable = machine.ram_usable_gib
    active = model.active_params_b or model.params_b
    moe = model.active_params_b is not None and model.active_params_b < model.params_b / 2

    verdict: Verdict = "no"
    speed: Speed | None = None
    gpu_layers = 0
    headroom = 0.0
    where = ""
    if (
        pool
        and high <= pool.usable_gib
        and (not pool.unified or high <= ram_usable + 0.01 or pool.backend == "metal")
    ):
        verdict, gpu_layers, headroom = "gpu", layers, pool.usable_gib - high
        where = f"fits in {pool.names[0]}" + (
            f" (+{len(pool.devices) - 1} more)" if len(pool.devices) > 1 else ""
        )
        if pool.backend == "metal":
            speed = "fast" if weights <= 24 else "usable"
        elif pool.integrated:
            # big-memory APUs (Strix Halo, Jetson) have far more bandwidth than a laptop iGPU
            limit = 24 if pool.usable_gib >= 32 else 6
            speed = "usable" if weights <= limit else "slow"
            if moe:
                speed = _speed_up(speed) if speed == "slow" else speed
        else:
            speed = "fast"
    else:
        per_layer = (weights + kv) / layers
        if pool and pool.usable_gib > over + per_layer:
            fit_layers = min(layers - 1, math.floor((pool.usable_gib - over) / per_layer))
            on_gpu = fit_layers * per_layer
            rest = high - on_gpu
            room = ram_usable - (high if pool.unified else rest)
            if fit_layers >= 1 and room >= 0:
                verdict, gpu_layers, headroom = "partial", fit_layers, room
                share = fit_layers / layers
                speed = "usable" if share >= 0.75 and not pool.integrated else "slow"
                if moe:
                    speed = _speed_up(speed)
                where = (
                    f"{fit_layers} of {layers} layers on {pool.names[0]}, the rest in system RAM"
                )
        if verdict == "no" and high <= ram_usable:
            verdict, headroom = "cpu", ram_usable - high
            good_simd = machine.simd in ("avx2", "avx512", "neon", "sve")
            speed = "usable" if active <= 5 and good_simd else "slow"
            where = "runs on the CPU in system RAM"
    if verdict == "no":
        biggest = max(pool.usable_gib if pool else 0.0, ram_usable)
        where = f"needs about {_fmt(mid)} GB; this computer has about {_fmt(biggest)} GB to spare"

    disk_ok = None
    if machine.disk_free_gib is not None:
        disk_ok = machine.disk_free_gib >= weights + DISK_MARGIN_GIB
        if not disk_ok:
            warnings.append(
                f"not enough free disk space: needs {_fmt(weights)} GB, "
                f"{_fmt(machine.disk_free_gib)} GB free where Ollama stores models"
            )
    if (
        verdict == "gpu"
        and pool is not None
        and pool.unified
        and machine.available_gib is not None
        and machine.available_gib < high
    ):  # unified/shared memory comes out of the RAM that is free right now
        warnings.append(
            f"only {_fmt(machine.available_gib)} GB of RAM is free right now; "
            "close other apps first"
        )
    if verdict in ("partial", "cpu") and machine.available_gib is not None:
        needed_ram = high - (gpu_layers / layers) * (weights + kv) if verdict == "partial" else high
        if machine.available_gib < needed_ram:
            warnings.append(
                f"only {_fmt(machine.available_gib)} GB of RAM is free right now; "
                "close other apps first"
            )
    if pool and pool.integrated and pool.backend == "vulkan" and verdict in ("gpu", "partial"):
        warnings.append("uses an integrated GPU through Vulkan, which can be unstable")

    where = where[:1].upper() + where[1:]
    why = (
        f"{where}. Needs {_fmt(low)}–{_fmt(high)} GB at {ctx:,} tokens of context "
        f"({_fmt(weights)} GB weights + {_fmt(kv)} GB KV cache + {_fmt(over)} GB runtime)."
    )
    if moe and verdict != "no":
        why += f" Only {model.active_params_b:g}B parameters are active per token."
    return Fit(
        quant=quant,
        context=ctx,
        weights_gib=round(weights, 2),
        kv_gib=round(kv, 2),
        overhead_gib=round(over, 2),
        low_gib=round(low, 1),
        high_gib=round(high, 1),
        verdict=verdict,
        speed=speed,
        gpu_layers=gpu_layers,
        total_layers=layers,
        disk_ok=disk_ok,
        headroom_gib=round(headroom, 2),
        why=why,
        warnings=warnings,
    )
