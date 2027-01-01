"""Each way a connection can fail gets its own reason (Sprint 18).

Real sockets, so the reasons come from what this operating system reports.
"""

import contextlib
import os
import socket
import ssl
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import trustme

from lycosa_agent import netcheck
from lycosa_agent.client import ControllerClient
from lycosa_agent.netcheck import Problem, check_key, explain, parse_controller_url
from tests.fake_controller import GOOD_KEY, FakeController, envelope


async def problem_of(url: str, call: str = "identify", *args) -> Problem:
    client = ControllerClient(url, GOOD_KEY)
    try:
        with pytest.raises(Exception) as caught:
            await getattr(client, call)(*args)
    finally:
        await client.aclose()
    return explain(caught.value, client.url, registered=call == "heartbeat")


@contextlib.contextmanager
def raw_server(handle, context: ssl.SSLContext | None = None):
    """A socket that accepts and lets `handle` do what it wants."""
    server = socket.create_server(("127.0.0.1", 0))

    def loop():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with contextlib.suppress(OSError), conn:
                handle(context.wrap_socket(conn, server_side=True) if context else conn)

    threading.Thread(target=loop, daemon=True).start()
    try:
        yield server.getsockname()[1]
    finally:
        server.close()


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- transport ---------------------------------------------------------------------


async def test_refused():
    problem = await problem_of(f"http://127.0.0.1:{closed_port()}")
    assert problem.code == "refused" and problem.retry
    assert "always means this computer itself" in problem.next_step


async def test_unknown_name():
    problem = await problem_of("http://no-such-computer.invalid:8000")
    assert problem.code == "unknown_name" and problem.retry
    assert "no-such-computer.invalid" in problem.message


async def test_no_answer_is_never_an_empty_reason(monkeypatch):
    # 192.0.2.0/24 is reserved for documentation: nothing ever answers there
    monkeypatch.setattr(netcheck.urllib.request, "getproxies", dict)
    client = httpx.AsyncClient(timeout=0.5)
    with pytest.raises(httpx.HTTPError) as caught:
        await client.get("http://192.0.2.1:8000/healthz")
    await client.aclose()
    problem = explain(caught.value, "http://192.0.2.1:8000")
    if problem.code == "no_route":
        pytest.skip("this computer has no network")
    assert problem.code == "no_answer" and problem.retry
    assert "http://192.0.2.1:8000" in problem.message
    assert "8000" in problem.next_step and "new address" in problem.next_step


async def test_accepts_but_never_answers():
    done = threading.Event()
    with raw_server(lambda conn: done.wait(5)) as port:
        client = ControllerClient(f"http://127.0.0.1:{port}", GOOD_KEY)
        client._client.timeout = httpx.Timeout(0.3)
        with pytest.raises(httpx.HTTPError) as caught:
            await client.identify()
        done.set()
        await client.aclose()
    problem = explain(caught.value, client.url)
    assert problem.code == "no_answer" and "accepted the connection" in problem.message


async def test_connection_cut():
    with raw_server(lambda conn: conn.recv(1000)) as port:
        problem = await problem_of(f"http://127.0.0.1:{port}")
    assert problem.code == "dropped" and problem.retry


async def test_untrusted_certificate():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    trustme.CA().issue_cert("127.0.0.1").configure_cert(context)
    with raw_server(lambda conn: conn.recv(1000), context) as port:
        problem = await problem_of(f"https://127.0.0.1:{port}")
    assert problem.code == "tls" and not problem.retry
    assert "certificate" in problem.message


async def test_https_address_of_a_plain_server():
    with FakeController() as controller:
        problem = await problem_of(controller.url.replace("http://", "https://"))
    assert problem.code == "tls" and "http://" in problem.next_step


# --- who answers -------------------------------------------------------------------


async def test_another_program_never_receives_the_key():
    with FakeController() as other:
        other.answers["/healthz"] = (200, b"<html>printer</html>")
        problem = await problem_of(other.url)
        assert [key for _, key in other.keys_seen] == [None]
    assert problem.code == "not_lycosa" and not problem.retry


async def test_the_address_of_an_agent_is_recognised():
    with FakeController() as agent:
        agent.answers["/healthz"] = (200, {"status": "ok"})
        problem = await problem_of(agent.url)
    assert problem.code == "not_lycosa" and "agent" in problem.message


async def test_a_reverse_proxy_that_hides_healthz_is_accepted():
    with FakeController() as controller:
        controller.answers["/healthz"] = (404, b"nginx")
        client = ControllerClient(controller.url, GOOD_KEY)
        info = await client.identify()
        await client.aclose()
        assert [key for _, key in controller.keys_seen] == [None, None]
    assert info.version is None


@pytest.mark.parametrize(
    "status,body,code",
    [
        (401, envelope("unauthorized", "Invalid API key"), "bad_key"),
        (401, b"<html>sign in</html>", "not_lycosa"),
        (403, envelope("forbidden", "Requires role"), "wrong_key_type"),
        (404, b"nothing here", "not_lycosa"),
        (422, envelope("validation_error", "bad"), "rejected"),
        (429, envelope("rate_limited", "slow down"), "controller_error"),
        (500, envelope("internal_error", "oops"), "controller_error"),
        (502, b"bad gateway", "controller_error"),
    ],
)
async def test_answers_to_a_registration(status, body, code):
    with FakeController() as controller:
        controller.answers["/api/v1/nodes/register"] = (status, body)
        problem = await problem_of(controller.url, "register", "box", {})
    assert problem.code == code
    assert problem.retry is (code == "controller_error")


