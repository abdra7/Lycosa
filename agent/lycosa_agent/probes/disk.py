"""Free disk space where Ollama keeps its models (OLLAMA_MODELS, else Ollama's
default folder for this OS), not the size of the system drive."""

from __future__ import annotations

from lycosa_agent.probes.base import ProbeResult, gb
from lycosa_agent.probes.env import HostEnv


def _join(env: HostEnv, *parts: str) -> str:
    sep = "\\" if env.system == "Windows" else "/"
    return sep.join(p.rstrip("\\/") for p in parts)


def model_store_candidates(env: HostEnv) -> list[tuple[str, str]]:
    """(path, why) in the order Ollama itself would use them."""
    configured = env.environ.get("OLLAMA_MODELS")
    if configured:
        return [(configured, "OLLAMA_MODELS")]
    home = env.environ.get("USERPROFILE") if env.system == "Windows" else None
    home = home or env.home
    candidates = [(_join(env, home, ".ollama", "models"), "Ollama default")]
    if env.system == "Linux":  # the Linux installer runs Ollama as its own user
        candidates.append(("/usr/share/ollama/.ollama/models", "Ollama service default"))
    return candidates


def _parent(env: HostEnv, path: str) -> str | None:
    sep = "\\" if env.system == "Windows" else "/"
    head = path.rstrip(sep).rsplit(sep, 1)[0]
    if not head or head == path:
        return None
    if env.system == "Windows" and len(head) == 2 and head[1] == ":":
        head += "\\"
    return head


def probe_disk(env: HostEnv) -> ProbeResult:
    candidates = model_store_candidates(env)
    existing = [(p, why) for p, why in candidates if env.exists(p)]
    path, why = (existing or candidates)[0]
    probe_path: str | None = path
    usage = None
    while probe_path:  # the folder may not exist yet: measure the volume it will be on
        usage = env.disk_usage(probe_path)
        if usage:
            break
        probe_path = _parent(env, probe_path)
    if not usage:
        return ProbeResult(
            value={"path": path, "free_gb": None, "total_gb": None, "exists": False},
            confidence="low",
            source=why,
            error="could not measure free space",
        )
    return ProbeResult(
        value={
            "path": path,
            "free_gb": gb(usage["free"]) or 0.0,
            "total_gb": gb(usage["total"]),
            "exists": bool(existing),
        },
        confidence="high" if existing else "medium",
        source=why,
    )
