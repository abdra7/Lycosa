"""OpenAI Responses API adapter (ChatGPT plan, ADR-045): request translation,
SSE parsing (text, reasoning, tool calls, usage), completion rules and error
classification. HTTP is intercepted with respx; no live provider is contacted."""

import json

import httpx
import pytest
import respx

from app.llm import catalog, errors
from app.llm.http import Connection
from app.llm.types import (
    FinishReason,
    LLMRequest,
    Message,
    ResponseFormat,
    StreamEventType,
    ToolCall,
    ToolChoice,
    ToolSpec,
)

TOKEN = "chatgpt-access-token-test"
URL = "https://api.openai.com/v1/responses"
CONN = Connection(provider="chatgpt", base_url="https://api.openai.com/v1", credential=TOKEN)
TOOL = ToolSpec(
    name="lookup", parameters={"type": "object", "properties": {"q": {"type": "string"}}}
)


def sse(*events: dict) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


COMPLETED = {
    "type": "response.completed",
    "response": {
        "status": "completed",
        "usage": {
            "input_tokens": 12,
            "output_tokens": 5,
            "total_tokens": 17,
            "output_tokens_details": {"reasoning_tokens": 2},
        },
    },
}


def adapter():
    return catalog.get("chatgpt")


@respx.mock
async def test_request_is_store_false_streamed_and_translated():
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            content=sse({"type": "response.output_text.delta", "delta": "ok"}, COMPLETED),
            headers={"Content-Type": "text/event-stream"},
        )
    )
    request = LLMRequest(
        model="gpt-6-sol",
        system="Be brief.",
        max_tokens=64,
        temperature=0.2,
        tools=[TOOL],
        tool_choice=ToolChoice(mode="tool", name="lookup"),
        response_format=ResponseFormat(
            type="json_schema", json_schema={"type": "object"}, name="out"
        ),
        reasoning_effort="low",
        messages=[
            Message(role="user", content="find x"),
            Message(
                role="assistant",
                content="",
                tool_calls=[ToolCall(id="call_1", name="lookup", arguments={"q": "x"})],
            ),
            Message(role="tool", tool_call_id="call_1", name="lookup", content="found"),
        ],
    )
    response = await adapter().generate(CONN, request)
    assert response.content == "ok"
    sent = json.loads(route.calls.last.request.content)
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert sent["store"] is False and sent["stream"] is True  # required by OpenAI
    assert sent["instructions"] == "Be brief."
    # a plan refuses a request that names either of these (preview-limitations page)
    assert "max_output_tokens" not in sent and "temperature" not in sent
    assert sent["tools"] == [
        {"type": "function", "name": "lookup", "description": "", "parameters": TOOL.parameters}
    ]
    assert sent["tool_choice"] == {"type": "function", "name": "lookup"}
    assert sent["text"]["format"]["type"] == "json_schema"
    assert sent["reasoning"] == {"effort": "low"}
    assert sent["input"] == [
        {"role": "user", "content": [{"type": "input_text", "text": "find x"}]},
        {
            "type": "function_call",
            "call_id": "call_1",
            "name": "lookup",
            "arguments": json.dumps({"q": "x"}),
        },
        {"type": "function_call_output", "call_id": "call_1", "output": "found"},
    ]


@respx.mock
async def test_stream_text_reasoning_tool_call_and_usage():
    respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            content=sse(
                {"type": "response.created", "response": {}},
                {"type": "response.reasoning_summary_text.delta", "delta": "thinking"},
                {"type": "response.output_text.delta", "delta": "Look"},
                {"type": "response.output_text.delta", "delta": "ing."},
                {
                    "type": "response.output_item.added",
                    "output_index": 1,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_9",
                        "name": "lookup",
                        "arguments": "",
                    },
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "output_index": 1,
                    "item_id": "fc_1",
                    "delta": '{"q":',
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": "fc_1",
                    "delta": '"x"}',
                },
                COMPLETED,
            ),
        )
    )
    events = [
        e
        async for e in adapter().stream(
            CONN, LLMRequest(model="m", messages=[Message(role="user", content="hi")], tools=[TOOL])
        )
    ]
    kinds = [e.type for e in events]
    assert kinds[-1] == StreamEventType.FINISH
    assert "".join(e.text for e in events if e.type == StreamEventType.TEXT) == "Looking."
    assert any(e.type == StreamEventType.REASONING and e.text == "thinking" for e in events)
    call = next(e.tool_call for e in events if e.type == StreamEventType.TOOL_CALL)
    assert (call.id, call.name, call.arguments) == ("call_9", "lookup", {"q": "x"})
    usage = next(e.usage for e in events if e.type == StreamEventType.USAGE)
    assert (
        usage.prompt_tokens,
        usage.completion_tokens,
        usage.total_tokens,
        usage.reasoning_tokens,
    ) == (12, 5, 17, 2)
    assert events[-1].finish_reason == FinishReason.TOOL_CALLS


