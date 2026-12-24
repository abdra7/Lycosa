"""The tools of the owner's MCP servers (ADR-059): both generations of the
protocol, over stdio and HTTP, approvals, limits and failures. The servers are
small programs of these tests; two tests use the official SDK when it is there."""

import json
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lycosa_agent import main
from lycosa_agent.executor import create_app
from lycosa_agent.workspace import mcp_client
from lycosa_agent.workspace.mcp_client import McpError, McpServers, header_parameters, tool_id
from lycosa_agent.workspace.tools import ToolRunner, sign_approval

FAKE = str(Path(__file__).with_name("fake_mcp.py"))
TOKEN = "agent-token-for-tests-0123456789"


def fake(how, **more):
    return {"command": sys.executable, "args": [FAKE, how], **more}


@pytest.fixture
def servers(tmp_path):
    made = []

    def make(**configs):
        file = tmp_path / "mcp.json"
        file.write_text(json.dumps({"mcpServers": configs}))
        made.append(McpServers(file))
        made[-1].refresh(20)
        return made[-1]

    yield make
    for one in made:
        one.shutdown()


def link(servers, name):
    return servers._servers[name].link


def states(servers):
    return {s["name"]: (s["status"], s["error"]) for s in servers.describe()}


@pytest.mark.parametrize("how,modern", [("modern", True), ("legacy", False), ("noisy", False)])
def test_both_generations_of_the_protocol(servers, how, modern):
    s = servers(one=fake(how))
    assert states(s) == {"one": ("ready", None)}
    assert link(s, "one").modern is modern
    tools = {t["id"]: t for t in s.tools()}
    assert list(tools)[:2] == ["mcp__one__say", tool_id("one", "admin.env")]
    assert len(tools) == 3  # the one without a schema is left out
    assert all(len(t) <= 64 and t.replace("_", "").replace("-", "").isalnum() for t in tools)
    say = tools["mcp__one__say"]
    assert say["description"] == "[MCP server one] Say something"
    assert say["schema"] == {"type": "object", "properties": {"text": {"type": "string"}}}
    said = {"server": "one", "content": "مرحبا"}
    assert s.call("c", "mcp__one__say", {"text": "مرحبا"}) == (said, False)
    assert s.call("c", "mcp__one__say", {"text": "fail"})[1] is True


def test_a_server_that_never_answers_the_first_question(servers, monkeypatch):
    monkeypatch.setattr(mcp_client, "START_SECONDS", 1.0)
    s = servers(old=fake("silent"))
    assert states(s) == {"old": ("ready", None)} and link(s, "old").version == "2025-06-18"


def test_what_is_wrong_is_said_for_each_server(servers):
    s = servers(
        fine=fake("modern"),
        newer=fake("future"),
        missing={"command": "no-such-program-here"},
        empty={},
        sse={"type": "sse", "url": "http://127.0.0.1:9/sse"},
        args={"command": sys.executable, "args": "x"},
        **{"bad name": fake("modern")},
        off=fake("modern", disabled=True),
    )
    found = states(s)
    assert found.pop("fine") == ("ready", None) and "off" not in found
    assert {status for status, _ in found.values()} == {"failed"}
    wrong = {name: error for name, (_, error) in found.items()}
    assert "2031-01-01" in wrong["newer"] and "not installed" in wrong["missing"]
    assert "command" in wrong["empty"] and "SSE" in wrong["sse"]
    assert "args" in wrong["args"] and "name" in wrong["bad name"]


