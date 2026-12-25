"""Execution adapter registration; the executor only uses the common contract."""

from typing import Any

from lycosa_agent.runtimes.anthropic import AnthropicAdapter
from lycosa_agent.runtimes.local import LocalModels


def provider_registry(local_adapter) -> dict:
    return {"ollama": local_adapter, "anthropic": AnthropicAdapter()}


async def with_model_details(profile: dict[str, Any], adapter) -> dict[str, Any]:
    """The hardware profile with the model programs as they are now: the
    profile is cached for 10 minutes and knows only Ollama's names."""
    local = LocalModels.of(adapter)
    await local.refresh()
    now = local.runtimes()
    names = {r["name"] for r in now}
    stopped = {s.id: {"state": s.state, "message": s.message} for s in local.servers}
    others = [  # installed but closed: keep what the probe said about it
        {**r, **stopped.get(r.get("name"), {})}
        for r in profile.get("runtimes", [])
        if r.get("name") not in names and local.limit.program(str(r.get("name")))
    ]
    profile = {**profile, "runtimes": [*now, *others]}
    return _without_kept_models(profile, local) if local.limit else profile


def _without_kept_models(profile: dict[str, Any], local: LocalModels) -> dict[str, Any]:
    """The hardware probe asks Ollama itself, so it knows models that this
    computer's owner keeps from Lycosa."""

    def allowed(names: Any) -> list[Any]:
        name = lambda m: str(m.get("name")) if isinstance(m, dict) else str(m)  # noqa: E731
        return [m for m in names or [] if local.allows("ollama", name(m))]

    runtimes = [
        {**r, "models": allowed(r.get("models"))} if r.get("name") == "ollama" else r
        for r in profile["runtimes"]
    ]
    v2 = profile.get("v2")
    ollama = (v2.get("runtime") or {}).get("ollama") if isinstance(v2, dict) else None
    if not isinstance(ollama, dict):
        return {**profile, "runtimes": runtimes}
    ollama = {
        **ollama,
        "models": allowed(ollama.get("models")),
        "loaded": allowed(ollama.get("loaded")),
    }
    v2 = {**v2, "runtime": {**v2["runtime"], "ollama": ollama}}
    return {**profile, "runtimes": runtimes, "v2": v2}
