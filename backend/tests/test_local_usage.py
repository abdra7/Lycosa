"""Token counts for local models (owner report 2026-12-20: "if the LLM is local
the tokens don't show"). A node's runtime reports its own counts and the task
keeps them; local OpenAI-compatible servers that document streamed usage are
asked for it. What a local program leaves out is estimated and marked
(ADR-066, tests in test_token_estimate.py)."""

import json

import httpx
import respx

from app.llm import catalog
from app.llm.types import LLMRequest, Message, StreamEventType
from app.services.orchestrator import node_usage
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node
from tests.test_provider_catalog import _conn

STREAM = (
    b'data: {"choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}\n\n'
    b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
    b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":2,"total_tokens":9}}\n\n'
    b"data: [DONE]\n\n"
)


@respx.mock(assert_all_mocked=False)
async def test_a_node_runs_token_counts_reach_the_task(respx_mock, client, db_session, users):
    headers = bearer(await login(client, ADMIN_EMAIL))
    await make_node(db_session, "gpu-box", role="hybrid")
    respx_mock.post("http://gpu-box:8010/execute").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "succeeded",
                "output": "hello",
                "usage": {"prompt_tokens": 26, "completion_tokens": 9, "total_tokens": 35},
            },
        )
    )
    task = await client.post(
        "/api/v1/tasks", headers=headers, json={"prompt": "say hello", "provider": "ollama"}
    )
    assert task.json()["status"] == "succeeded", task.text
    assert task.json()["result"]["usage"] == {
        "prompt_tokens": 26,
        "completion_tokens": 9,
        "total_tokens": 35,
    }


@respx.mock(assert_all_mocked=False)
async def test_an_older_node_without_counts_gets_a_marked_estimate(
    respx_mock, client, db_session, users
):
    headers = bearer(await login(client, ADMIN_EMAIL))
    await make_node(db_session, "old-box", role="hybrid")
    respx_mock.post("http://old-box:8010/execute").mock(
        return_value=httpx.Response(200, json={"status": "succeeded", "output": "hello"})
    )
    task = await client.post(
        "/api/v1/tasks", headers=headers, json={"prompt": "say hello", "provider": "ollama"}
    )
    usage = task.json()["result"]["usage"]
    assert usage["estimated"] is True
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"] > 0


def test_node_usage_keeps_only_reported_counts():
    def kept(outcome):
        return node_usage(outcome).counts()

    assert kept({"usage": {"prompt_tokens": 3, "completion_tokens": 4}}) == {
        "prompt_tokens": 3,
        "completion_tokens": 4,
        "total_tokens": 7,
    }
    assert kept({"usage": {"completion_tokens": 4, "junk": "x"}}) == {"completion_tokens": 4}
    assert kept({"usage": {"prompt_tokens": -1, "total_tokens": True}}) == {}
    assert kept({"usage": "lots"}) == {} and kept({}) == {}


def test_local_servers_that_document_streamed_usage_are_asked_for_it():
    asked = {s.id for s in catalog.specs() if s.stream_usage}
    assert asked == {"lmstudio", "sglang", "llamacpp", "litellm"}


@respx.mock
async def test_a_streamed_llamacpp_reply_reports_its_usage():
    base = "http://localhost:8080/v1"
    route = respx.post(f"{base}/chat/completions").mock(
        return_value=httpx.Response(
            200, content=STREAM, headers={"content-type": "text/event-stream"}
        )
    )
    adapter = catalog.get("llamacpp")
    events = [
        event
        async for event in adapter.stream(
            _conn("llamacpp"),
            LLMRequest(model="m", messages=[Message(role="user", content="hi")]),
        )
    ]
    body = json.loads(route.calls.last.request.content)
    assert body["stream_options"] == {"include_usage": True}
    usage = [e.usage for e in events if e.type == StreamEventType.USAGE]
    assert usage and usage[0].total_tokens == 9