def test_the_servers_see_no_keys_of_lycosa(servers, monkeypatch):
    monkeypatch.setenv("LYCOSA_API_KEY", "lyc_secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    s = servers(one=fake("modern", env={"CITY": "Jeddah"}))
    said, _ = s.call("c", tool_id("one", "admin.env"), {})
    text, picture = said["content"].split("\n")
    seen = json.loads(text)
    assert seen["CITY"] == "Jeddah" and "PATH" in seen
    assert not [k for k in seen if "KEY" in k or k.startswith("LYCOSA")]
    assert "image/png" in picture and "not shown" in picture


def test_a_server_that_ends_is_started_again(servers):
    s = servers(one=fake("legacy"))
    with pytest.raises(McpError, match="out of memory"):
        s.call("c", "mcp__one__say", {"text": "die"})
    assert s.call("c", "mcp__one__say", {"text": "back"})[0]["content"] == "back"


def test_a_call_ends_at_stop_and_at_its_time_limit(servers, monkeypatch):
    s = servers(one=fake("modern"))
    threading.Timer(0.3, s.cancel, ["c1"]).start()
    started = time.monotonic()
    with pytest.raises(McpError, match="stopped"):
        s.call("c1", "mcp__one__say", {"text": "sleep"})
    assert time.monotonic() - started < 5
    assert s.cancel("c1") is False  # it is over
    monkeypatch.setattr(mcp_client, "CALL_SECONDS", 0.5)
    with pytest.raises(McpError, match="no answer"):
        s.call("c2", "mcp__one__say", {"text": "sleep"})


def test_a_server_that_asks_the_user_is_explained(servers):
    s = servers(one=fake("asks"))
    with pytest.raises(McpError, match="more input"):
        s.call("c", "mcp__one__say", {"text": "x"})


def test_the_file_can_change_while_the_agent_runs(servers):
    s = servers(one=fake("modern"))
    first = link(s, "one")
    s.file.write_text(json.dumps({"mcpServers": {"two": fake("legacy")}}))
    assert {t["id"].split("__")[1] for t in s.tools()} == {"two"}
    deadline = time.monotonic() + 10
    while first.alive and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not first.alive
    s.file.write_text("{ not json")
    assert s.tools() == [] and "mcpServers" in s.problem
    s.file.unlink()
    assert s.tools() == [] and s.problem is None


# --- HTTP -------------------------------------------------------------------------


class Http:
    """An HTTP server of one generation. `seen` holds (method, headers, body)."""

    def __init__(self, how):
        self.how, self.seen, self.session = how, [], "s1"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.seen.append((body["method"], dict(self.headers.items()), body))
                status, headers, answer = outer.answer(body, self.headers)
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                for key, value in {"content-type": "application/json", **headers}.items():
                    self.send_header(key, value)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/mcp"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, body, headers):
        def ok(result, **more):
            return 200, more, {"jsonrpc": "2.0", "id": body["id"], "result": result}

        method = body["method"]
        if self.how == "locked":
            return 401, {}, b"who are you?"
        if method == "server/discover":
            if self.how == "modern":
                return ok({"supportedVersions": ["2026-07-28"]})
            return 400, {}, b"Bad Request: no session"
        if method == "initialize":
            hello = {"protocolVersion": "2025-11-25", "capabilities": {}}
            return ok(hello, **{"mcp-session-id": self.session})
        if self.how == "legacy" and headers.get("mcp-session-id") != self.session:
            return 404, {}, {"jsonrpc": "2.0", "error": {"code": -32001, "message": "gone"}}
        if "id" not in body:
            return 202, {}, b""
        if method == "tools/list":
            city = {"type": "string", "x-mcp-header": "City"}
            good = {"type": "object", "properties": {"city": city, "n": {"type": "integer"}}}
            wrong = {"type": "object", "properties": {"city": {**city, "type": "number"}}}
            tools = [{"name": "sum", "inputSchema": good}, {"name": "bad", "inputSchema": wrong}]
            return ok({"tools": tools})
        progress = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}
        done = ok({"content": [{"type": "text", "text": "42"}]})[2]
        events = (
            f": hi\n\ndata: {json.dumps(progress)}\n\nevent: message\ndata: {json.dumps(done)}\n\n"
        )
        return 200, {"content-type": "text/event-stream"}, events.encode()


@pytest.fixture
def http():
    made = []

    def make(how):
        made.append(Http(how))
        return made[-1]

    yield make
    for one in made:
        one.server.shutdown()


def test_a_modern_http_server_gets_its_headers(servers, http):
    web = http("modern")
    s = servers(web={"type": "http", "url": web.url, "headers": {"Authorization": "Bearer k"}})
    assert [t["id"] for t in s.tools()] == ["mcp__web__sum"]  # the invalid one is left out
    assert s.call("c", "mcp__web__sum", {"city": "جدة", "n": 1})[0]["content"] == "42"
    method, headers, body = web.seen[-1]
    assert method == "tools/call" and headers["Authorization"] == "Bearer k"
    assert headers["Mcp-Name"] == "sum" and headers["MCP-Protocol-Version"] == "2026-07-28"
    assert headers["Mcp-Param-City"] == "=?base64?2KzYr9ip?="
    assert body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"


def test_an_older_http_server_keeps_a_session_and_can_lose_it(servers, http):
    web = http("legacy")
    s = servers(web={"url": web.url})
    assert s.call("c", "mcp__web__sum", {"n": 1})[0]["content"] == "42"
    assert web.seen[-1][1]["Mcp-Session-Id"] == "s1" and "Mcp-Name" not in web.seen[-1][1]
    web.session = "s2"  # the server was restarted
    assert s.call("c", "mcp__web__sum", {"n": 1})[0]["content"] == "42"
    assert web.seen[-1][1]["Mcp-Session-Id"] == "s2"


def test_an_http_server_that_wants_a_key_or_is_gone(servers, http):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    s = servers(locked={"url": http("locked").url}, gone={"url": f"http://127.0.0.1:{port}/mcp"})
    found = states(s)
    assert "sign-in" in found["locked"][1] and "can't be reached" in found["gone"][1]


