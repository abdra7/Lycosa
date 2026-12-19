"""Fit math against hand-computed cases (Sprint 17 Phase C)."""

import json
import uuid
from pathlib import Path

import pytest

from app.models.node import Node
from app.models.node_hardware import NodeHardwareOverride
from app.schemas.node import HardwareProfile
from app.services.hardware import effective_hardware
from app.services.llm_recommendation import load_catalog_v2
from app.services.model_fit import (
    GIB_PER_GB,
    estimate,
    kv_cache_gib,
    machine_from,
    os_reserve,
    overhead_gib,
)

FIXTURES = Path(__file__).parent / "fixtures" / "hw_v2"


def model(model_id: str):
    return next(m for m in load_catalog_v2().models if m.id == model_id)


def hardware(name: str, overrides=()):
    profile = HardwareProfile.model_validate(
        json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    )
    node = Node(name=name)
    node.id = uuid.uuid4()
    node.hardware_profile = profile.model_dump(by_alias=True)
    return effective_hardware(node, list(overrides))


def test_kv_cache_dense_model() -> None:
    # 32 layers × 8 KV heads × 128 dims × 2 (K,V) × 4096 tokens × 2 bytes = 512 MiB
    assert kv_cache_gib(model("llama3.1-8b"), 4096) == pytest.approx(0.5)


def test_kv_cache_sliding_window_and_global_layers() -> None:
    # Gemma 4 12B: 40 sliding layers (8×256, window 1024) + 8 global (1×512)
    sliding = 40 * 8 * 256 * 2 * 1024 * 2
    full = 8 * 1 * 512 * 2 * 8192 * 2
    assert kv_cache_gib(model("gemma4-12b"), 8192) == pytest.approx((sliding + full) / 2**30)


def test_kv_cache_hybrid_and_alternating_models() -> None:
    gpt_oss = 12 * 8 * 64 * 2 * 128 * 2 + 12 * 8 * 64 * 2 * 4096 * 2
    assert kv_cache_gib(model("gpt-oss-20b"), 4096) == pytest.approx(gpt_oss / 2**30)
    # Qwen3.5 9B: only 8 of 32 layers keep a full KV cache
    qwen = 8 * 4 * 256 * 2 * 32768 * 2
    assert kv_cache_gib(model("qwen3.5-9b"), 32768) == pytest.approx(qwen / 2**30)


def test_weights_overhead_and_range() -> None:
    m = model("llama3.1-8b")
    machine = machine_from(hardware("nvidia_igpu_windows"))
    fit = estimate(m, m.quants[0], machine, 4096)
    weights = 4.9 * GIB_PER_GB
    over = overhead_gib(4096)
    assert fit.weights_gib == pytest.approx(weights, abs=0.01)
    assert fit.low_gib == pytest.approx(weights + 0.5 + over * 0.5, abs=0.06)
    assert fit.high_gib == pytest.approx(weights * 1.05 + 0.5 + over * 1.5, abs=0.06)
    assert fit.verdict == "gpu" and fit.speed == "fast"
    assert fit.gpu_layers == fit.total_layers == 32
    assert "NVIDIA GeForce RTX 4070" in fit.why


def test_gpu_pool_never_sums_vendors_and_skips_the_igpu() -> None:
    machine = machine_from(hardware("two_vendors_linux"))
    assert machine.pool.backend == "cuda"
    assert machine.pool.usable_gib == pytest.approx(24 * 0.95 - 0.3)  # not 48
    win = machine_from(hardware("nvidia_igpu_windows"))
    assert win.pool.names == ["NVIDIA GeForce RTX 4070"]


def test_partial_offload_counts_layers() -> None:
    m = model("qwen2.5-coder-32b")
    machine = machine_from(hardware("nvidia_igpu_windows"))  # 12 GB card, 32 GB RAM
    fit = estimate(m, m.quants[0], machine, 4096)
    assert fit.verdict == "partial"
    per_layer = (fit.weights_gib + fit.kv_gib) / 64
    expected = int((machine.pool.usable_gib - fit.overhead_gib) / per_layer)
    assert abs(fit.gpu_layers - expected) <= 1
    assert fit.speed == "slow"  # well under 75 % of the layers on the GPU
    assert f"{fit.gpu_layers} of 64 layers" in fit.why


