"""Execution adapter registration; the executor only uses the common contract."""

from typing import Any

import httpx

from lycosa_agent.runtimes.anthropic import AnthropicAdapter


def provider_registry(local_adapter) -> dict:
    return {"ollama": local_adapter, "anthropic": AnthropicAdapter()}


async def with_model_details(profile: dict[str, Any], adapter) -> dict[str, Any]:
    """The hardware profile with the models as they are now: the profile is
    cached for 10 minutes and knows only names."""
    try:
        described = await adapter.describe()
    except (httpx.HTTPError, OSError):
        return profile  # not running: keep what the probe said about it
    others = [r for r in profile.get("runtimes", []) if r.get("name") != described["name"]]
    return {**profile, "runtimes": [described, *others]}
