"""Which model program answers at an address, told by its reply and never by
its port: llama.cpp and LocalAI share 8080, and vLLM's 8000 is the Lycosa
controller's too. No key is sent unless the owner gave one for that address.

The signs were read in each program's own source or documentation (2026-12-24).
"""

import httpx

from lycosa_agent.netcheck import direct_mounts
from lycosa_agent.runtimes.openai_compat import ServerError, as_json, entries, fetch

IDENTIFY_SECONDS = 3
UNKNOWN = "openai_compatible"  # speaks the OpenAI API, but doesn't say what it is


class _Address:
    """Asks an address, each path once."""

    def __init__(self, client: httpx.AsyncClient, origin: str, key: str) -> None:
        self._client, self._origin, self._key = client, origin, key
        self._seen: dict[str, httpx.Response | None] = {}

    async def get(self, path: str) -> httpx.Response | None:
        if path not in self._seen:
            try:
                self._seen[path] = await fetch(
                    self._client, self._origin + path, key=self._key, seconds=IDENTIFY_SECONDS
                )
            except (httpx.ConnectError, httpx.ConnectTimeout):
                raise
            except (httpx.HTTPError, ServerError):
                self._seen[path] = None
        return self._seen[path]

    async def json(self, path: str) -> object:
        response = await self.get(path)
        return as_json(response) if response is not None and response.is_success else None


async def identify(origin: str, *, key: str = "", path: str = "/v1") -> tuple[str, bool] | None:
    """(program, whether it asks for a key) or None when no model program
    answers there. Raises httpx.ConnectError when nothing listens."""
    async with httpx.AsyncClient(mounts=direct_mounts(origin)) as client:
        ask = _Address(client, origin, key)
        listed = await ask.get(f"{path}/models")
        locked = listed is not None and listed.status_code in (401, 403)
        models = entries(as_json(listed)) if listed is not None and listed.is_success else None
        owners = {str(m.get("owned_by")) for m in models or []}

        if listed is not None and listed.headers.get("server", "").startswith("llama.cpp"):
            return "llamacpp", locked
        for owner, kind in (("llamacpp", "llamacpp"), ("vllm", "vllm"), ("sglang", "sglang")):
            if owner in owners:
                return kind, False
        if listed is None or listed.status_code >= 500 or (models is None and not locked):
            # still loading, or no OpenAI API at all: only Ollama has another one
            return ("ollama", False) if await _is_ollama(ask) else None

        # before Ollama: LocalAI answers like Ollama too
        known = await ask.json("/.well-known/localai.json")
        if isinstance(known, dict) and "endpoints" in known and "version" in known:
            return "localai", locked
        if await _is_ollama(ask):
            return "ollama", False
        own = entries(await ask.json("/api/v1/models"), "models")
        if own is not None and all("key" in m and "type" in m for m in own):
            return "lmstudio", locked
        older = entries(await ask.json("/api/v0/models"))
        if older and all("type" in m and "state" in m for m in older):
            return "lmstudio", locked
        if await ask.json("/health/liveliness") == "I'm alive!":
            return "litellm", locked
        health = await ask.json("/health")
        if isinstance(health, dict) and {"authMode", "paymentChain", "wallet"} & set(health):
            return "clawrouter", locked
        if owners <= {"llama.cpp", "mlx", "remote"}:
            spec = await ask.json("/openapi.json")
            info = spec.get("info") if isinstance(spec, dict) else None
            if isinstance(info, dict) and str(info.get("title", "")).startswith("Jan "):
                return "jan", locked
        refused = as_json(listed)
        if locked and refused == {"error": "Unauthorized"}:
            version = await ask.json("/version")  # the only sign vLLM gives without its key
            if isinstance(version, dict) and set(version) == {"version"}:
                return "vllm", True
        return UNKNOWN, locked


async def _is_ollama(ask: _Address) -> bool:
    root = await ask.get("/")
    return root is not None and root.is_success and root.text.strip() == "Ollama is running"
