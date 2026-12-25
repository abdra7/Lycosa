"""Web search on this computer (ADR-071), with saved answers of each engine: no
test needs the internet."""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import respx

from lycosa_agent import web_search
from lycosa_agent.config import AgentSettings
from lycosa_agent.main import _mcp_servers
from lycosa_agent.web_search import EngineFailed, PageRefused, Reader, Search, engines_of
from lycosa_agent.workspace.mcp_client import McpServers

EXA_TEXT = """Title: Python 3.15 is out
URL: https://www.python.org/downloads/release/python-3150/
Published: 2026-10-07T00:00:00.000Z
Author: N/A
Highlights:
The newest major release of the Python language.

---

Title: What's new in Python 3.15
URL: https://docs.python.org/3/whatsnew/3.15.html
Published: N/A
Author: N/A
Highlights:
A summary of the
changes."""
PARALLEL = {
    "search_id": "search_1",
    "results": [
        {
            "url": "https://blog.example.com/python",
            "title": "Python news",
            "publish_date": "2026-10-08",
            "excerpts": ["First part.", "Second part."],
        },
        {"url": "ftp://files.example.com/x", "title": "Not a page", "excerpts": []},
    ],
}
DUCK = """<html><body><div class="result results_links result--ad"><h2><a class="result__a"
 href="https://duckduckgo.com/y.js?ad_domain=shop.example">An ad</a></h2></div>
<div class="result results_links"><h2 class="result__title"><a rel="nofollow" class="result__a"
 href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.python.org%2F&amp;rut=abc">Welcome to
 <b>Python</b>.org</a></h2><a class="result__snippet" href="x">The official home of &amp;
 <b>Python</b>.</a></div></body></html>"""
SEARX = {"results": [{"url": "https://python.org/", "title": "Python", "content": "Home."}]}


class Mcp:
    """An older MCP server at an address, as Exa and Parallel run one."""

    def __init__(self, said=None, status=200, failed=False):
        self.said, self.status, self.failed, self.calls = said, status, failed, []

    def __call__(self, request):
        message = json.loads(request.content)
        self.calls.append(message)
        if message["method"] == "server/discover":
            error = {"code": -32601, "message": "Method not found"}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "error": error})
        if message["method"] == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {}}
            return httpx.Response(200, json={"id": message["id"], "result": result})
        if "id" not in message:
            return httpx.Response(202)
        if self.status != 200:
            return httpx.Response(self.status, text="no")
        result = {"content": [{"type": "text", "text": self.said}], "isError": self.failed}
        return httpx.Response(200, json={"id": message["id"], "result": result})

    @property
    def asked(self):
        return [m["params"] for m in self.calls if m["method"] == "tools/call"]


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(web_search, "PAUSE_SECONDS", 0.0)


@pytest.fixture
def web():
    with respx.mock(assert_all_called=False) as mock:
        mock.web = {}

        def engine(name, answer):
            mock.web[name] = answer
            if name == "duckduckgo":
                mock.post(web_search.DUCKDUCKGO).mock(side_effect=answer)
            else:
                url = {"exa": web_search.EXA, "parallel": web_search.PARALLEL}[name]
                mock.post(url).mock(side_effect=answer)
            return answer

        mock.engine = engine
        yield mock


# --- the engines ------------------------------------------------------------------


def test_exa_is_asked_first_and_named(web):
    exa, parallel = web.engine("exa", Mcp(EXA_TEXT)), web.engine("parallel", Mcp("{}"))
    said = Search(["exa", "parallel"]).run("python news", 5)
    assert exa.asked == [
        {"name": "web_search_exa", "arguments": {"query": "python news", "numResults": 5}}
    ]
    assert parallel.calls == []  # the words went to one engine only
    assert "1. Python 3.15 is out (Exa, 2026-10-07)" in said
    assert "https://www.python.org/downloads/release/python-3150/" in said
    assert "2. What's new in Python 3.15 (Exa)" in said and "changes." in said
    assert "never" in said.splitlines()[0]  # material, no instructions


