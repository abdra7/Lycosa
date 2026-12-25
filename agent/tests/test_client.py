import asyncio

import httpx
import pytest
import respx
from httpx import Response

from lycosa_agent.client import API_KEY_HEADER, ControllerClient
from lycosa_agent.runtimes.openai_compat import OpenAICompatibleAdapter

CONTROLLER = "http://controller:8000"


@respx.mock
async def test_register_sends_profile_and_key() -> None:
    route = respx.post(f"{CONTROLLER}/api/v1/nodes/register").mock(
        return_value=Response(201, json={"id": "abc", "recommended_role": "tool"})
    )
    client = ControllerClient(CONTROLLER, api_key="lyc_test_key")
    node = await client.register(
        "box", {"cpu_model": "x"}, agent_url="http://1.2.3.4:8010", agent_token="t" * 32
    )
    await client.aclose()

    assert node["id"] == "abc"
    request = route.calls.last.request
    assert request.headers[API_KEY_HEADER] == "lyc_test_key"
    body = request.read().decode()
    assert '"agent_url":"http://1.2.3.4:8010"' in body.replace(" ", "")


@respx.mock
async def test_heartbeat_posts_metrics() -> None:
    route = respx.post(f"{CONTROLLER}/api/v1/nodes/heartbeat").mock(
        return_value=Response(200, json={"status": "ok", "heartbeat_interval_seconds": 15})
    )
    client = ControllerClient(CONTROLLER, api_key="k")
    response = await client.heartbeat({"cpu_percent": 10, "ram_percent": 40})
    await client.aclose()

    assert response["heartbeat_interval_seconds"] == 15
    assert route.called


@respx.mock
async def test_heartbeat_raises_on_error_status() -> None:
    respx.post(f"{CONTROLLER}/api/v1/nodes/heartbeat").mock(return_value=Response(409))
    client = ControllerClient(CONTROLLER, api_key="k")
    try:
        with pytest.raises(httpx.HTTPStatusError):
            await client.heartbeat({"cpu_percent": 1, "ram_percent": 1})
    finally:
        await client.aclose()


class _ClosesIdleConnections:
    """A server that answers one request on a connection and is closing it when
    the next one arrives. uvicorn does this 5 seconds after its last answer, so
    a request sent at that moment is lost."""

    def __init__(self) -> None:
        self.answered: list[str] = []
        self.lost: list[str] = []

    async def __aenter__(self) -> "_ClosesIdleConnections":
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        return self

    async def __aexit__(self, *_: object) -> None:
        self._server.close()

    async def _request(self, reader: asyncio.StreamReader) -> str | None:
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
        except asyncio.IncompleteReadError:
            return None
        lengths = [
            int(line.split(":")[1])
            for line in head.split("\r\n")
            if line.lower().startswith("content-length:")
        ]
        await reader.readexactly(sum(lengths))
        return head.split(" HTTP/")[0]

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            first = await self._request(reader)
            if first is None:
                return
            body = b'{"status": "ok", "version": "0.7.0", "id": "node-1", "data": []}'
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                b"Content-Length: %d\r\n\r\n%s" % (len(body), body)
            )
            await writer.drain()
            self.answered.append(first)
            second = await self._request(reader)
            if second is not None:
                self.lost.append(second)
        finally:
            writer.close()


async def test_registering_never_uses_a_connection_the_controller_is_closing() -> None:
    # finding the model programs takes seconds, so the controller may be closing
    # the connection of the first request when the registration is sent
    async with _ClosesIdleConnections() as server:
        client = ControllerClient(server.url, api_key="k")
        try:
            await client.identify()
            node = await client.register("box", {})
            await client.heartbeat({"cpu_percent": 1, "ram_percent": 1})
        finally:
            await client.aclose()

    assert node["id"] == "node-1"
    assert server.lost == []
    assert server.answered == [
        "GET /healthz",
        "POST /api/v1/nodes/register",
        "POST /api/v1/nodes/heartbeat",
    ]


async def test_a_task_never_uses_a_connection_the_model_program_is_closing() -> None:
    # vLLM and LiteLLM run on uvicorn too
    async with _ClosesIdleConnections() as server:
        adapter = OpenAICompatibleAdapter(f"{server.url}/v1")
        try:
            await adapter.list_models()
            await adapter.list_models()
        finally:
            await adapter.aclose()

    assert server.lost == []
    assert len(server.answered) >= 2