@respx.mock
async def test_incomplete_maps_to_length():
    respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            content=sse(
                {"type": "response.output_text.delta", "delta": "par"},
                {
                    "type": "response.incomplete",
                    "response": {"incomplete_details": {"reason": "max_output_tokens"}},
                },
            ),
        )
    )
    response = await adapter().generate(
        CONN, LLMRequest(model="m", messages=[Message(role="user", content="hi")])
    )
    assert response.finish_reason == FinishReason.LENGTH


def ask():
    return adapter().generate(
        CONN, LLMRequest(model="m", messages=[Message(role="user", content="hi")])
    )


@pytest.mark.parametrize(
    ("status", "code", "error", "says"),
    [
        (429, "subscription_sharing_usage_limit_exceeded", errors.QuotaExceededError, "limit"),
        (403, "subscription_sharing_user_not_eligible", errors.PermissionDeniedError, "Plus"),
        (403, "chatpass_v2_scope_not_authorized", errors.PermissionDeniedError, "connect it again"),
        (400, "subscription_sharing_unsupported_capability", errors.UnsupportedCapabilityError, ""),
        (503, "subscription_sharing_usage_unavailable", errors.ProviderUnavailableError, "moment"),
        (503, "subscription_sharing_user_unavailable", errors.ProviderUnavailableError, "moment"),
    ],
)
@pytest.mark.parametrize("where", ["answer", "stream"])
@respx.mock
async def test_the_documented_plan_errors_say_what_to_do(where, status, code, error, says):
    payload = {"error": {"code": code, "message": "secret detail"}}
    respx.post(URL).mock(
        return_value=httpx.Response(status, json=payload)
        if where == "answer"
        else httpx.Response(
            200,
            content=sse(
                {"type": "response.output_text.delta", "delta": "a"},
                {"type": "response.failed", "response": payload},
            ),
        )
    )
    with pytest.raises(error) as caught:
        await ask()
    assert says in caught.value.public_message
    assert "secret detail" not in caught.value.public_message


@respx.mock
async def test_the_model_list_says_when_a_plan_is_not_eligible():
    respx.get("https://api.openai.com/v1/models").mock(
        return_value=httpx.Response(
            403, json={"error": {"code": "subscription_sharing_user_not_eligible"}}
        )
    )
    health = await adapter().health_check(CONN)
    assert health.status == "unauthorized"
    assert "Plus" in health.detail


@respx.mock
async def test_cut_off_stream_is_never_a_success():
    respx.post(URL).mock(
        return_value=httpx.Response(
            200, content=sse({"type": "response.output_text.delta", "delta": "half"})
        )
    )
    with pytest.raises(errors.ProviderUnavailableError):
        await adapter().generate(
            CONN, LLMRequest(model="m", messages=[Message(role="user", content="hi")])
        )


@respx.mock
async def test_chatgpt_models_are_the_accounts_listed_slugs():
    respx.get("https://api.openai.com/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "models": [
                    {"slug": "gpt-6-sol", "display_name": "GPT-6 Sol", "visibility": "list"},
                    {"slug": "internal-x", "display_name": "Hidden", "visibility": "hide"},
                    {"display_name": "no slug"},
                ]
            },
        )
    )
    models = await adapter().list_models(CONN)
    assert [(m.id, m.display_name) for m in models] == [("gpt-6-sol", "GPT-6 Sol")]


async def test_chatgpt_spec_is_a_personal_subscription_on_the_official_endpoint():
    spec = catalog.spec("chatgpt")
    assert spec.default_base_url == "https://api.openai.com/v1"
    assert spec.personal_only
    assert spec.credential_required
    # unverified capabilities stay unknown, never claimed
    assert spec.capabilities.tool_calling is None
