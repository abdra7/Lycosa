"""Plan-key providers with officially documented endpoints (ADR-045):
OpenCode Zen, OpenCode Go and MiniMax (API or M Plan key). HTTP is
intercepted with respx; no live provider is contacted."""

import json

import httpx
import pytest
import respx

from app.llm import catalog
from app.llm.errors import LLMError, PermissionDeniedError
from app.llm.http import Connection
from app.llm.spec import AuthMethod, BaseUrlMode
from app.llm.types import LLMRequest, Message

KEY = "plan-key-test"
FREE = {"text": {"input": {"price": 0, "cache": {"read": 0}}, "output": {"price": 0}}}
PAID = {"text": {"input": {"price": 3}, "output": {"price": 15}}}


@pytest.mark.parametrize(
    ("provider", "base"),
    [
        ("opencode_zen", "https://opencode.ai/inference/openai/v1"),
        ("opencode_go", "https://opencode.ai/inference/go/openai/v1"),
        ("minimax", "https://api.minimax.io/v1"),
    ],
)
def test_official_fixed_endpoints_with_a_key(provider, base):
    spec = catalog.spec(provider)
    assert spec.default_base_url == base
    assert spec.base_url_mode == BaseUrlMode.FIXED
    assert spec.auth_methods == (AuthMethod.API_KEY,)
    assert not spec.personal_only  # a key, not a person's sign-in
    # undocumented capabilities are unknown, never claimed
    assert spec.capabilities.tool_calling is None
    assert spec.capabilities.streaming is None


def test_zen_says_that_its_free_models_dont_work_here():
    assert any("free models" in note for note in catalog.spec("opencode_zen").notes)


@respx.mock
async def test_zen_chat_uses_the_chat_completions_path():
    route = respx.post("https://opencode.ai/inference/openai/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "r1",
                "model": "kimi-k3",
                "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
            },
        )
    )
    conn = Connection(
        provider="opencode_zen",
        base_url=catalog.spec("opencode_zen").default_base_url,
        credential=KEY,
    )
    response = await catalog.get("opencode_zen").generate(
        conn, LLMRequest(model="kimi-k3", messages=[Message(role="user", content="hello")])
    )
    assert response.content == "hi"
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {KEY}"
    assert json.loads(route.calls.last.request.content)["model"] == "kimi-k3"


@respx.mock
@pytest.mark.parametrize(
    ("status", "body"),
    [
        (403, {"error": {"message": "Free models require OpenCode"}}),
        (429, {"error": {"type": "FreeUsageLimitError", "message": "Rate limit exceeded"}}),
    ],
)
async def test_a_refused_free_zen_model_says_why_and_isnt_asked_again(status, body):
    """Reported by the owner on 2026-12-24: every free model said only "rate-limited"."""
    url = "https://opencode.ai/inference/openai/v1/chat/completions"
    route = respx.post(url).mock(
        return_value=httpx.Response(status, json=body, headers={"Retry-After": "3600"})
    )
    conn = Connection(
        provider="opencode_zen",
        base_url=catalog.spec("opencode_zen").default_base_url,
        credential=KEY,
    )
    adapter = catalog.get("opencode_zen")

    def ask(model: str) -> LLMRequest:
        return LLMRequest(model=model, messages=[Message(role="user", content="hello")])

    with pytest.raises(PermissionDeniedError) as refused:
        await adapter.generate(conn, ask("deepseek-v4.1-flash-free"))
    assert "only to its own app" in refused.value.public_message
    assert not refused.value.retryable and refused.value.wait_reason is None
    with pytest.raises(PermissionDeniedError) as refused:
        [e async for e in adapter.stream(conn, ask("big-pickle"))]
    assert "only to its own app" in refused.value.public_message
    assert route.call_count == 2

    # a paid model that is refused keeps its own reason
    with pytest.raises(LLMError) as paid:
        await adapter.generate(conn, ask("kimi-k3"))
    assert "own app" not in paid.value.public_message


@respx.mock
async def test_zen_model_list_skips_non_chat_models():
    respx.get("https://opencode.ai/inference/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"id": "kimi-k3"},
                    {"id": "claude-sonnet-5-5", "type": "chat", "cost": PAID},
                    # free ones are only for OpenCode's own app
                    {"id": "big-pickle", "type": "chat"},
                    {"id": "mimo-v2.6-flash-free", "type": "chat"},
                    {"id": "new-stealth", "type": "chat", "cost": FREE},
                    {"id": "gpt-image-2.5", "type": "image"},
                    {"id": "grok-imagine-video-1.5", "type": "video"},
                    {"id": "bge-m3", "type": "embedding"},
                ]
            },
        )
    )
    conn = Connection(
        provider="opencode_zen",
        base_url=catalog.spec("opencode_zen").default_base_url,
        credential=KEY,
    )
    models = await catalog.get("opencode_zen").list_models(conn)
    assert [m.id for m in models] == ["kimi-k3", "claude-sonnet-5-5"]
