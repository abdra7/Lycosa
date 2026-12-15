"""Plan-key providers with officially documented endpoints (ADR-045):
OpenCode Zen, OpenCode Go and MiniMax (API or M Plan key). HTTP is
intercepted with respx; no live provider is contacted."""

import json

import httpx
import pytest
import respx

from app.llm import catalog
from app.llm.http import Connection
from app.llm.spec import AuthMethod, BaseUrlMode
from app.llm.types import LLMRequest, Message

KEY = "plan-key-test"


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


def test_zen_warns_about_free_model_data_use():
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
async def test_zen_model_list_skips_non_chat_models():
    respx.get("https://opencode.ai/inference/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"id": "kimi-k3"},
                    {"id": "claude-sonnet-5-5", "type": "chat"},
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