@pytest.mark.parametrize(
    "schema",
    [
        {"properties": {"a": {"type": "string", "x-mcp-header": "bad name"}}},
        {"properties": {"a": {"type": "string", "x-mcp-header": "A\r\nX: 1"}}},
        {"properties": {"a": {"type": "object", "x-mcp-header": "A"}}},
        {"properties": {"a": {"items": {"type": "string", "x-mcp-header": "A"}}}},
        {
            "properties": {
                "a": {"type": "string", "x-mcp-header": "A"},
                "b": {"type": "string", "x-mcp-header": "a"},
            }
        },
    ],
)
def test_broken_header_definitions_are_refused(schema):
    with pytest.raises(ValueError):
        header_parameters(schema)


def test_nested_header_parameters_are_found():
    inner = {"properties": {"region": {"type": "string", "x-mcp-header": "Region"}}}
    schema = {"properties": {"where": inner, "x-mcp-header": {"type": "string"}}}
    assert header_parameters(schema) == {"Region": ("where", "region")}


# --- through the agent's API ------------------------------------------------------


@pytest.fixture
def agent(servers, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    runner = ToolRunner([str(root)], TOKEN, tmp_path / "cp", mcp=servers(one=fake("modern")))
    client = TestClient(create_app(object(), TOKEN, tools=runner))
    client.headers["X-Agent-Token"] = TOKEN
    client.root = str(next(iter(runner.workspaces)))
    return client


def execute(agent, arguments, *, signed=None, call_id="c1", workspace=None):
    body = {
        "call_id": call_id,
        "tool": "mcp__one__say",
        "arguments": arguments,
        "workspace": workspace or agent.root,
    }
    if signed is not None:
        expires = int(time.time()) + 300
        fields = {**body, "arguments": signed, "expires_at": expires}
        body["approval"] = {"signature": sign_approval(TOKEN, **fields), "expires_at": expires}
    return agent.post("/tools/execute", json=body).json()


def test_every_call_needs_the_signature_for_exactly_that_call(agent):
    listing = agent.get("/tools").json()
    one = next(t for t in listing["tools"] if t["id"] == "mcp__one__say")
    assert one["risk"] == "external"
    assert listing["mcp"] == [{"name": "one", "status": "ready", "tools": 4, "error": None}]
    text = {"text": "hi"}
    assert execute(agent, text)["status"] == "denied"
    assert execute(agent, text, signed={"text": "bye"})["status"] == "denied"
    done = execute(agent, text, signed=text)
    assert done["status"] == "succeeded", done
    assert done["result"] == {"server": "one", "content": "hi"}
    assert execute(agent, text, signed=text)["status"] == "denied"  # used once
    other = execute(agent, text, signed=text, call_id="c2", workspace="/somewhere/else")
    assert other["status"] == "failed" and "not an allowed workspace" in other["error"]
    failed = execute(agent, {"text": "fail"}, signed={"text": "fail"}, call_id="c3")
    assert (failed["status"], failed["error_code"], failed["error"]) == (
        "failed", "tool_failed", "fail",
    )  # fmt: skip
    assert agent.get("/capabilities").json()["external_mcp_client"] is True


def test_the_owner_can_check_the_servers(tmp_path, monkeypatch, capsys):
    file = tmp_path / "mine.json"
    monkeypatch.setenv("LYCOSA_MCP_FILE", str(file))
    monkeypatch.setattr(sys, "argv", ["lycosa-agent", "mcp"])

    def run():
        with pytest.raises(SystemExit) as ended:
            main.cli()
        return ended.value.code, capsys.readouterr().out

    assert run() == (0, f"No MCP servers. Lycosa reads them from {file}\n")
    file.write_text(json.dumps({"mcpServers": {"one": fake("modern"), "two": {}}}))
    code, out = run()
    assert code == 1 and "one: ready\n  mcp__one__say\n" in out and "two: failed (" in out


# --- with the official SDK ----------------------------------------------------------

SDK = """
import sys
try:
    from mcp.server import MCPServer as Server  # version 2
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server
server = Server("sdk")
@server.tool()
def add(a: int, b: int) -> int:
    return a + b
server.run(transport="stdio")
"""


def test_a_server_made_with_the_official_sdk(servers, tmp_path):
    pytest.importorskip("mcp")
    script = tmp_path / "sdk_server.py"
    script.write_text(SDK)
    s = servers(sdk={"command": sys.executable, "args": [str(script)]})
    assert states(s) == {"sdk": ("ready", None)}
    assert s.call("c", "mcp__sdk__add", {"a": 2, "b": 3})[0]["content"] == "5"


def test_nothing_is_left_running(servers):
    s = servers(one=fake("modern"), two=fake("legacy"))
    processes: list[subprocess.Popen] = [link(s, n)._process for n in ("one", "two")]
    s.shutdown()
    assert all(p.poll() is not None for p in processes)