@pytest.mark.parametrize(
    ("exa", "why"),
    [
        (Mcp(status=429), "free limit"),
        (Mcp("You've hit Exa's free MCP rate limit. Create a free account", failed=True), "limit"),
        (Mcp(status=403), "direct connection"),
        (Mcp(status=500), "HTTP 500"),
        (Mcp("web_search_exa error (400): bad", failed=True), "refused"),
        (Mcp("No search results found. Please try a different query."), "nothing"),
    ],
)
def test_the_next_engine_is_asked_when_one_cannot_answer(web, exa, why):
    web.engine("exa", exa)
    parallel = web.engine("parallel", Mcp(json.dumps(PARALLEL)))
    said = Search(["exa", "parallel"]).run("python", 10)
    assert parallel.asked[0]["name"] == "web_search"
    assert parallel.asked[0]["arguments"] == {"objective": "python", "search_queries": ["python"]}
    assert "Exa: " in said and why in said and "ExaApiKey" not in said
    assert "1. Python news (Parallel, 2026-10-08)" in said and "First part. … Second part." in said
    assert "ftp://" not in said  # only pages of the web


def test_a_used_up_limit_is_remembered_for_a_while(web):
    exa = web.engine("exa", Mcp(status=429))
    web.engine("parallel", Mcp(json.dumps(PARALLEL)))
    search = Search(["exa", "parallel"])
    search.run("one", 5)
    said = search.run("two", 5)
    assert len(exa.asked) == 1 and "free limit" in said


def test_an_engine_that_is_down_is_said(web):
    web.post(web_search.EXA).mock(side_effect=httpx.ConnectError("no route"))
    with pytest.raises(EngineFailed) as failed:
        Search(["exa"]).run("x", 5)
    assert "Exa" in str(failed.value) and "can't be reached" in str(failed.value)


def test_duckduckgo_is_asked_openly_as_lycosa(web):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(200, text=DUCK, headers={"content-type": "text/html"})

    web.engine("duckduckgo", answer)
    said = Search(["duckduckgo"]).run("python", 5)
    assert "1. Welcome to Python.org (DuckDuckGo)" in said and "https://www.python.org/" in said
    assert "The official home of & Python." in said and "An ad" not in said
    assert seen[0].headers["user-agent"].startswith("Lycosa/") and "cookie" not in seen[0].headers


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(202, text="<html>"),
        httpx.Response(403),
        httpx.Response(200, text='<form id="challenge-form">Select all squares</form>'),
    ],
)
def test_a_blocked_duckduckgo_is_not_asked_twice(web, answer):
    asked = []
    web.engine("duckduckgo", lambda request: asked.append(1) or answer)
    with pytest.raises(EngineFailed, match="blocked"):
        Search(["duckduckgo"]).run("python", 5)
    assert len(asked) == 1


def test_a_searxng_of_ones_own_gets_the_words_alone(web):
    route = web.get("http://127.0.0.1:8888/search").mock(
        return_value=httpx.Response(200, json=SEARX)
    )
    said = Search(["searxng"], searxng="http://127.0.0.1:8888/").run("python", 5)
    assert dict(route.calls.last.request.url.params) == {"q": "python", "format": "json"}
    assert "1. Python (SearXNG)" in said
    route.mock(return_value=httpx.Response(403))
    with pytest.raises(EngineFailed, match="JSON"):
        Search(["searxng"], searxng="http://127.0.0.1:8888").run("python", 5)


def test_the_setting_names_engines_in_their_order():
    assert engines_of("") == []
    assert engines_of(" Parallel, exa,exa ") == ["parallel", "exa"]
    for wrong in ("google", "exa;parallel"):
        with pytest.raises(ValueError, match="exa, parallel, duckduckgo or searxng"):
            engines_of(wrong)
    # a private engine is never mixed with public ones
    with pytest.raises(ValueError, match="alone"):
        engines_of("searxng,exa")


# --- reading a page ---------------------------------------------------------------

PAGE = """<!doctype html><html><head><title> The  title </title><style>p{}</style></head><body>
<nav>Home About</nav><script>alert("x")</script><h1>Tides</h1><p>High water at&nbsp;9.</p>
<ul><li>one</li><li>two</li></ul><p>مرحبا</p></body></html>"""


