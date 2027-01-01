"""The GLM Coding Plan of Z.ai: a key and no sign-in. A test tells a wrong key, a wrong address
and a plan that can't be used apart, because each needs something else from the user."""

import json

import httpx
import pytest
import respx

from app.llm import catalog, errors
from app.llm.http import Connection
from app.llm.spec import AuthMethod
from app.llm.types import LLMRequest, Message

SPEC = catalog.spec("zai_coding")
BASE = SPEC.default_base_url
MODELS = httpx.Response(200, json={"data": [{"id": "glm-5.4"}, {"id": "glm-5.3-flash"}]})
ANSWER = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}


def conn() -> Connection:
    return Connection(provider="zai_coding", base_url=BASE, credential="k" * 24)


def fault(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "said by the provider"}})


def test_it_has_a_key_its_own_address_and_the_notice():
    assert SPEC.auth_methods == (AuthMethod.API_KEY,)
    assert BASE == "https://api.z.ai/api/coding/paas/v4"
    for provider in ("zai", "zai_coding"):
        assert catalog.spec(provider).key_url == "https://z.ai/manage-apikey/apikey-list"
    # what the terms say is known before one connects, with the way that always works
    assert "Lycosa isn't one of them" in (SPEC.subscription_note or "")
    assert catalog.spec("zai").display_name in (SPEC.subscription_note or "")
    assert any("no sign-in" in note for note in SPEC.notes)


@respx.mock
async def test_a_key_that_works_is_tried_with_one_word_on_the_plans_address():
    respx.get(f"{BASE}/models").mock(return_value=MODELS)
    chat = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=ANSWER)
    )
    health = await catalog.get("zai_coding").health_check(conn())
    assert (health.status, health.models_available) == ("ready", 2)
    sent = json.loads(chat.calls.last.request.content)
    assert (sent["model"], sent["max_tokens"]) == ("glm-5.3-flash", 1)  # the cheapest of the list


@respx.mock
@pytest.mark.parametrize("code", ["1000", "1001", "1003"])
async def test_a_wrong_key(code):
    respx.get(f"{BASE}/models").mock(return_value=fault(401, code))
    health = await catalog.get("zai_coding").health_check(conn())
    assert health.status == "unauthorized"
    assert health.detail == errors.AuthenticationError.message  # so the page asks for a new key


@respx.mock
async def test_a_wrong_address():
    respx.get(f"{BASE}/models").mock(return_value=httpx.Response(404, json={"path": "/v4/models"}))
    health = await catalog.get("zai_coding").health_check(conn())
    assert health.status == "error"
    assert "address" in health.detail and "key" not in health.detail.split(".")[0]


@respx.mock
@pytest.mark.parametrize(
    ("status", "code", "says"),
    [
        (429, "1113", "isn't active"),
        (429, "1309", "expired"),
        (429, "1310", "limit"),
        (429, "1308", "limit"),
        (403, "1220", "may not use"),
        (429, "1313", "fair use"),
    ],
)
async def test_a_plan_that_cant_be_used_is_not_a_wrong_key(status, code, says):
    respx.get(f"{BASE}/models").mock(return_value=MODELS)
    respx.post(f"{BASE}/chat/completions").mock(return_value=fault(status, code))
    health = await catalog.get("zai_coding").health_check(conn())
    assert health.status == "unauthorized" and says in health.detail
    assert health.detail != errors.AuthenticationError.message


@respx.mock
async def test_a_chat_says_the_same_and_the_normal_key_has_its_own_words():
    ask = LLMRequest(model="glm-5.4", messages=[Message(role="user", content="hi")])
    respx.post(f"{BASE}/chat/completions").mock(return_value=fault(429, "1113"))
    with pytest.raises(errors.QuotaExceededError, match="isn't active"):
        await catalog.get("zai_coding").generate(conn(), ask)
    with pytest.raises(errors.QuotaExceededError, match="isn't active"):
        async for _ in catalog.get("zai_coding").stream(conn(), ask):
            pass
    normal = catalog.spec("zai").default_base_url
    respx.post(f"{normal}/chat/completions").mock(
        return_value=httpx.Response(
            429, json={"error": {"code": "1113", "message": "Insufficient balance"}}
        )
    )
    with pytest.raises(errors.QuotaExceededError, match="no remaining quota or balance"):
        await catalog.get("zai").generate(
            Connection(provider="zai", base_url=normal, credential="k" * 24), ask
        )
