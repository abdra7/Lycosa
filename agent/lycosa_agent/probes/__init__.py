"""Smart hardware detection (Sprint 17 Phase B).

Each probe returns a ProbeResult {value, confidence, source, error}. collect_v2
assembles them into the additive `hardware_profile.v2` document the controller
stores next to the v1 fields. Results are cached for 10 minutes and refreshed
on request; nothing polls.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from typing import Any

from lycosa_agent.probes.base import ProbeResult
from lycosa_agent.probes.cpu import probe_cpu
from lycosa_agent.probes.disk import probe_disk
from lycosa_agent.probes.env import FixtureEnv, HostEnv
from lycosa_agent.probes.gpu import probe_gpus
from lycosa_agent.probes.memory import probe_memory, virtualization
from lycosa_agent.probes.npu import probe_npus
from lycosa_agent.probes.runtime import probe_runtime

SCHEMA = "hardware_profile.v2"
CACHE_TTL_SECONDS = 600

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()


def collect_v2_uncached(env: HostEnv, ollama_url: str) -> dict[str, Any]:
    memory = probe_memory(env)
    total_ram = (memory.value or {}).get("total_gb")
    probes: dict[str, ProbeResult] = {
        "cpu": probe_cpu(env),
        "memory": memory,
        "gpus": probe_gpus(env, total_ram),
        "npus": probe_npus(env),
        "disk": probe_disk(env),
        "runtime": probe_runtime(env, ollama_url),
    }
    notes = [note for result in probes.values() for note in result.notes]
    virt = virtualization(env)
    if virt == "wsl":
        notes.append("running inside WSL")
    elif virt == "container":
        notes.append("running inside a container")
    elif virt == "vm":
        notes.append("running inside a virtual machine (GPU only with passthrough)")
    return {
        "schema": SCHEMA,
        "collected_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "host": {
            "os": env.system,
            "os_version": env.release,
            "arch": probes["cpu"].value.get("arch")
            if isinstance(probes["cpu"].value, dict)
            else None,
            "virtualization": virt,
        },
        "cpu": probes["cpu"].value,
        "memory": probes["memory"].value,
        "gpus": probes["gpus"].value,
        "npus": probes["npus"].value,
        "disk": probes["disk"].value,
        "runtime": probes["runtime"].value,
        "probes": {name: result.summary() for name, result in probes.items()},
        "notes": notes,
    }


def collect_v2(
    ollama_url: str = "http://localhost:11434",
    *,
    refresh: bool = False,
    env: HostEnv | None = None,
) -> dict[str, Any]:
    """The v2 profile, from a 10-minute cache unless `refresh` is set."""
    if env is not None:
        return collect_v2_uncached(env, ollama_url)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(ollama_url)
        if hit and not refresh and now - hit[0] < CACHE_TTL_SECONDS:
            return hit[1]
    profile = collect_v2_uncached(HostEnv(), ollama_url)
    with _lock:
        _cache[ollama_url] = (time.monotonic(), profile)
    return profile


__all__ = ["SCHEMA", "FixtureEnv", "HostEnv", "ProbeResult", "collect_v2", "collect_v2_uncached"]
