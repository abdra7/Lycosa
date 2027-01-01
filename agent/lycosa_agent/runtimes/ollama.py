"""Ollama runtime adapter over its local HTTP API."""

import asyncio
from typing import Any

import httpx

from lycosa_agent.netcheck import http_options
from lycosa_agent.runtimes.chat import RuntimeRequest, RuntimeResponse


def token_usage(prompt: Any, completion: Any) -> dict[str, int]:
    """OpenAI-style usage from the counts a runtime reported. One it left out stays
    out: the controller estimates it, and marks it as an estimate."""
    counts = {
        key: value
        for key, value in (("prompt_tokens", prompt), ("completion_tokens", completion))
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0
    }
    if len(counts) == 2:
        counts["total_tokens"] = counts["prompt_tokens"] + counts["completion_tokens"]
    return counts


def as_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


_SHOW_AT_ONCE = 4
_SHOW_SECONDS = 5


def _text(value: Any) -> str | None:
    return str(value)[:50] if value else None


class OllamaAdapter:
    name = "ollama"

    def __init__(self, base_url: str = "http://localhost:11434", timeout: float = 300) -> None:
        base_url = base_url.rstrip("/")
        self.url = base_url
        self.client = httpx.AsyncClient(
            base_url=base_url, timeout=timeout, **http_options(base_url)
        )

    async def list_models(self) -> list[str]:
        response = await self.client.get("/api/tags")
        response.raise_for_status()
        return [m["name"] for m in response.json().get("models", [])]

    async def describe(self) -> dict[str, Any]:
        """Its version and models, with what Ollama says about each one. What
        it doesn't say stays None (docs.ollama.com/api: /api/tags, /api/show)."""
        tags, version = await asyncio.gather(
            self.client.get("/api/tags", timeout=_SHOW_SECONDS), self._version()
        )
        tags.raise_for_status()
        entries = [m for m in tags.json().get("models", []) if m.get("name")]
        slots = asyncio.Semaphore(_SHOW_AT_ONCE)
        return {
            "name": self.name,
            "version": version,
            "models": [m["name"] for m in entries],
            "details": await asyncio.gather(*(self._details(m, slots) for m in entries)),
        }

    async def _version(self) -> str | None:
        try:
            response = await self.client.get("/api/version", timeout=_SHOW_SECONDS)
            return _text(response.json().get("version"))
        except (httpx.HTTPError, ValueError, AttributeError):
            return None

    async def _details(self, entry: dict[str, Any], slots: asyncio.Semaphore) -> dict[str, Any]:
        known = entry.get("details") or {}
        shown: dict[str, Any] = {}
        async with slots:
            try:
                response = await self.client.post(
                    "/api/show", json={"model": entry["name"]}, timeout=_SHOW_SECONDS
                )
                if response.is_success and isinstance(response.json(), dict):
                    shown = response.json()
            except (httpx.HTTPError, ValueError):
                pass
        facts = shown.get("model_info") or {}
        capabilities = shown.get("capabilities")
        return {
            "name": entry["name"],
            "size_bytes": entry.get("size"),
            "family": _text(known.get("family")),
            "parameters": _text(known.get("parameter_size")),
            "quantization": _text(known.get("quantization_level")),
            "context_length": next(
                (v for k, v in facts.items() if k.endswith(".context_length")), None
            ),
            "capabilities": [str(c) for c in capabilities] if capabilities else None,
            # Ollama lists models that run on another server beside the local ones
            "remote": bool(entry.get("remote_host") or shown.get("remote_host")),
        }

    async def pull_model(self, model: str) -> None:
        # weights are multi-GB downloads; don't inherit the short default timeout
        response = await self.client.post(
            "/api/pull", json={"name": model, "stream": False}, timeout=3600
        )
        response.raise_for_status()

    async def generate(self, model: str, prompt: str, options: dict[str, Any] | None = None) -> str:
        return (await self.generate_with_usage(model, prompt, options))[0]

    async def generate_with_usage(
        self, model: str, prompt: str, options: dict[str, Any] | None = None
    ) -> tuple[str, dict[str, int], str | None]:
        """The reply, Ollama's own token counts (empty when it reports none), and what the
        model thought, if it says it."""
        response = await self.client.post(
            "/api/generate",
            json={"model": model, "prompt": prompt, "stream": False, "options": options or {}},
        )
        response.raise_for_status()
        data = response.json()
        usage = token_usage(data.get("prompt_eval_count"), data.get("eval_count"))
        return data["response"], usage, as_text(data.get("thinking"))

    async def aclose(self) -> None:
        await self.client.aclose()

    async def complete(
        self, request: RuntimeRequest, credential: str | None = None
    ) -> RuntimeResponse:
        response = await self.client.post(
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
            usage=token_usage(data.get("prompt_eval_count"), data.get("eval_count")),
        )
