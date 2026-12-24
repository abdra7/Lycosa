"""The controller's way to an agent (Sprint 18): each failure has a reason,
nothing is sent twice, and a node that can't receive tasks says so.

Real sockets: the reasons come from what the operating system reports.
"""

import contextlib
import json
import socket
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import AuditLog, Node
from app.models.node import NodeStatus
from app.models.task import TaskType
from app.services import node_link
from app.services.node_link import AgentTarget, NodeLinkError
from app.services.scheduler import rank_candidates
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node

TOKEN = "test-agent-token-0123456789abcdef"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    # Windows needs about 2 s to report a refused connection
    monkeypatch.setattr(get_settings(), "node_connect_timeout_seconds", 4.0)
    monkeypatch.setattr(node_link, "RETRY_DELAY_SECONDS", 0.0)


class FakeAgent:
    """An agent on a real port; `answers` maps a path to (status, JSON)."""

    def __init__(self, **answers):
        self.answers = {"/capabilities": (200, {"local_chat": True}), **answers}
        self.seen: list[str] = []

    def __enter__(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                fake.seen.append(self.path)
                known = self.headers.get("X-Agent-Token") == TOKEN
                status, body = fake.answers.get(self.path, (404, {"detail": "Not Found"}))
                if not known:
                    status, body = 401, {"detail": "Invalid agent token"}
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def raw_agent(handle):
    """Accepts connections, counts them, and lets `handle` misbehave."""
    server, count = socket.create_server(("127.0.0.1", 0)), []

    def loop():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            count.append(1)
            with contextlib.suppress(OSError), conn:
                handle(conn)

    threading.Thread(target=loop, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.getsockname()[1]}", count
    finally:
        server.close()


async def failure(url: str, **options) -> NodeLinkError:
    with pytest.raises(NodeLinkError) as caught:
        await node_link.call(AgentTarget("pc-2", url, TOKEN), "POST", "/execute", **options)
    assert "pc-2" in str(caught.value) and TOKEN not in str(caught.value)
    return caught.value


# --- a reason for each failure ----------------------------------------------------


async def test_refused():
    port = closed_port()
    error = await failure(f"http://127.0.0.1:{port}")
    assert error.code == "refused" and str(port) in str(error)


async def test_unknown_name():
    assert (await failure("http://no-such-computer.invalid:8010")).code == "unknown_name"


async def test_a_blocked_port_is_never_an_empty_reason(monkeypatch):
    monkeypatch.setattr(get_settings(), "node_connect_timeout_seconds", 0.5)
    # 192.0.2.0/24 is reserved for documentation: nothing answers there
    error = await failure("http://192.0.2.1:8010")
    if error.code == "no_route":
        pytest.skip("this computer has no network")
    assert error.code == "no_answer"
    assert "firewall" in str(error) and "8010" in str(error)


async def test_a_wrong_token():
    with FakeAgent() as agent:
        with pytest.raises(NodeLinkError) as caught:
            await node_link.call(AgentTarget("pc-2", agent.url, "x" * 20), "GET", "/models")
    assert caught.value.code == "token_refused"


@pytest.mark.parametrize(
    "answer,words",
    [
        ((500, b"Internal Server Error"), "answered with an error (500)"),
        ((503, {"detail": "Ollama isn't answering"}), "Ollama isn't answering"),
        ((503, {"detail": {"code": "x", "message": "typed reason"}}), "typed reason"),
        ((200, b"<html>"), "can't be read"),
    ],
)
async def test_an_agent_that_answers_with_an_error(answer, words):
    with FakeAgent(**{"/execute": answer}) as agent:
        error = await failure(agent.url)
    assert error.code == "agent_error" and words in str(error)


async def test_the_system_proxy_is_never_used(monkeypatch):
    dead = f"http://127.0.0.1:{closed_port()}"
    monkeypatch.setattr("httpx._utils.getproxies", lambda: {"http": dead, "all": dead})
    with FakeAgent(**{"/models": (200, ["m"])}) as agent:
        assert await node_link.call(AgentTarget("a", agent.url, TOKEN), "GET", "/models") == ["m"]


# --- nothing runs twice -----------------------------------------------------------


@pytest.mark.parametrize("behaviour", ["cut", "silent"])
async def test_a_request_the_agent_may_have_started_is_not_sent_again(behaviour):
    done = threading.Event()

    def handle(conn):
        conn.recv(4000)
        if behaviour == "silent":
            done.wait(3)

    with raw_agent(handle) as (url, connections):
        error = await failure(url, answer_seconds=0.3)
        done.set()
    assert error.code == ("answer_timeout" if behaviour == "silent" else "dropped")
    assert len(connections) == 1


async def test_a_connection_that_was_never_made_is_tried_again(monkeypatch):
    port, agents = closed_port(), []

    async def start_agent(_):
        agent = FakeAgent(**{"/models": (200, ["m"])})
        agents.append(agent.__enter__())
        monkeypatch.setattr(node_link.httpx.AsyncClient, "request", redirected(agent.url))

    def redirected(url):
        original = httpx.AsyncClient.request

        async def request(self, method, _, **kwargs):
            return await original(self, method, f"{url}/models", **kwargs)

        return request

    monkeypatch.setattr(node_link.asyncio, "sleep", start_agent)
    target = AgentTarget("pc-2", f"http://127.0.0.1:{port}", TOKEN)
    try:
        assert await node_link.call(target, "GET", "/models") == ["m"]
    finally:
        agents[0].__exit__()


# --- the way back -----------------------------------------------------------------


async def seed(db_session, name, url, **values):
    node = await make_node(db_session, name, role="ai_compute", agent_url=url, **values)
    node.last_heartbeat_at = datetime.now(UTC)
    await db_session.commit()
    return node


async def test_online_does_not_hide_a_node_that_cannot_receive_tasks(
    client, db_session, sessionmaker_, users
):
    with FakeAgent() as agent:
        good = await seed(db_session, "good", agent.url)
        bad = await seed(db_session, "bad", f"http://127.0.0.1:{closed_port()}")
        assert await node_link.check_due_nodes(sessionmaker_) == 2
        assert await node_link.check_due_nodes(sessionmaker_) == 0  # not due again yet
    token = await login(client, ADMIN_EMAIL)
    nodes = (await client.get("/api/v1/nodes", headers=bearer(token))).json()
    by_name = {n["name"]: n for n in nodes}
    assert {n["status"] for n in nodes} == {"online"}
    assert by_name["good"]["reachability"]["ok"] is True
    assert by_name["bad"]["reachability"]["ok"] is False
    assert by_name["bad"]["reachability"]["code"] == "refused"
    assert "refused the connection" in by_name["bad"]["reachability"]["message"]

    for node in (good, bad):
        await db_session.refresh(node)
    ranked = await rank_candidates(db_session, TaskType.CODING)
    assert [n.name for n in ranked] == ["good"]
    actions = (await db_session.execute(select(AuditLog.action, AuditLog.resource_id))).all()
    assert ("node.unreachable", str(bad.id)) in actions
    assert not any(action == "node.reachable" for action, _ in actions)


async def test_an_agent_with_another_token_is_not_reachable(db_session):
    with FakeAgent() as agent:
        node = await seed(db_session, "box", agent.url, agent_token="other-token-0123456789")
        problem = await node_link.check_node(db_session, node)
    assert problem.code == "token_refused" and node.reachability["ok"] is False


async def test_an_agent_from_before_this_version_counts_as_reachable(db_session):
    with FakeAgent(**{"/capabilities": (404, {"detail": "Not Found"})}) as agent:
        node = await seed(db_session, "old", agent.url)
        assert await node_link.check_node(db_session, node) is None


async def test_a_node_is_not_judged_the_moment_it_registers(
    client, node_api_key, db_session, sessionmaker_
):
    """Older agents open their port just after they register."""
    profile = {
        "cpu_model": "x",
        "cpu_cores": 4,
        "ram_gb": 16,
        "storage_gb": 100,
        "os": {"name": "Linux"},
    }
    body = {
        "name": "pc-2",
        "hardware_profile": profile,
        "agent_url": f"http://127.0.0.1:{closed_port()}",
        "agent_token": TOKEN,
    }
    headers = {"X-API-Key": node_api_key[0]}
    created = await client.post("/api/v1/nodes/register", json=body, headers=headers)
    assert created.json()["reachability"]["ok"] is None
    metrics = {"metrics": {"cpu_percent": 1, "ram_percent": 1}}
    await client.post("/api/v1/nodes/heartbeat", json=metrics, headers=headers)
    assert await node_link.check_due_nodes(sessionmaker_) == 0

    node = (await db_session.execute(select(Node))).scalar_one()
    past = (datetime.now(UTC) - timedelta(seconds=6)).isoformat()
    node.reachability = {**node.reachability, "checked_at": past}
    await db_session.commit()
    assert await node_link.check_due_nodes(sessionmaker_) == 1
    # the same agent registering again (a new model, say) keeps the result
    again = await client.post("/api/v1/nodes/register", json=body, headers=headers)
    assert again.json()["reachability"]["ok"] is False
    # a restarted agent starts fresh
    body["agent_token"] = "another-token-0123456789"
    again = await client.post("/api/v1/nodes/register", json=body, headers=headers)
    assert again.json()["reachability"]["ok"] is None


async def test_an_old_result_does_not_block_a_node_forever(db_session):
    node = await seed(db_session, "box", "http://box:8010")
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    node.reachability = {"ok": False, "message": "x", "checked_at": old}
    assert node_link.unreachable_reason(node) is None


async def submit(client, node, prompt="Refactor this python function"):
    token = await login(client, ADMIN_EMAIL)
    body = {"prompt": prompt, "node_id": str(node.id)}
    return (await client.post("/api/v1/tasks", json=body, headers=bearer(token))).json()


async def test_a_chosen_node_that_cannot_be_reached_gives_the_reason(client, db_session, users):
    node = await seed(db_session, "pc-2", f"http://127.0.0.1:{closed_port()}")
    first = await submit(client, node)  # not checked before: the call itself fails
    assert first["status"] == "failed" and "refused the connection" in first["error"]
    await node_link.check_node(db_session, node)
    second = await submit(client, node)
    assert "pc-2 is online, but can't receive tasks" in second["error"]
    assert "refused the connection" in second["error"] and second["executions"] == []


async def test_a_chosen_node_that_was_fixed_works_at_once(client, db_session, users):
    done = {"status": "succeeded", "output": "hi", "usage": {"prompt_tokens": 3}}
    with FakeAgent(**{"/execute": (200, done)}) as agent:
        node = await seed(db_session, "pc-2", agent.url)
        node.reachability = {
            "ok": False,
            "message": "blocked",
            "checked_at": datetime.now(UTC).isoformat(),
        }
        await db_session.commit()
        task = await submit(client, node)
    assert task["status"] == "succeeded", task["error"]


async def test_a_chosen_node_that_is_offline_says_so(client, db_session, users):
    node = await seed(db_session, "pc-2", "http://pc-2:8010", status="offline")
    assert "pc-2 is offline" in (await submit(client, node))["error"]


async def test_tokens_of_a_cloud_call_through_a_node_are_kept(db_session, monkeypatch):
    from app.schemas.task import TaskCreate
    from app.services import orchestrator

    monkeypatch.setattr(orchestrator, "provider_key", lambda provider: "secret-key")
    answer = {
        "status": "succeeded",
        "output": "echo secret-key",
        "usage": {"prompt_tokens": 7, "completion_tokens": 5, "total_tokens": 12},
    }
    with FakeAgent(**{"/execute": (200, answer)}) as agent:
        node = await seed(db_session, "cloud", agent.url)
        body = TaskCreate(prompt="x", provider="anthropic", model="m")
        outcome = await orchestrator._dispatch_cloud(node, body, "x")
    assert orchestrator.node_usage(outcome).total_tokens == 12
    assert "secret-key" not in str(outcome)


async def test_the_node_says_why_it_gets_no_tasks_and_which_agent_it_runs(
    client, db_session, users, monkeypatch
):
    monkeypatch.setattr(node_link, "APP_VERSION", "0.8.0")
    node = await seed(db_session, "pc-2", f"http://127.0.0.1:{closed_port()}")
    node.hardware_profile = {**(node.hardware_profile or {}), "extra": {"agent_version": "0.7.0"}}
    await db_session.commit()
    headers = bearer(await login(client, ADMIN_EMAIL))

    async def shown():
        return (await client.get(f"/api/v1/nodes/{node.id}", headers=headers)).json()

    before = await shown()
    assert (before["unreachable"], before["agent_version"]) == (None, "0.7.0")
    assert before["agent_outdated"] is True
    await submit(client, node)  # the call fails, and that is remembered
    await node_link.check_node(db_session, node)
    assert "refused the connection" in (await shown())["unreachable"]
    # an offline computer says so already
    await db_session.refresh(node)
    node.status = NodeStatus.OFFLINE
    await db_session.commit()
    assert (await shown())["unreachable"] is None


def test_an_agent_is_outdated_only_when_it_is_surely_older(monkeypatch):
    monkeypatch.setattr(node_link, "APP_VERSION", "0.10.0")
    versions = ("0.9.3", "0.10.0", "0.11.0", None, "", "dev")
    assert [node_link.agent_outdated(v) for v in versions] == [
        True,
        False,
        False,
        False,
        False,
        False,
    ]
