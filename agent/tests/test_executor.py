from typing import Any

from httpx import ASGITransport, AsyncClient

from lycosa_agent.executor import AGENT_TOKEN_HEADER, create_app
from lycosa_agent.runtimes.ollama import OllamaAdapter

TOKEN = "s3cret-agent-token-of-decent-length"


class FakeAdapter:
    name = "fake"

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.pulled: list[str] = []

    async def list_models(self) -> list[str]:
        return ["fake:latest", *self.pulled]

    async def describe(self) -> dict[str, Any]:
        return {"name": self.name, "models": await self.list_models(), "details": []}

    async def pull_model(self, model: str) -> None:
        if self.fail:
            raise RuntimeError("registry unreachable")
        self.pulled.append(model)

    async def generate(self, model: str, prompt: str, options: dict[str, Any] | None = None) -> str:
        if self.fail:
            raise RuntimeError("model exploded")
        return f"{model} says: {prompt}"


def make_client(fail: bool = False) -> AsyncClient:
    app = create_app(FakeAdapter(fail=fail), token=TOKEN)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://agent")


async def test_execute_requires_token() -> None:
    async with make_client() as client:
        response = await client.post("/execute", json={"model": "m", "prompt": "p"})
        assert response.status_code == 401


async def test_execute_rejects_wrong_token() -> None:
    async with make_client() as client:
        response = await client.post(
            "/execute", json={"model": "m", "prompt": "p"}, headers={AGENT_TOKEN_HEADER: "nope"}
        )
        assert response.status_code == 401


async def test_execute_runs_task() -> None:
    async with make_client() as client:
        response = await client.post(
            "/execute",
            json={"model": "fake:latest", "prompt": "hi"},
            headers={AGENT_TOKEN_HEADER: TOKEN},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["output"] == "fake:latest says: hi"


async def test_execute_reports_failure_without_crashing() -> None:
    async with make_client(fail=True) as client:
        response = await client.post(
            "/execute",
            json={"model": "m", "prompt": "p"},
            headers={AGENT_TOKEN_HEADER: TOKEN},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert "model exploded" in body["error"]


async def test_healthz_is_open() -> None:
    async with make_client() as client:
        assert (await client.get("/healthz")).status_code == 200


async def test_models_requires_token() -> None:
    async with make_client() as client:
        assert (await client.get("/models")).status_code == 401
        ok = await client.get("/models", headers={AGENT_TOKEN_HEADER: TOKEN})
        assert ok.json() == ["fake:latest"]


async def test_pull_requires_token() -> None:
    async with make_client() as client:
        response = await client.post("/models/pull", json={"model": "llama3.1:8b"})
        assert response.status_code == 401


async def test_pull_downloads_and_returns_inventory() -> None:
    async with make_client() as client:
        response = await client.post(
            "/models/pull",
            json={"model": "llama3.1:8b"},
            headers={AGENT_TOKEN_HEADER: TOKEN},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["models"] == ["fake:latest", "llama3.1:8b"]


async def test_pull_reports_failure_without_crashing() -> None:
    async with make_client(fail=True) as client:
        response = await client.post(
            "/models/pull",
            json={"model": "llama3.1:8b"},
            headers={AGENT_TOKEN_HEADER: TOKEN},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert "registry unreachable" in body["error"]


async def test_hardware_profile_endpoint_requires_token_and_passes_refresh() -> None:
    calls: list[bool] = []

    def hardware(refresh: bool) -> dict:
        calls.append(refresh)
        return {"cpu_model": "x", "v2": {"schema": "hardware_profile.v2"}}

    app = create_app(FakeAdapter(), token=TOKEN, hardware=hardware)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://agent") as client:
        assert (await client.get("/hardware")).status_code == 401
        ok = await client.get("/hardware", headers={AGENT_TOKEN_HEADER: TOKEN})
        assert ok.json()["v2"]["schema"] == "hardware_profile.v2"
        await client.get("/hardware?refresh=true", headers={AGENT_TOKEN_HEADER: TOKEN})
    assert calls == [False, True]


async def test_hardware_profile_absent_without_a_collector() -> None:
    async with make_client() as client:
        response = await client.get("/hardware", headers={AGENT_TOKEN_HEADER: TOKEN})
    assert response.status_code == 404


class CountingAdapter(FakeAdapter):
    async def generate_with_usage(
        self, model: str, prompt: str, options: dict[str, Any] | None = None
    ) -> tuple[str, dict[str, int], str | None]:
        usage = {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}
        return "counted", usage, "I count"


async def test_execute_returns_the_runtimes_token_counts() -> None:
    app = create_app(CountingAdapter(), token=TOKEN)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://agent") as client:
        response = await client.post(
            "/execute",
            json={"model": "fake:latest", "prompt": "hi"},
            headers={AGENT_TOKEN_HEADER: TOKEN},
        )
    body = response.json()
    assert body["output"] == "counted"
    assert body["usage"] == {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}
    assert body["reasoning"] == "I count"


async def test_execute_without_counts_reports_empty_usage() -> None:
    async with make_client() as client:
        response = await client.post(
            "/execute",
            json={"model": "fake:latest", "prompt": "hi"},
            headers={AGENT_TOKEN_HEADER: TOKEN},
        )
    assert response.json()["usage"] == {}


async def test_a_closed_model_program_is_named_instead_of_a_bare_500() -> None:
    adapter = OllamaAdapter("http://127.0.0.1:9")  # nothing listens there
    app = create_app(adapter, token=TOKEN)
    headers = {AGENT_TOKEN_HEADER: TOKEN}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://agent") as client:
        assert (await client.get("/runtimes")).status_code == 401
        for path in ("/models", "/runtimes"):
            answer = await client.get(path, headers=headers)
            assert answer.status_code == 503, answer.text
            detail = answer.json()["detail"]
            assert detail["code"] == "runtime_not_answering"
            assert "Ollama isn't answering at http://127.0.0.1:9" in detail["message"]
    await adapter.aclose()


async def test_the_profile_carries_the_models_as_they_are_now() -> None:
    class Described(FakeAdapter):
        name = "ollama"

        async def describe(self) -> dict[str, Any]:
            return {"name": "ollama", "models": ["new:1b"], "details": [{"name": "new:1b"}]}

    cached = {"runtimes": [{"name": "ollama", "models": ["old:1b"]}, {"name": "other"}]}
    app = create_app(Described(), token=TOKEN, hardware=lambda refresh: cached)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://agent") as client:
        answer = await client.get("/hardware", headers={AGENT_TOKEN_HEADER: TOKEN})
    names = [(r["name"], r.get("models")) for r in answer.json()["runtimes"]]
    assert names == [("ollama", ["new:1b"]), ("other", None)]
