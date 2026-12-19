"""Hardware profile collection: what this machine is, in the controller's schema.

The v1 fields are kept exactly as older controllers expect them. The full
picture from the probes (every GPU, unified memory, NPUs, confidence, the
model store's free space, what Ollama actually uses) travels alongside as the
additive `v2` key, which older controllers ignore.
"""

from __future__ import annotations

import platform
import shutil
from typing import Any

from lycosa_agent.probes import HostEnv, collect_v2

_GB = 1024**3


def v1_from_v2(v2: dict[str, Any], env: HostEnv) -> dict[str, Any]:
    cpu = v2.get("cpu") or {}
    memory = v2.get("memory") or {}
    disk = v2.get("disk") or {}
    ollama = (v2.get("runtime") or {}).get("ollama") or {}
    # v1 `gpus` only lists dedicated GPU memory Ollama can use: shared/unified
    # memory or an unknown size would mislead the v1 scheduler and recommender
    gpus = [
        {"model": d.get("name") or "GPU", "vram_gb": d["memory_gb"]}
        for d in v2.get("gpus") or []
        if d.get("usable_by_ollama")
        and not d.get("unified")
        and d.get("memory_kind") == "dedicated"
        and (d.get("memory_gb") or 0) > 0
    ]
    storage = disk.get("total_gb")
    if not storage:
        try:
            storage = round(shutil.disk_usage("/").total / _GB, 1)
        except OSError:
            storage = 1.0
    runtimes = []
    if ollama.get("installed"):
        runtimes.append(
            {"name": "ollama", "version": ollama.get("version"), "models": ollama.get("models", [])}
        )
    return {
        "cpu_model": cpu.get("model") or platform.machine() or "unknown",
        "cpu_cores": cpu.get("logical_cores") or 1,
        "ram_gb": memory.get("total_gb") or 1.0,
        "gpus": gpus,
        "storage_gb": storage,
        "os": {
            "name": env.system or platform.system(),
            "version": (env.release or "")[:50] or None,
            "arch": (env.machine or "")[:20] or None,
        },
        "runtimes": runtimes,
    }


def collect_profile(
    ollama_url: str = "http://localhost:11434",
    *,
    refresh: bool = False,
    env: HostEnv | None = None,
) -> dict[str, Any]:
    """Snapshot this machine as a controller-schema hardware profile (v1 + v2)."""
    host = env or HostEnv()
    v2 = collect_v2(ollama_url, refresh=refresh, env=env)
    profile = v1_from_v2(v2, host)
    profile["v2"] = v2
    return profile
