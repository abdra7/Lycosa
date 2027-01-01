"""The proxy settings of the computer (Sprint 25). httpx refuses a NO_PROXY with
brackets ("Invalid port"), and then a client for any address."""

import asyncio
import os

import httpx
import pytest
import respx

from app.core.config import get_settings
from app.core.proxy import http_options
from app.schemas.task import TaskCreate
from app.services import node_link, openrouter
from app.services.knowledge import store
from tests.test_node_link import TOKEN, FakeAgent


@pytest.fixture(autouse=True)
def exceptions(request, monkeypatch):
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("NO_PROXY", getattr(request, "param", "localhost,[::1]"))


any_list = pytest.mark.parametrize(
    "exceptions", ["localhost,[::1]", "localhost,::1"], indirect=True
)


@pytest.fixture
async def vectors(monkeypatch):
    """A stand-in for Qdrant on this computer; counts who came."""
    came = []

    async def answer(reader, writer):
        came.append(await reader.readuntil(b"\r\n\r\n"))
        body = b'{"result": {"exists": true}, "status": "ok", "time": 0}'
        head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
        writer.write(head + b"Content-Length: %d\r\n\r\n%s" % (len(body), body))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(get_settings(), "qdrant_url", f"http://localhost:{port}")
    store.set_qdrant(None)
    yield came
    await store.get_qdrant().close()
    store.set_qdrant(None)
    server.close()


@any_list
async def test_an_agent_is_reached():
    with FakeAgent(**{"/models": (200, ["m"])}) as agent:
        target = node_link.AgentTarget("a", agent.url, TOKEN)
        assert await node_link.call(target, "GET", "/models") == ["m"]


@any_list
async def test_knowledge_is_reached(vectors):
    assert await store.get_qdrant().collection_exists("notes")


async def test_knowledge_on_this_computer_never_goes_to_the_proxy(vectors, monkeypatch):
    """Without a list of exceptions httpx sends even localhost there."""
    monkeypatch.delenv("NO_PROXY")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    assert await store.get_qdrant().collection_exists("notes")


@any_list
async def test_openrouter_is_reached(monkeypatch):
    monkeypatch.setattr(openrouter, "provider_key", lambda _: "a-key")
    said = {"choices": [{"message": {"content": "4"}, "finish_reason": "stop"}]}
    with respx.mock as mock:
        mock.post(openrouter.ENDPOINT).mock(return_value=httpx.Response(200, json=said))
        answer = await openrouter.complete(TaskCreate(prompt="2+2", provider="openrouter"), "2+2")
    assert answer.get("output") == "4", answer


async def test_a_proxy_address_that_cannot_be_read_is_said(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://me:pa55word@proxy.lan:80x")
    monkeypatch.setattr(openrouter, "provider_key", lambda _: "a-key")
    answer = await openrouter.complete(TaskCreate(prompt="2+2", provider="openrouter"), "2+2")
    assert "error" in answer and "pa55word" not in str(answer)


def test_an_address_elsewhere_keeps_the_proxy(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "example.com,[fd00::5]")
    monkeypatch.setenv("HTTP_PROXY", "proxy.lan:3128")
    monkeypatch.setenv("ALL_PROXY", "http://other.lan:3128")
    for address, proxy in {
        "http://qdrant.lan:6333": "http://proxy.lan:3128",
        "https://qdrant.lan:6333": "http://other.lan:3128",
        "http://127.0.0.1:6333": None,
        "http://example.com": None,
        "http://[fd00::5]:6333": None,
        "http://[fd00::6]:6333": "http://proxy.lan:3128",
    }.items():
        assert http_options(address)["proxy"] == proxy, address
