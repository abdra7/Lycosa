"""One adapter for every program that speaks the OpenAI API: LM Studio,
llama.cpp, vLLM, SGLang, LocalAI, Jan, LiteLLM, ClawRouter and any other
address the owner gives. What a program tells beyond the model's name is read
from its own documented replies; the rest stays unknown.
"""

import json
from typing import Any
from urllib.parse import urlsplit

import httpx

from lycosa_agent.netcheck import fresh_connections, http_options
from lycosa_agent.runtimes.chat import RuntimeRequest, RuntimeResponse
from lycosa_agent.runtimes.ollama import as_text, token_usage

ASK_SECONDS = 5
MAX_REPLY_BYTES = 4 * 1024 * 1024
MAX_MODELS = 200

# programs whose models can answer on somebody else's servers
FORWARDERS = {"litellm", "clawrouter"}


class ServerError(Exception):
    """Why a model program can't be used, in words for its owner. Never holds
    the key."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def fetch(
    client: httpx.AsyncClient, url: str, *, key: str = "", seconds: float = ASK_SECONDS
) -> httpx.Response:
    """GET with a limit on the reply's size: the program that answers may not
    be the one expected."""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with client.stream("GET", url, headers=headers, timeout=seconds) as response:
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > MAX_REPLY_BYTES:
                raise ServerError("not_a_model_server", f"{url} sent far more than a model list.")
        # the headers of the encoded body no longer fit the decoded one
        kept = {k: response.headers.get(k, "") for k in ("server", "content-type")}
        return httpx.Response(
            response.status_code, headers=kept, content=bytes(body), request=response.request
        )


def as_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except (ValueError, UnicodeDecodeError):
        return None


def entries(data: Any, key: str = "data") -> list[dict[str, Any]] | None:
    """The models of an OpenAI-style list; None when it isn't one."""
    found = data.get(key) if isinstance(data, dict) else None
    if not isinstance(found, list):
        return None
    return [m for m in found if isinstance(m, dict)]


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _text(value: Any) -> str | None:
    return str(value)[:50] if isinstance(value, (str, int, float)) and value != "" else None


def _parameters(count: Any) -> str | None:
    """8030261248 -> "8.0B", as Ollama writes it."""
    number = _count(count)
    if number is None:
        return None
    return f"{number / 1e9:.1f}B" if number >= 1e9 else f"{number / 1e6:.0f}M"


def _details(name: str, **known: Any) -> dict[str, Any]:
    return {
        "name": name,
        "size_bytes": None,
        "family": None,
        "parameters": None,
        "quantization": None,
        "context_length": None,
        "capabilities": None,
        "remote": False,
        **known,
    }


def _lmstudio(m: dict[str, Any]) -> dict[str, Any] | None:
    """docs: lmstudio.ai/docs/developer/rest/list (GET /api/v1/models)."""
    if not m.get("key"):
        return None
    can = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}
    kind = m.get("type")
    abilities = [str(kind)] if kind else None
    if kind == "llm":
        abilities = ["completion"]
        abilities += ["tools"] if can.get("trained_for_tool_use") else []
        abilities += ["vision"] if can.get("vision") else []
        abilities += ["thinking"] if can.get("reasoning") else []
    quantization = m.get("quantization") if isinstance(m.get("quantization"), dict) else {}
    return _details(
        str(m["key"]),
        size_bytes=_count(m.get("size_bytes")),
        family=_text(m.get("architecture")),
        parameters=_text(m.get("params_string")),
        quantization=_text(quantization.get("name")),
        context_length=_count(m.get("max_context_length")),
        capabilities=abilities,
    )