def test_moe_partial_offload_is_one_speed_class_faster() -> None:
    m = model("qwen3-coder-30b")
    fit = estimate(m, m.quants[0], machine_from(hardware("nvidia_igpu_windows")), 4096)
    assert fit.verdict == "partial" and fit.speed == "usable"
    assert "3.3B parameters are active" in fit.why


def test_cpu_only_and_too_big() -> None:
    machine = machine_from(hardware("cpu_only_linux"))  # 16 GB RAM, AVX2
    assert machine.pool is None
    assert machine.ram_usable_gib == pytest.approx(16 - os_reserve(16))
    small = model("llama3.2-3b")
    fit = estimate(small, small.quants[0], machine, 4096)
    assert fit.verdict == "cpu" and fit.speed == "usable"
    big = model("llama3.3-70b")
    fit = estimate(big, big.quants[0], machine, 4096)
    assert fit.verdict == "no" and fit.speed is None
    assert "needs about" in fit.why.lower()


def test_apple_unified_memory_uses_the_metal_limit() -> None:
    machine = machine_from(hardware("apple_m3_max"))
    assert machine.pool.backend == "metal" and machine.pool.unified
    assert machine.pool.usable_gib == pytest.approx(47.5)
    m = model("llama3.3-70b")
    fit = estimate(m, m.quants[0], machine, 4096)
    assert fit.verdict == "gpu"  # 43 GB fits the 48 GB Metal working set
    q8 = estimate(m, m.quants[1], machine, 4096)  # 75 GB
    assert q8.verdict == "no"
    assert machine.confidence == "medium"  # the working set is estimated


def test_big_apu_runs_large_models_at_usable_speed() -> None:
    machine = machine_from(hardware("strix_halo_windows"))
    m = model("gemma4-31b")
    fit = estimate(m, m.quants[0], machine, 4096)
    assert fit.verdict == "gpu" and fit.speed == "usable"
    assert any("Vulkan" in w for w in fit.warnings)


def test_disk_and_memory_pressure_warnings() -> None:
    low = machine_from(hardware("low_disk"))
    m = model("llama3.1-8b")
    fit = estimate(m, m.quants[0], low, 4096)
    assert fit.disk_ok is False
    assert any("disk space" in w for w in fit.warnings)
    tight = machine_from(hardware("memory_pressure"))
    fit = estimate(m, m.quants[0], tight, 4096)
    assert fit.verdict == "cpu"
    assert any("free right now" in w for w in fit.warnings)


def test_context_is_capped_at_the_model_maximum() -> None:
    m = model("phi4-14b")  # 16K context
    fit = estimate(m, m.quants[0], machine_from(hardware("two_vendors_linux")), 131072)
    assert fit.context == 16384
    assert any("supports up to" in w for w in fit.warnings)


def test_unknown_gpu_memory_is_not_counted_until_the_owner_sets_it() -> None:
    hw = hardware("unknown_gpu_linux")
    machine = machine_from(hw)
    assert machine.pool is None
    assert hw.devices[0].memory_state == "unknown"
    hw.devices[0].usable_by_ollama = True  # e.g. a new Intel Arc whose VRAM can't be read
    assert any("memory unknown" in n for n in machine_from(hw).notes)
    key = hw.devices[0].key
    # the device is not usable by Ollama (unknown vendor), so add the card as the owner knows it
    hw = hardware(
        "unknown_gpu_linux",
        [
            NodeHardwareOverride(
                device_key="user:card", memory_gb=16, added=True, backend="vulkan", name="MTT S80"
            ),
            NodeHardwareOverride(device_key=key, memory_gb=16),
        ],
    )
    machine = machine_from(hw)
    assert machine.pool.names == ["MTT S80"]
    assert machine.uses_your_settings is True
    assert machine.confidence == "medium"


def test_shared_gpu_memory_warns_when_ram_is_busy() -> None:
    # live test, 2026-12-19: an i7 laptop's Intel iGPU shares its RAM, and only
    # 6.2 GB of 15.7 GB was free while an 8B model needed up to 6.2 GB
    hw = hardware("nvidia_igpu_windows")
    hw.devices = [d for d in hw.devices if d.vendor == "intel"]
    hw.available_ram_gb = 4.0
    m = model("llama3.1-8b")
    fit = estimate(m, m.quants[0], machine_from(hw), 4096)
    assert fit.verdict == "gpu"
    assert any("free right now" in w for w in fit.warnings)
