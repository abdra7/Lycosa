import json

import respx
from httpx import Response

from lycosa_agent.runtimes.chat import ChatMessage, RuntimeRequest
from lycosa_agent.runtimes.ollama import OllamaAdapter

OLLAMA = "http://ollama:11434"


@respx.mock
async def test_list_models() -> None:
    respx.get(f"{OLLAMA}/api/tags").mock(
        return_value=Response(200, json={"models": [{"name": "llama3:8b"}, {"name": "phi3:mini"}]})
    )
    adapter = OllamaAdapter(OLLAMA)
    assert await adapter.list_models() == ["llama3:8b", "phi3:mini"]
    await adapter.aclose()


@respx.mock
async def test_generate_returns_response_text() -> None:
    route = respx.post(f"{OLLAMA}/api/generate").mock(
        return_value=Response(200, json={"response": "hello from the model"})
    )
    adapter = OllamaAdapter(OLLAMA)
    output = await adapter.generate("llama3:8b", "say hello", {"temperature": 0})
    await adapter.aclose()

    assert output == "hello from the model"
    body = route.calls.last.request.read().decode()
    assert '"stream": false' in body or '"stream":false' in body.replace(" ", "")


@respx.mock
async def test_pull_model_posts_name() -> None:
    route = respx.post(f"{OLLAMA}/api/pull").mock(return_value=Response(200, json={}))
    adapter = OllamaAdapter(OLLAMA)
    await adapter.pull_model("mistral:7b")
    await adapter.aclose()
    assert route.called


@respx.mock
async def test_generate_with_usage_reports_ollamas_own_counts() -> None:
    respx.post(f"{OLLAMA}/api/generate").mock(
        return_value=Response(
            200,
            json={"response": "hi", "thinking": "A greeting.", "prompt_eval_count": 26}
            | {"eval_count": 9},
        )
    )
    adapter = OllamaAdapter(OLLAMA)
    output, usage, thought = await adapter.generate_with_usage("llama3:8b", "say hello")
    await adapter.aclose()
    assert (output, thought) == ("hi", "A greeting.")
    assert usage == {"prompt_tokens": 26, "completion_tokens": 9, "total_tokens": 35}


@respx.mock
async def test_missing_counts_are_left_out_not_guessed() -> None:
    respx.post(f"{OLLAMA}/api/generate").mock(
        return_value=Response(200, json={"response": "hi", "eval_count": 4})
    )
    adapter = OllamaAdapter(OLLAMA)
    _, usage, _ = await adapter.generate_with_usage("llama3:8b", "say hello")
    await adapter.aclose()
    assert usage == {"completion_tokens": 4}


@respx.mock
async def test_a_chat_without_counts_reports_none_and_not_zero() -> None:
    chat = respx.post(f"{OLLAMA}/api/chat")
    chat.mock(return_value=Response(200, json={"message": {"content": "hi"}}))
    adapter = OllamaAdapter(OLLAMA)
    request = RuntimeRequest(model="llama3:8b", messages=[ChatMessage(role="user", content="hi")])
    assert (await adapter.complete(request)).usage == {}
    counted = {"message": {"content": "hi"}, "prompt_eval_count": 26, "eval_count": 9}
    chat.mock(return_value=Response(200, json=counted))
    usage = (await adapter.complete(request)).usage
    await adapter.aclose()
    assert usage == {"prompt_tokens": 26, "completion_tokens": 9, "total_tokens": 35}


def _show(request) -> Response:
    name = json.loads(request.content)["model"]
    return {
        "embed": Response(200, json={"capabilities": ["embedding"]}),
        "chat:8b": Response(
            200,
            json={
                "capabilities": ["completion", "tools"],
                "model_info": {"general.architecture": "qwen3", "qwen3.context_length": 40960},
            },
        ),
        "cloud:120b": Response(200, json={"capabilities": ["completion"]}),
    }.get(name, Response(500))


@respx.mock
async def test_describe_reports_what_ollama_says_and_guesses_nothing() -> None:
    chat = {"family": "qwen3", "parameter_size": "8.2B", "quantization_level": "Q4_K_M"}
    respx.get(f"{OLLAMA}/api/version").mock(return_value=Response(200, json={"version": "0.12.0"}))
    respx.get(f"{OLLAMA}/api/tags").mock(
        return_value=Response(
            200,
            json={
                "models": [
                    {"name": "embed", "size": 10},
                    {"name": "chat:8b", "size": 5_200_000_000, "details": chat},
                    {"name": "cloud:120b", "remote_host": "https://ollama.com"},
                    {"name": "nomic-embed-lookalike"},
                ]
            },
        )
    )
    respx.post(f"{OLLAMA}/api/show").mock(side_effect=_show)
    adapter = OllamaAdapter(OLLAMA)
    described = await adapter.describe()
    await adapter.aclose()
    assert (described["name"], described["version"]) == ("ollama", "0.12.0")
    assert described["models"] == ["embed", "chat:8b", "cloud:120b", "nomic-embed-lookalike"]
    embed, model, cloud, unknown = described["details"]
    assert embed["capabilities"] == ["embedding"]
    assert model == {
        "name": "chat:8b",
        "size_bytes": 5_200_000_000,
        "family": "qwen3",
        "parameters": "8.2B",
        "quantization": "Q4_K_M",
        "context_length": 40960,
        "capabilities": ["completion", "tools"],
        "remote": False,
    }
    assert cloud["remote"] is True
    assert unknown["capabilities"] is None  # its name is no evidence