def _openai_model(m: dict[str, Any], kind: str) -> dict[str, Any] | None:
    """One entry of GET /v1/models, with what this program adds to it."""
    if not m.get("id"):
        return None
    name = str(m["id"])
    if kind == "llamacpp":
        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        shape = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
        output = shape.get("output_modalities")
        return _details(
            name,
            size_bytes=_count(meta.get("size")),
            parameters=_parameters(meta.get("n_params")),
            quantization=_text(meta.get("ftype")),
            context_length=_count(m.get("context_length")) or _count(meta.get("n_ctx")),
            # its README: "text" says nothing, but a list without it means
            # the model can't write text
            capabilities=[str(o) for o in output]
            if isinstance(output, list) and output and "text" not in output
            else None,
        )
    if kind in ("vllm", "sglang"):
        return _details(name, context_length=_count(m.get("max_model_len")))
    if kind == "jan":
        # Jan lists the models of cloud providers beside its own
        return _details(name, remote=m.get("owned_by") == "remote")
    if kind == "clawrouter":
        abilities = ["completion"]
        abilities += ["tools"] if m.get("tool_calling") else []
        abilities += ["vision"] if m.get("vision") else []
        abilities += ["thinking"] if m.get("reasoning") else []
        return _details(
            name,
            context_length=_count(m.get("context_window")),
            capabilities=abilities,
            remote=True,
        )
    return _details(name)


def _localai(m: dict[str, Any]) -> dict[str, Any] | None:
    """GET /v1/models/capabilities, LocalAI's own superset of the list."""
    if not m.get("id"):
        return None
    said = m.get("capabilities")
    abilities = None
    if isinstance(said, list) and said:
        names = {"chat": "completion", "embeddings": "embedding"}
        abilities = [names.get(str(c), str(c)) for c in said][:50]
    return _details(
        str(m["id"]), context_length=_count(m.get("context_size")), capabilities=abilities
    )


