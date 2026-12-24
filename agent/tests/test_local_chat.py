"""An agent on the controller uses this computer's own model (Sprint 18, phase
3d): its chat calls are passed on, unchanged, to the program that runs it."""

import asyncio
import threading

import httpx
import pytest
import uvicorn

from lycosa_agent.executor import AGENT_TOKEN_HEADER, REFUSED_HEADER, create_app
from lycosa_agent.runtimes import passthrough
from lycosa_agent.runtimes.local import Limit, LocalServerSetting
from tests.fake_model_server import FakeModelServer
from tests.test_local_servers import HEADERS, KEY, TOKEN, agent, searching

MODEL = "llama3.2:1b"
TOOLS = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]


def call(model: str, **more) -> dict:
    return {"model": model, "messages": [{"role": "user", "content": "hi"}], **more}


async def test_ollamas_own_chat_is_passed_on_as_it_is():
    with FakeModelServer("ollama") as ollama:
        models = searching(ollama=ollama.origin)
        await models.refresh()
        assert models.runtimes()[0]["api"] == "ollama"
        async with agent(models) as client:
            body = call(MODEL, stream=False, tools=TOOLS, options={"temperature": 0})
            answer = await client.post("/local/ollama/api/chat", json=body)
            assert answer.status_code == 200 and REFUSED_HEADER not in answer.headers
            assert answer.json()["message"]["content"] == "native: hi"
            assert answer.json()["prompt_eval_count"] == 12
        assert ollama.chats == [body]  # tools and options too, and nothing added
        await models.aclose()


async def test_any_other_program_gets_its_key_here():
    with FakeModelServer("vllm", key=KEY) as vllm:
        models = searching(chosen=[LocalServerSetting(url=vllm.origin, key=KEY)])
        await models.refresh()
        (found,) = models.runtimes()
        assert found["api"] == "openai"
        async with agent(models) as client:
            url = f"/local/{found['name']}/chat/completions"
            body = call("Qwen/Qwen3-8B", stream=True, tools=TOOLS)
            answer = await client.post(url, json=body)
            assert answer.headers["content-type"].startswith("text/event-stream")
            assert answer.text.count("data: ") == 3 and answer.text.endswith("[DONE]\n\n")
            # an answer the program refuses comes back as the program gave it
            vllm.chat = (400, {"error": {"message": "this model has no tools"}})
            answer = await client.post(url, json=body)
            assert answer.status_code == 400 and "no tools" in answer.text
            assert REFUSED_HEADER not in answer.headers
        assert vllm.requests[-1][2] == f"Bearer {KEY}"
        await models.aclose()


@pytest.mark.parametrize(
    ("path", "body", "status", "code"),
    [
        ("/local/ollama/api/chat", {"messages": []}, 400, "bad_request"),
        ("/local/ollama/api/chat", [], 400, "bad_request"),
        ("/local/ollama/chat/completions", call(MODEL), 400, "bad_request"),
        ("/local/ollama/api/chat", call("gone:7b"), 503, "unknown_model"),
        ("/local/jan/api/chat", call(MODEL), 503, "unknown_runtime"),
    ],
)
async def test_a_call_that_cant_work_says_why(path, body, status, code):
    with FakeModelServer("ollama") as ollama:
        models = searching(ollama=ollama.origin)
        await models.refresh()
        async with agent(models) as client:
            answer = await client.post(path, json=body)
            assert (answer.status_code, answer.headers[REFUSED_HEADER]) == (status, code)
            assert answer.json()["error"]["code"] == code
        assert ollama.chats == []
        await models.aclose()


async def test_only_the_controller_and_only_what_the_owner_allows():
    with FakeModelServer("ollama") as ollama:
        models = searching(ollama=ollama.origin)
        await models.refresh()
        async with agent(models) as client:
            wrong = {AGENT_TOKEN_HEADER: "x" * 35}
            url = "/local/ollama/api/chat"
            assert (await client.post(url, json=call(MODEL), headers=wrong)).status_code == 401
            models.limit = Limit.of([], ["other"])
            answer = await client.post(url, json=call(MODEL))
            assert (answer.status_code, answer.headers[REFUSED_HEADER]) == (403, "not_allowed")
        assert ollama.chats == []
        await models.aclose()


async def test_a_private_call_never_reaches_a_model_that_answers_elsewhere():
    with FakeModelServer("jan") as jan:
        models = searching(jan.origin)
        await models.refresh()
        url = f"/local/{models.runtimes()[0]['name']}/chat/completions"
        async with agent(models) as client:
            private = {"X-Lycosa-Local-Only": "1"}
            refused = await client.post(url, json=call("gpt-6"), headers=private)
            assert refused.headers[REFUSED_HEADER] == "leaves_computer" and jan.chats == []
            assert (await client.post(url, json=call("jan-v3"), headers=private)).is_success
            assert (await client.post(url, json=call("gpt-6"))).is_success
        await models.aclose()


async def test_a_closed_program_is_named():
    with FakeModelServer("ollama") as ollama:
        models = searching(ollama=ollama.origin)
        await models.refresh()
    async with agent(models) as client:
        answer = await client.post("/local/ollama/api/chat", json=call(MODEL))
    assert answer.status_code == 503
    assert "Ollama isn't answering" in answer.json()["error"]["message"]
    await models.aclose()


async def test_too_large_a_conversation_is_refused(monkeypatch):
    monkeypatch.setattr("lycosa_agent.executor.MAX_BODY_BYTES", 100)
    monkeypatch.setattr(passthrough, "MAX_BODY_BYTES", 100)
    models = searching()
    async with agent(models) as client:
        body = call(MODEL, more="x" * 200)
        answer = await client.post("/local/ollama/api/chat", json=body)
    assert (answer.status_code, answer.headers[REFUSED_HEADER]) == (413, "too_large")
    await models.aclose()


async def test_when_the_user_stops_the_agent_the_model_stops_too(monkeypatch):
    """Over real sockets: the controller hangs up while the model still works."""
    monkeypatch.setattr(passthrough, "GONE_CHECK_SECONDS", 0.05)
    with FakeModelServer("ollama") as ollama:
        ollama.wait = threading.Event()
        models = searching(ollama=ollama.origin)
        await models.refresh()
        app = create_app(models, token=TOKEN)
        server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
        serving = asyncio.create_task(server.serve())
        while not server.started:  # noqa: ASYNC110 - uvicorn offers no event
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        try:
            async with httpx.AsyncClient(headers=HEADERS) as client:
                url = f"http://127.0.0.1:{port}/local/ollama/api/chat"
                asking = asyncio.create_task(client.post(url, json=call(MODEL), timeout=30))
                while not ollama.chats:  # noqa: ASYNC110 - it works in a thread
                    await asyncio.sleep(0.01)
                assert app.state.running_tasks == 1
                asking.cancel()
                await asyncio.gather(asking, return_exceptions=True)
            assert await asyncio.to_thread(ollama.hung_up.wait, 5)
            for _ in range(100):
                if app.state.running_tasks == 0:
                    break
                await asyncio.sleep(0.02)
            assert app.state.running_tasks == 0
        finally:
            ollama.wait.set()
            server.should_exit = True
            await serving
            await models.aclose()