@pytest.mark.parametrize(
    "status,body,code",
    [
        (409, envelope("conflict", "register first"), "removed"),
        (404, envelope("not_found", "Node not found"), "removed"),
        (401, envelope("unauthorized", "Invalid API key"), "bad_key"),
        (404, b"another program took the port", "not_lycosa"),
        (503, b"starting", "controller_error"),
    ],
)
async def test_answers_to_a_heartbeat(status, body, code):
    with FakeController() as controller:
        controller.answers["/api/v1/nodes/heartbeat"] = (status, body)
        assert (await problem_of(controller.url, "heartbeat", {})).code == code


# --- what the user typed -----------------------------------------------------------


@pytest.mark.parametrize(
    "typed,used",
    [
        ("http://192.168.1.10:8000", "http://192.168.1.10:8000"),
        (" 192.168.1.10:8000/ ", "http://192.168.1.10:8000"),
        ("controller.lan:8000", "http://controller.lan:8000"),
        ("https://lycosa.example/base", "https://lycosa.example/base"),
        ("http://[fe80::1]:8000", "http://[fe80::1]:8000"),
    ],
)
def test_addresses_people_type(typed, used):
    assert parse_controller_url(typed) == used


@pytest.mark.parametrize(
    "typed",
    ["", "http://", "ftp://x:1", "http://x:notaport", "http://x:99999", "http://0.0.0.0:8000"]
    + ["http://user:pa55word@x:8000", "http://x:8000?a=b", "http://[bad:8000"],
)
def test_addresses_that_cannot_work(typed):
    with pytest.raises(Problem) as caught:
        parse_controller_url(typed)
    assert caught.value.code == "bad_address"
    assert "pa55word" not in caught.value.text()


def test_a_complete_key_passes_with_spaces_around_it():
    assert check_key(f"  {GOOD_KEY}\r\n") == GOOD_KEY


@pytest.mark.parametrize(
    "key,code",
    [
        ("", "missing_key"),
        (GOOD_KEY[:-3], "damaged_key"),
        (GOOD_KEY.replace("_", "-"), "damaged_key"),
        (GOOD_KEY + "x", "damaged_key"),
        (GOOD_KEY.upper(), "damaged_key"),
    ],
)
def test_keys_that_cannot_work(key, code):
    with pytest.raises(Problem) as caught:
        check_key(key)
    assert caught.value.code == code
    assert not key or key not in caught.value.text()


# --- proxies -----------------------------------------------------------------------


@pytest.fixture
def system_proxy(monkeypatch):
    """A proxy set in the system, as httpx and urllib read it."""
    port = closed_port()
    found = {"http": f"http://me:pa55word@127.0.0.1:{port}"}
    monkeypatch.setattr("urllib.request.getproxies", lambda: dict(found))
    monkeypatch.setattr("httpx._utils.getproxies", lambda: dict(found))
    monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: host == "excepted.lan")
    return f"127.0.0.1:{port}"


async def test_this_computers_own_addresses_skip_the_proxy(system_proxy):
    from lycosa_agent.probes.env import HostEnv
    from lycosa_agent.runtimes.ollama import OllamaAdapter

    with FakeController() as local:
        local.answers["/api/tags"] = (200, {"models": [{"name": "m:1b"}]})
        for host in ("127.0.0.1", "localhost"):
            url = f"http://{host}:{local.port}"
            adapter = OllamaAdapter(url)
            assert await adapter.list_models() == ["m:1b"]
            await adapter.aclose()
            assert HostEnv().http_json(f"{url}/api/tags") == {"models": [{"name": "m:1b"}]}


async def test_a_failure_behind_a_proxy_mentions_it(system_proxy):
    problem = await problem_of("http://controller.lan:8000")
    assert system_proxy in problem.next_step
    assert "pa55word" not in problem.text()


def test_the_proxys_exceptions_are_respected(system_proxy):
    assert netcheck.proxy_for("http://excepted.lan:8000") is None
    assert netcheck.proxy_for("http://controller.lan:8000") == system_proxy


@pytest.fixture(params=["localhost,[::1]", "localhost,::1", "fd00::5,[fd00::6]"])
def exceptions(request, monkeypatch):
    """NO_PROXY as people write it. httpx refuses one with brackets ("Invalid port"),
    and then a client for any address."""
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("NO_PROXY", request.param)
    return request.param