class OpenAICompatibleAdapter:
    def __init__(
        self,
        base_url: str,
        *,
        kind: str = "openai_compatible",
        label: str = "",
        key: str = "",
        remote: bool = False,
        timeout: float = 300,
    ) -> None:
        self.url = base_url.rstrip("/")  # ends with the API's path, such as /v1
        parts = urlsplit(self.url)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.kind = self.name = kind
        self.label = label or "The model program"
        self.key = key
        self.remote = remote  # nothing it runs counts as local
        self.client = httpx.AsyncClient(
            timeout=timeout, limits=fresh_connections(), **http_options(self.url)
        )

    async def _get(self, url: str) -> Any:
        """The JSON of an answer, or why there is none."""
        try:
            response = await fetch(self.client, url, key=self.key)
        except httpx.HTTPError:
            raise self._not_answering() from None
        self._check(response)
        return as_json(response)

    def _not_answering(self) -> ServerError:
        return ServerError(
            "runtime_not_answering",
            f"{self.label} isn't answering at {self.origin}. "
            "Start it on that computer, then try again.",
        )

    def _check(self, response: httpx.Response) -> None:
        if response.is_success:
            return
        if response.status_code in (401, 403):
            if self.key:
                raise ServerError(
                    "wrong_key", f"{self.label} at {self.origin} doesn't accept the key it has."
                )
            raise ServerError(
                "needs_key",
                f"{self.label} at {self.origin} asks for a key. On that computer, run: "
                f"lycosa-agent run --local-server {self.url} YOUR-KEY",
            )
        said = self._reason(as_json(response))
        raise ServerError(
            "runtime_error",
            f"{self.label} answered with an error ({response.status_code})"
            + (f": {said}" if said else "."),
        )

    def _reason(self, data: Any) -> str:
        """The error text the OpenAI API and its followers use, without the key."""
        error = data.get("error") if isinstance(data, dict) else None
        text = error.get("message") if isinstance(error, dict) else error
        if not isinstance(text, str) and isinstance(data, dict):
            text = data.get("message") or data.get("detail")
        if not isinstance(text, str):
            return ""
        text = " ".join(text.split())[:500]
        return text.replace(self.key, "[key]") if self.key else text

    async def _list(self) -> list[dict[str, Any]]:
        found = entries(await self._get(f"{self.url}/models"))
        if found is None:
            raise ServerError(
                "not_a_model_server", f"{self.url} answers, but not with a list of models."
            )
        return found[:MAX_MODELS]

    async def list_models(self) -> list[str]:
        if self.kind == "lmstudio":
            return [d["name"] for d in await self._all_details()]
        return [str(m["id"]) for m in await self._list() if m.get("id")]

    async def _all_details(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any] | None] | None = None
        try:  # its own list tells more; older versions don't have it
            if self.kind == "lmstudio":
                own = entries(await self._get(f"{self.origin}/api/v1/models"), "models")
                found = [_lmstudio(m) for m in own] if own is not None else None
            elif self.kind == "localai":
                own = entries(await self._get(f"{self.url}/models/capabilities"))
                found = [_localai(m) for m in own] if own is not None else None
        except ServerError as exc:
            if exc.code != "runtime_error":
                raise
        if found is None:
            found = [_openai_model(m, self.kind) for m in await self._list()]
        details = {d["name"]: d for d in found if d is not None}
        for d in details.values():
            d["remote"] = d["remote"] or self.remote
        return list(details.values())[:MAX_MODELS]

    async def describe(self) -> dict[str, Any]:
        details = await self._all_details()
        return {
            "name": self.name,
            "version": await self._version(),
            "models": [d["name"] for d in details],
            "details": details,
        }

    async def _version(self) -> str | None:
        path = {"vllm": "/version", "localai": "/.well-known/localai.json"}.get(self.kind)
        if path is None:
            return None
        try:
            data = await self._get(self.origin + path)
        except ServerError:
            return None
        return _text(data.get("version")) if isinstance(data, dict) else None

    async def pull_model(self, model: str) -> None:
        raise ServerError("cant_install", f"Lycosa doesn't install models in {self.label}.")

    async def _chat(self, body: dict[str, Any]) -> tuple[str, dict[str, int], str | None]:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        try:
            response = await self.client.post(
                f"{self.url}/chat/completions", json={**body, "stream": False}, headers=headers
            )
        except httpx.ConnectError:
            raise self._not_answering() from None
        except httpx.TimeoutException:
            raise ServerError("timeout", f"{self.label} took too long to answer.") from None
        except httpx.HTTPError:
            raise ServerError(
                "runtime_error", f"{self.label} closed the connection before it answered."
            ) from None
        self._check(response)
        try:
            data = response.json()
            message = data["choices"][0]["message"]
            text = message.get("content")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError):
            raise ServerError(
                "runtime_error", f"{self.label} sent an answer Lycosa can't read."
            ) from None
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        counts = token_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        thought = as_text(message.get("reasoning_content")) or as_text(message.get("reasoning"))
        return text or "", counts, thought

    async def generate_with_usage(
        self, model: str, prompt: str, options: dict[str, Any] | None = None
    ) -> tuple[str, dict[str, int], str | None]:
        body: dict[str, Any] = {"model": model, "messages": [{"role": "user", "content": prompt}]}
        # Lycosa's options carry Ollama's names; these mean the same here
        same = {"temperature": "temperature", "top_p": "top_p", "seed": "seed", "stop": "stop"}
        same["num_predict"] = "max_tokens"
        for name, value in (options or {}).items():
            if name in same and value is not None and not (name == "num_predict" and value < 1):
                body[same[name]] = value
        return await self._chat(body)

    async def generate(self, model: str, prompt: str, options: dict[str, Any] | None = None) -> str:
        return (await self.generate_with_usage(model, prompt, options))[0]

    async def complete(
        self, request: RuntimeRequest, credential: str | None = None
    ) -> RuntimeResponse:
        output, usage, _ = await self._chat(
            {
                "model": request.model,
                "messages": [m.model_dump() for m in request.messages],
                "temperature": request.temperature,
                "max_tokens": request.max_tokens,
            }
        )
        return RuntimeResponse(output=output, provider=self.name, model=request.model, usage=usage)

    async def aclose(self) -> None:
        await self.client.aclose()
