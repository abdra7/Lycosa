"""Opt-in real smoke tests against providers' free tiers (Sprint 17 Phase D).

Skipped unless you set, for each provider to try:

    LYCOSA_SMOKE_<ID>_KEY=<your key>          e.g. LYCOSA_SMOKE_GROQ_KEY
    LYCOSA_SMOKE_<ID>_MODEL=<model id>        optional; else the first listed

Run: pytest tests/test_provider_smoke.py -rs

These contact the real provider with your key and spend from its free tier.
They are never run in CI and never count as mocked evidence. The key is
read from the environment only and is never printed.
"""

import os

import pytest

from app.llm import catalog
from app.llm.http import Connection
from app.llm.netpolicy import PUBLIC_ONLY
from app.llm.types import LLMRequest, Message

FREE_TIER_CANDIDATES = ("groq", "nvidia", "cerebras", "openrouter", "huggingface", "gemini")


def _env(provider: str, what: str) -> str | None:
    return os.environ.get(f"LYCOSA_SMOKE_{provider.upper()}_{what}") or None


@pytest.mark.parametrize("provider", FREE_TIER_CANDIDATES)
async def test_real_provider_lists_models_and_answers(provider):
    key = _env(provider, "KEY")
    if not key:
        pytest.skip(f"set LYCOSA_SMOKE_{provider.upper()}_KEY to run")
    spec = catalog.spec(provider)
    conn = Connection(
        provider=provider, base_url=spec.default_base_url, credential=key, policy=PUBLIC_ONLY
    )
    adapter = catalog.get(provider)
    models = await adapter.list_models(conn)
    assert models, "the provider listed no models"
    model = _env(provider, "MODEL") or models[0].id
    response = await adapter.generate(
        conn,
        LLMRequest(
            model=model,
            messages=[Message(role="user", content="Reply with exactly: pong")],
            max_tokens=16,
        ),
    )
    assert response.content.strip()
