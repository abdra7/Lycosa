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
        if r.get("name") not in names
    ]
    return {**profile, "runtimes": [*now, *others]}
