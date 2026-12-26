"""One chat call of the controller, passed on to a program that runs models here
(Sprint 18, phase 3d).

The controller already speaks both ways of calling a model, Ollama's and
OpenAI's, with tools, streaming and token counts. So the agent adds none of its
own: it opens exactly one path of a program that its owner lets Lycosa use, for
one model, and passes the answer back as it comes. The program's key is added
here and never leaves this computer.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

import httpx

from lycosa_agent.runtimes.local import LocalModels, LocalServer
from lycosa_agent.runtimes.openai_compat import OpenAICompatibleAdapter, ServerError

MAX_BODY_BYTES = 32 * 1024 * 1024  # a conversation with pictures
# reading a long prompt can take a small computer minutes before the first word
ANSWER_SECONDS = 1800.0
GONE_CHECK_SECONDS = 0.5
T = TypeVar("T")

# how the controller calls a program, and the path that is
PATHS = {"ollama": "/api/chat", "openai": "/chat/completions"}


def api_of(server: LocalServer) -> str:
    return "openai" if isinstance(server.adapter, OpenAICompatibleAdapter) else "ollama"


def read_body(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BODY_BYTES:
        raise ServerError("too_large", "The conversation is too large for one call.")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not body["model"]:
        raise ServerError("bad_request", "A chat call needs a JSON body that names a model.")
    return body


class Passed:
    """An answer on its way back: its status and type, then its bytes."""

    def __init__(self, response: httpx.Response) -> None:
        self._response = response
        self.status = response.status_code
        self.media_type = response.headers.get("content-type", "application/json")

    async def chunks(self) -> AsyncIterator[bytes]:
        async for chunk in self._response.aiter_bytes():
            yield chunk

    async def close(self) -> None:
        """Also when the controller hangs up: the program then stops working."""
        await self._response.aclose()


async def unless_gone(work: Awaitable[T], gone: Callable[[], Awaitable[bool]]) -> T | None:
    """What `work` returns. None when the controller hung up first; `work` is
    cancelled then, so the model program stops too."""
    working = asyncio.ensure_future(work)
    try:
        while not (await asyncio.wait({working}, timeout=GONE_CHECK_SECONDS))[0]:
            if await gone():
                return None
        return working.result()
    finally:
        if not working.done():
            working.cancel()
            await asyncio.gather(working, return_exceptions=True)


async def pass_on(
    models: LocalModels,
    runtime: str,
    api: str,
    body: dict[str, Any],
    *,
    local_only: bool,
    gone: Callable[[], Awaitable[bool]],
) -> Passed | None:
    """Send `body` to that program. None when the controller hung up first."""
    model = body["model"]
    server = await models.server_for(model, runtime)
    if api != api_of(server):
        raise ServerError("bad_request", f"{server.label} is called another way.")
    if model not in server.models:
        await models.refresh()  # installed since the last look
        if model not in server.models:
            raise ServerError("unknown_model", f"{server.label} doesn't have {model} now.")
    if local_only and server.remote(model):
        raise ServerError(
            "leaves_computer", f"{model} can answer on somebody else's servers, not only here."
        )
    key = getattr(server.adapter, "key", "")
    client: httpx.AsyncClient = server.adapter.client
    request = client.build_request(
        "POST",
        f"{server.adapter.url}{PATHS[api]}",
        json=body,
        headers={"Authorization": f"Bearer {key}"} if key else {},
        timeout=httpx.Timeout(ANSWER_SECONDS, connect=10.0),
    )
    try:
        response = await unless_gone(client.send(request, stream=True), gone)
        return None if response is None else Passed(response)
    except httpx.ConnectError:
        raise ServerError(
            "runtime_not_answering",
            f"{server.label} isn't answering. Start it on that computer, then try again.",
        ) from None
    except httpx.TimeoutException:
        raise ServerError("timeout", f"{server.label} took too long to answer.") from None
    except httpx.HTTPError:
        raise ServerError(
            "runtime_error", f"{server.label} closed the connection before it answered."
        ) from None
