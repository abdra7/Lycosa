"""Ollama runtime adapter over its local HTTP API."""

from typing import Any

import httpx

from lycosa_agent.netcheck import direct_mounts
from lycosa_agent.runtimes.chat import RuntimeRequest, RuntimeResponse


def token_usage(prompt: Any, completion: Any) -> dict[str, int]:
    """OpenAI-style usage from counts a runtime reported; nothing is estimated."""
    counts = {
        key: value
        for key, value in (("prompt_tokens", prompt), ("completion_tokens", completion))
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0
    }
    if len(counts) == 2:
        counts["total_tokens"] = counts["prompt_tokens"] + counts["completion_tokens"]
    return counts


class OllamaAdapter:
    name = "ollama"

    def __init__(self, base_url: str = "http://localhost:11434", timeout: float = 300) -> None:
        base_url = base_url.rstrip("/")
        # never through the system proxy when Ollama runs on this computer
        self._client = httpx.AsyncClient(
            base_url=base_url, timeout=timeout, mounts=direct_mounts(base_url)
        )

    async def list_models(self) -> list[str]:
        response = await self._client.get("/api/tags")
        response.raise_for_status()
        return [m["name"] for m in response.json().get("models", [])]

    async def pull_model(self, model: str) -> None:
        # weights are multi-GB downloads; don't inherit the short default timeout
        response = await self._client.post(
            "/api/pull", json={"name": model, "stream": False}, timeout=3600
        )
        response.raise_for_status()

    async def generate(self, model: str, prompt: str, options: dict[str, Any] | None = None) -> str:
        return (await self.generate_with_usage(model, prompt, options))[0]

    async def generate_with_usage(
        self, model: str, prompt: str, options: dict[str, Any] | None = None
    ) -> tuple[str, dict[str, int]]:
        """The reply and Ollama's own token counts (empty when it reports none)."""
        response = await self._client.post(
            "/api/generate",
            json={"model": model, "prompt": prompt, "stream": False, "options": options or {}},
        )
        response.raise_for_status()
        data = response.json()
        return data["response"], token_usage(data.get("prompt_eval_count"), data.get("eval_count"))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def complete(
        self, request: RuntimeRequest, credential: str | None = None
    ) -> RuntimeResponse:
        response = await self._client.post(
            "/api/chat",
            json={
                "model": request.model.removeprefix("ollama/"),
                "messages": [m.model_dump() for m in request.messages],
                "stream": False,
                "options": {"temperature": request.temperature, "num_predict": request.max_tokens},
            },
        )
        response.raise_for_status()
        data = response.json()
        return RuntimeResponse(
            output=data["message"]["content"],
            provider=self.name,
            model=request.model,
            usage={
                "input_tokens": data.get("prompt_eval_count", 0),
                "output_tokens": data.get("eval_count", 0),
            },
        )
