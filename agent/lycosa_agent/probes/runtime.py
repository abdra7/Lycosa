"""Runtime truth: ask Ollama what it is and what it actually uses (/api/ps
reports how much of each loaded model sits in VRAM)."""

from __future__ import annotations

from lycosa_agent.probes.base import ProbeResult, gb
from lycosa_agent.probes.env import HostEnv


def probe_runtime(env: HostEnv, ollama_url: str) -> ProbeResult:
    base = ollama_url.rstrip("/")
    tags = env.http_json(f"{base}/api/tags")
    if not isinstance(tags, dict):
        installed = env.which("ollama")
        return ProbeResult(
            value={
                "ollama": {
                    "installed": installed,
                    "running": False,
                    "version": None,
                    "models": [],
                    "loaded": [],
                }
            },
            confidence="medium",
            source="ollama on PATH" if installed else "not found",
        )
    version = env.http_json(f"{base}/api/version")
    ps = env.http_json(f"{base}/api/ps")
    models = [
        str(m.get("name")) for m in tags.get("models", []) if isinstance(m, dict) and m.get("name")
    ]
    loaded = []
    for m in (ps or {}).get("models", []) if isinstance(ps, dict) else []:
        if not isinstance(m, dict):
            continue
        size, vram = m.get("size"), m.get("size_vram")
        loaded.append(
            {
                "name": str(m.get("name", "")),
                "size_gb": gb(size),
                "vram_gb": gb(vram) or 0.0,
                "on_gpu": bool(vram),
            }
        )
    return ProbeResult(
        value={
            "ollama": {
                "installed": True,
                "running": True,
                "version": version.get("version") if isinstance(version, dict) else None,
                "models": models,
                "loaded": loaded,
            }
        },
        confidence="high",
        source=f"{base}/api/tags + /api/ps",
    )