async def every_client(address: str) -> None:
    """Each client of the agent asks `address`, where a model program answers too."""
    from lycosa_agent.probes.env import HostEnv
    from lycosa_agent.runtimes.identify import identify
    from lycosa_agent.runtimes.ollama import OllamaAdapter
    from lycosa_agent.runtimes.openai_compat import OpenAICompatibleAdapter
    from lycosa_agent.web_search import _plain
    from lycosa_agent.workspace.mcp_client import HttpLink

    controller = ControllerClient(address, GOOD_KEY)
    assert (await controller.identify()).version == "0.7.0"
    await controller.aclose()
    ollama = OllamaAdapter(address)
    assert await ollama.list_models() == ["m:1b"]
    await ollama.aclose()
    other = OpenAICompatibleAdapter(f"{address}/v1")
    assert await other.list_models() == ["m:1b"]
    await other.client.aclose()
    assert await identify(address) is not None
    assert HostEnv().http_json(f"{address}/healthz")["status"] == "ok"
    assert _plain(f"{address}/healthz", {}).is_success
    link = HttpLink(f"{address}/healthz", {})
    assert link._client.get(f"{address}/healthz").is_success
    link.close()


def model_program(at: str) -> dict:
    return {
        f"{at}/healthz": (200, {"status": "ok", "version": "0.7.0"}),
        f"{at}/api/tags": (200, {"models": [{"name": "m:1b"}]}),
        f"{at}/v1/models": (200, {"data": [{"id": "m:1b", "owned_by": "vllm"}]}),
    }


async def test_every_client_works_with_any_list_of_exceptions(exceptions):
    with FakeController() as here:
        here.answers = model_program("")
        await every_client(here.url)


async def test_the_proxy_is_used_with_any_list_of_exceptions(exceptions, monkeypatch):
    elsewhere = "http://computer.lan:8000"  # only the proxy knows it
    with FakeController() as proxy:
        proxy.answers = model_program(elsewhere)
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        await every_client(elsewhere)


def test_an_exception_counts_with_and_without_brackets(exceptions, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.lan:3128")
    excepted = "fd00" in exceptions
    for address in ("http://[fd00::5]:8000", "http://[fd00::6]:8000"):
        assert (netcheck.proxy_for(address) is None) is excepted
    assert netcheck.proxy_for("http://[::1]:8000") is None
    assert netcheck.proxy_for("http://[fd00::7]:8000") == "proxy.lan:3128"


@pytest.mark.parametrize("address", ["http://me:pa55word@proxy.lan:80x", "ftp://proxy.lan"])
def test_a_proxy_address_that_cannot_be_read_is_said(exceptions, monkeypatch, address):
    monkeypatch.setenv("HTTP_PROXY", address)
    ControllerClient("http://127.0.0.1:8000", GOOD_KEY)  # needs no proxy
    with pytest.raises(Problem) as caught:
        ControllerClient("http://controller.lan:8000", GOOD_KEY)
    assert caught.value.code == "proxy" and "proxy" in caught.value.message
    assert "pa55word" not in caught.value.text()


async def test_a_certificate_of_ones_own_counts_without_a_proxy(monkeypatch, tmp_path):
    authority = trustme.CA()
    authority.cert_pem.write_to_path(tmp_path / "ca.pem")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.pem"))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    authority.issue_cert("127.0.0.1").configure_cert(context)
    body = b'{"status": "ok", "version": "0.7.0"}'

    def answer(conn):
        conn.recv(4000)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))

    with raw_server(answer, context) as port:
        client = ControllerClient(f"https://127.0.0.1:{port}", GOOD_KEY)
        assert (await client.identify()).version == "0.7.0"
        await client.aclose()


# --- clocks and addresses ----------------------------------------------------------


@pytest.mark.parametrize("offset,words", [(-205, "ahead of"), (205, "behind"), (20, None)])
async def test_clocks_that_differ(offset, words):
    with FakeController(clock_offset=offset) as controller:
        client = ControllerClient(controller.url, GOOD_KEY)
        info = await client.identify()
        await client.aclose()
    warning = netcheck.clock_warning(info.clock_ahead)
    assert (words is None) == (warning is None)
    if words:
        assert words in warning and "3 min 2" in warning


def test_a_date_that_is_missing_or_odd_is_no_warning():
    now = datetime.now(UTC)
    assert netcheck.clock_ahead(None, now, now) is None
    assert netcheck.clock_ahead("yesterday", now, now + timedelta(seconds=1)) is None


def test_the_address_that_routes_to_the_controller_wins(monkeypatch):
    routes = {"10.8.0.1": "10.8.0.5", "10.255.255.255": "192.0.2.20", "localhost": "127.0.0.1"}
    monkeypatch.setattr(netcheck, "_route_ip", lambda host, port: routes.get(host))
    assert netcheck.own_ip("http://10.8.0.1:8000") == "10.8.0.5"  # over the VPN
    # a controller in a container on this computer can't use 127.0.0.1
    assert netcheck.own_ip("http://localhost:8000") == "192.0.2.20"
    assert netcheck.own_ip("http://unknown:8000") == "192.0.2.20"
    del routes["10.255.255.255"]
    assert netcheck.own_ip("http://localhost:8000") == "127.0.0.1"


def test_every_problem_has_its_own_exit_code():
    codes = [exit_code for exit_code, _ in netcheck.CODES.values()]
    assert len(set(codes)) == len(codes) and not {0, 1, 2, 130} & set(codes)