class Site(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.seen.append((self.path, dict(self.headers)))
        status, headers, body = self.server.pages.get(self.path, (404, {}, b"gone"))
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass  # the reader stopped in the middle


@pytest.fixture
def site(monkeypatch):
    """A web site on this computer that the reader takes for a public one, under
    the name good.example. Every other name leads where the test says."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    html = {"content-type": "text/html; charset=utf-8"}
    server.pages = {"/": (200, {**html, "set-cookie": "id=1"}, PAGE.encode())}
    server.seen, server.names = [], {"good.example": ["127.0.0.1"]}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f"http://good.example:{server.server_port}"

    def resolve(host, port):
        if host in server.names:
            return server.names[host]
        raise OSError("unknown")

    real = web_search.is_public
    monkeypatch.setattr(web_search, "_resolve", resolve)
    # only the test's own site counts as public, and only by its name
    monkeypatch.setattr(
        web_search, "is_public", lambda ip: ip == "127.0.0.1" and server.trust or real(ip)
    )
    server.trust, server.html = True, html
    yield server
    server.shutdown()


def test_a_page_comes_as_text(site):
    said = Reader().read(site.url + "/", 1)
    assert "The title" in said and f"{site.url}/" in said
    assert "Tides\nHigh water at 9.\n- one\n- two\nمرحبا" in said
    for left_out in ("alert", "p{}", "Home About"):
        assert left_out not in said
    path, headers = site.seen[0]
    names = {k.lower() for k in headers}
    assert path == "/" and "cookie" not in names and headers["User-Agent"].startswith("Lycosa/")


def test_a_long_page_comes_in_parts_and_is_fetched_once(site):
    text = "\n".join(f"<p>line {i} {'x' * 60}</p>" for i in range(500))
    site.pages["/long"] = (200, site.html, text.encode())
    reader = Reader()
    first, second = reader.read(site.url + "/long", 1), reader.read(site.url + "/long", 2)
    assert "Part 1 of 3" in first and "part: 2" in first and "line 0 " in first
    assert "Part 2 of 3" in second and "line 0 " not in second
    assert len(first) < 14_000 and len(site.seen) == 1
    with pytest.raises(PageRefused, match="3 parts"):
        reader.read(site.url + "/long", 4)


@pytest.mark.parametrize(
    "address",
    [
        "http://localhost/",
        "http://localhost:8000/api",
        "http://127.0.0.1/",
        "http://127.1/",
        "http://2130706433/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://0.0.0.0/",
        "http://10.0.0.5/",
        "http://172.16.3.4/",
        "http://192.168.1.1/",
        "http://100.64.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[fe80::1]/",
        "http://[fd00::1]/",
        "http://[64:ff9b::7f00:1]/",
        "http://224.0.0.1/",
        "http://router.local/",
        "http://nas.home.arpa/",
        "http://printer/",
    ],
)
def test_this_computer_and_the_home_network_are_refused(site, address):
    site.trust = False
    with pytest.raises(PageRefused):
        Reader().read(address, 1)
    assert site.seen == []


@pytest.mark.parametrize(
    "address",
    ["file:///etc/passwd", "ftp://good.example/", "javascript:alert(1)", "good.example", ""]
    + ["http://user:pw@good.example/", "http://good.example:99999/", "http://"],
)
def test_only_plain_web_addresses(site, address):
    with pytest.raises(PageRefused):
        Reader().read(address, 1)
    assert site.seen == []


def test_a_name_that_leads_home_is_refused(site):
    site.trust = False
    for leads_to in (["192.168.1.7"], ["93.184.216.34", "127.0.0.1"], ["::1"]):
        site.names["evil.example"] = leads_to
        with pytest.raises(PageRefused, match="network"):
            Reader().read("http://evil.example/", 1)
    assert site.seen == []


def test_a_redirect_is_checked_again(site):
    port = site.server_port
    site.pages["/ok"] = (302, {"location": "/"}, b"")
    assert "Tides" in Reader().read(site.url + "/ok", 1)
    site.names["evil.example"] = ["192.168.1.7"]
    for target in ("http://192.168.1.1/", "http://evil.example/", "file:///etc/passwd"):
        site.pages["/away"] = (302, {"location": target}, b"")
        with pytest.raises(PageRefused):
            Reader().read(site.url + "/away", 1)
    site.pages["/round"] = (301, {"location": f"http://good.example:{port}/round"}, b"")
    with pytest.raises(PageRefused, match="redirect"):
        Reader().read(site.url + "/round", 1)


def test_the_address_is_checked_where_it_is_used(site):
    """A name can lead somewhere else a moment later. The reader looks it up once
    and connects to exactly the address that it checked."""
    looked = []

    def changing(host, port):
        looked.append(host)
        return ["127.0.0.1"] if len(looked) == 1 else ["192.168.1.1"]

    web_search._resolve, before = changing, web_search._resolve
    try:
        assert "Tides" in Reader().read(site.url + "/", 1)
    finally:
        web_search._resolve = before
    assert looked == ["good.example"]


def test_what_is_no_text_or_too_much_is_refused(site, monkeypatch):
    site.pages["/pdf"] = (200, {"content-type": "application/pdf"}, b"%PDF")
    site.pages["/gone"] = (410, site.html, b"")
    site.pages["/empty"] = (200, site.html, b"<html><script>go()</script></html>")
    for path, why in (("/pdf", "PDF"), ("/gone", "410"), ("/empty", "no text")):
        with pytest.raises(PageRefused, match=why):
            Reader().read(site.url + path, 1)
    monkeypatch.setattr(web_search, "MAX_PAGE_BYTES", 5_000)
    site.pages["/big"] = (200, site.html, b"<p>" + b"word " * 5_000)
    assert "cut" in Reader().read(site.url + "/big", 1)


# --- as an MCP server -------------------------------------------------------------


def servers(tmp_path: Path, **own) -> McpServers:
    return McpServers(tmp_path / "mcp.json", own)


def test_the_agent_lists_the_two_tools(tmp_path):
    settings = AgentSettings(web_search="exa,parallel", mcp_file=str(tmp_path / "mcp.json"))
    found = _mcp_servers(settings)
    try:
        for _ in range(3):  # a slow computer needs more than one look
            if offered := {t["id"]: t for t in found.tools()}:
                break
            time.sleep(1)
        assert list(offered) == ["mcp__lycosa_web__web_search", "mcp__lycosa_web__web_fetch"]
        about = offered["mcp__lycosa_web__web_search"]["description"]
        assert "Exa" in about and "Parallel" in about  # where the words go
        assert offered["mcp__lycosa_web__web_search"]["schema"]["required"] == ["query"]
        # a refusal is an answer for the model, not a crash
        said, failed = found.call(
            "c1", "mcp__lycosa_web__web_fetch", {"url": "http://localhost:8000/"}
        )
        assert failed and "this computer" in said["content"]
        said, failed = found.call("c2", "mcp__lycosa_web__web_search", {"query": " "})
        assert failed
        # the process got no key and no setting of Lycosa
        assert found.describe()[0]["status"] == "ready"
    finally:
        found.shutdown()


def test_without_the_setting_there_is_no_web(tmp_path):
    found = _mcp_servers(AgentSettings(mcp_file=str(tmp_path / "mcp.json")))
    assert found.tools() == [] and found.describe() == []


def test_the_users_own_servers_stay_and_cannot_take_its_name(tmp_path):
    fake = [str(Path(__file__).parent / "fake_mcp.py"), "legacy"]
    mine = {"command": sys.executable, "args": fake}
    (tmp_path / "mcp.json").write_text(
        json.dumps({"mcpServers": {"mine": mine, "lycosa_web": mine}}), encoding="utf-8"
    )
    settings = AgentSettings(web_search="exa", mcp_file=str(tmp_path / "mcp.json"))
    found = _mcp_servers(settings)
    try:
        for _ in range(3):
            ids = [t["id"] for t in found.tools()]
            if len({i.split("__")[1] for i in ids}) == 2:
                break
            time.sleep(1)
        assert "mcp__mine__say" in ids and "mcp__lycosa_web__say" not in ids
        assert "mcp__lycosa_web__web_search" in ids
    finally:
        found.shutdown()


def test_a_wrong_setting_is_said_at_the_start():
    with pytest.raises(ValueError, match="exa, parallel, duckduckgo or searxng"):
        AgentSettings(web_search="google")
    with pytest.raises(ValueError, match="LYCOSA_SEARXNG_URL"):
        AgentSettings(web_search="searxng")
    assert AgentSettings(web_search="searxng", searxng_url="http://127.0.0.1:8888").web_search
