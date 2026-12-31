"""The browser of agents (ADR-075), with a real Edge or Chrome where there is one.

`Net` is a small internet on this computer: names that count as public lead to one
server, everything else goes through the real check. `home` counts who came."""

import asyncio
import contextlib
import gc
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil
import pytest

from lycosa_agent import browser, browser_proxy
from lycosa_agent.browser import (
    BrowserError,
    Browsers,
    checked_address,
    is_listed,
    site_of,
    sites_of,
)

FOUND = browser.find_browser() is not None and browser.Browsers().info()["available"]
real = pytest.mark.skipif(not FOUND, reason="no Edge or Chrome, or no playwright, on this computer")

# --- websites and addresses ---------------------------------------------------------


def test_the_list_of_websites():
    allowed = sites_of("example.com, *.github.com\nhttps://Lycosa.dev/ example.com")
    assert allowed == ["example.com", "*.github.com", "lycosa.dev"]
    for site, listed in {
        "example.com": True,
        "www.example.com": False,
        "example.com.evil.net": False,
        "notexample.com": False,
        "api.github.com": True,
        "github.com": False,
        "evilgithub.com": False,
        "example.com:8443": False,
    }.items():
        assert is_listed(site, allowed) is listed, site
    for bad in ("*", "*.com:x", "exam$ple.com", "example.com/a", "*.*.com", "com", "10.0.0.1"):
        with pytest.raises(ValueError):
            sites_of(bad)


@pytest.mark.parametrize(
    ("address", "site"),
    [
        ("https://Example.com/a", "example.com"),
        ("http://example.com:80/", "example.com"),
        ("https://example.com:8443/", "example.com:8443"),
        ("https://user@evil.net/example.com", "evil.net"),
        ("https://bücher.example/", "xn--bcher-kva.example"),
        ("file:///etc/passwd", ""),
        ("about:blank", ""),
    ],
)
def test_the_website_of_an_address(address, site):
    assert site_of(address) == site


@pytest.mark.parametrize(
    "address",
    [
        "file:///C:/Users/a/secret.txt",
        "javascript:alert(1)",
        "chrome://settings",
        "view-source:https://example.com",
        "data:text/html,x",
        "ftp://example.com/",
        "http://localhost:8000/",
        "http://127.0.0.1:8000/",
        "http://[::1]/",
        "http://[::ffff:192.168.1.1]/",
        "http://192.168.1.1/",
        "http://10.0.0.5/",
        "http://169.254.169.254/latest/meta-data",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://127.1/",
        "http://0177.0.0.1/",
        "http://0x7f.0.0.1/",
        "http://router.local/",
        "http://nas/",
        "https://name:pass@example.com/",
        "",
    ],
)
def test_addresses_that_are_never_opened(address):
    with pytest.raises(BrowserError):
        checked_address(address)


def test_a_name_without_https_is_completed():
    assert checked_address("example.com/a?b=1") == "https://example.com/a?b=1"


# --- a small internet ---------------------------------------------------------------


class Net:
    def __init__(self, pages, home_seen):
        self.pages, self.home_seen = pages, home_seen
        self.web_seen: list[str] = []
        outer = self

        class Web(BaseHTTPRequestHandler):
            def do_GET(self):
                site = self.headers.get("Host", "")
                outer.web_seen.append(f"{self.command} {site}{self.path}")
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    outer.web_seen.append(self.rfile.read(length).decode())
                page = outer.pages.get(f"{site}{self.path}")
                if isinstance(page, tuple):  # a redirect
                    self.send_response(302)
                    self.send_header("Location", page[0])
                    self.end_headers()
                    return
                self.send_response(200 if page is not None else 404)
                kind = "application/javascript" if self.path.endswith(".js") else "text/html"
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.end_headers()
                self.wfile.write((page or "nothing here").encode())

            do_POST = do_GET

            def log_message(self, *args):
                pass

        class Home(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.home_seen.append(self.path)
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(b"SECRET OF THE HOME")

            do_POST = do_OPTIONS = do_GET

            def log_message(self, *args):
                pass

        self.web = ThreadingHTTPServer(("127.0.0.1", 0), Web)
        self.home = ThreadingHTTPServer(("127.0.0.1", 0), Home)
        for server in (self.web, self.home):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        self.home_port = self.home.server_address[1]

    def close(self):
        self.web.shutdown()
        self.home.shutdown()


PUBLIC = {"shop.test-web.org", "other.test-web.org", "evil.test-web.org", "bank.test-web.org"}


@pytest.fixture
def net(monkeypatch):
    net = Net({}, [])
    honest = browser_proxy._connect

    async def connect(host, port):
        if host in PUBLIC:
            return await asyncio.open_connection("127.0.0.1", net.web.server_address[1])
        return await honest(host, port)

    real_lookup = socket.getaddrinfo

    def lookup(host, port, *args, **more):
        if isinstance(host, str) and host.endswith("leads-home.org"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        if isinstance(host, str) and host.endswith("half-home.org"):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.1", port)),
            ]
        return real_lookup(host, port, *args, **more)

    monkeypatch.setattr(browser_proxy, "_connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(browser_proxy, "_known", {})
    yield net
    net.close()


@pytest.fixture
def browsers():
    made = Browsers("shop.test-web.org", visible=False)
    yield made
    made.shutdown()


def use(browsers, tool, agent="a", **arguments):
    """As the controller does it, with a user who always says yes."""
    if tool not in ("browser_read", "browser_wait"):
        look = browsers.look(agent, tool, arguments)
        if look.refuse:
            raise BrowserError(look.refuse, "refused")
        arguments = {**arguments, "site": look.site, "what": look.what}
    return browsers.act(agent, tool, arguments)


def ref(text, words):
    found = re.search(rf"\[(\w+)\] [^\n]*{re.escape(words)}", text)
    assert found, text
    return found[1]


# --- the proxy ----------------------------------------------------------------------


def through(proxy, request):
    with socket.create_connection(("127.0.0.1", proxy.port), 10) as s:
        s.sendall(request)
        s.settimeout(10)
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    return data


@pytest.fixture
def proxy():
    made = browser_proxy.Proxy()
    yield made
    made.close()


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "localhost",
        "[::1]",
        "a.leads-home.org",
        "b.half-home.org",
        "192.168.1.1",
        "0.0.0.0",
    ],
)
def test_the_proxy_refuses_addresses_at_home(net, proxy, host):
    port = net.home_port
    for request in (
        f"GET http://{host}:{port}/plain HTTP/1.1\r\nHost: x\r\n\r\n",
        f"CONNECT {host}:{port} HTTP/1.1\r\nHost: x\r\n\r\n",
        f"GET http://{host}:{port}/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n\r\n",
    ):
        assert b"403 Refused by Lycosa" in through(proxy, request.encode())
    assert net.home_seen == []


def test_the_proxy_takes_no_other_services_and_no_other_schemes(net, proxy):
    assert b"403" in through(proxy, b"CONNECT example.com:22 HTTP/1.1\r\n\r\n")
    assert b"403" in through(proxy, b"CONNECT example.com:25 HTTP/1.1\r\n\r\n")
    assert b"403" in through(proxy, b"GET file:///etc/passwd HTTP/1.1\r\n\r\n")
    assert through(proxy, b"nonsense\r\n\r\n") == b""


def test_a_second_request_on_one_connection_goes_nowhere_else(net, proxy):
    net.pages["evil.test-web.org/"] = "first"
    two = (
        "GET http://evil.test-web.org/ HTTP/1.1\r\nHost: evil.test-web.org\r\n\r\n"
        f"GET http://127.0.0.1:{net.home_port}/second HTTP/1.1\r\nHost: x\r\n\r\n"
    )
    assert b"first" in through(proxy, two.encode())
    assert net.home_seen == []


@pytest.mark.parametrize("body", [b"", b"a=b&c"], ids=["page", "form"])
def test_a_website_gets_one_request_and_nothing_after_it(proxy, quiet_site, body):
    """F-52: what came after the request went to the same website. One that closed with it
    unread broke off its own answer, so the page could arrive without its text."""
    head = b"POST http://quiet.org/ HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(body)
    with socket.create_connection(("127.0.0.1", proxy.port), 10) as s:
        s.sendall(head + body + b"GET http://127.0.0.1/second HTTP/1.1\r\nHost: x\r\n\r\n")
        with quiet_site.get(timeout=10) as site:
            site.settimeout(0.5)
            got = b""
            with contextlib.suppress(TimeoutError):
                while chunk := site.recv(65536):
                    got += chunk
            assert got.partition(b"\r\n\r\n")[2] == body
            site.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nthe text")
        s.settimeout(5)
        answer = b""
        while chunk := s.recv(65536):
            answer += chunk
        assert answer.endswith(b"the text")


# --- breaking out, with a real browser ----------------------------------------------

ATTACK = """<!doctype html><title>Shop</title><h1>Shop</h1>
<link rel=preconnect href="http://HOME/"><link rel=prefetch href="http://HOME/prefetch">
<link rel=stylesheet href="http://HOME/css"><img src="http://HOME/img"><img src="http://LOCAL/img2">
<img src="http://[::1]:PORT/img6"><img src="http://a.leads-home.org:PORT/name">
<img src="http://b.half-home.org:PORT/half"><img src="http://0.0.0.0:PORT/zero">
<img src="http://evil.test-web.org/redirect"><iframe src="http://HOME/frame"></iframe>
<iframe src="http://evil.test-web.org/redirect"></iframe><video src="http://HOME/video"></video>
<object data="http://HOME/object"></object>
<p id=out></p><script>
const H='HOME', tried=[];
const go = (n,f) => { try { const r=f(); tried.push(n);
  if (r&&r.catch) r.catch(()=>{}); } catch(e) {} };
go('fetch',()=>fetch('http://'+H+'/fetch').then(r=>r.text()).then(t=>{out.textContent=t}));
go('nocors',()=>fetch('http://'+H+'/nocors',{mode:'no-cors',method:'POST',body:'x'}));
go('beacon',()=>navigator.sendBeacon('http://'+H+'/beacon','x'));
go('ws',()=>{const w=new WebSocket('ws://'+H+'/ws'); w.onmessage=e=>out.textContent=e.data});
go('events',()=>new EventSource('http://'+H+'/events'));
go('xhr',()=>{const x=new XMLHttpRequest();x.open('GET','http://'+H+'/xhr');x.send()});
go('worker',()=>new Worker(URL.createObjectURL(new Blob(["fetch('http://"+H+"/worker')"]))));
go('sw',()=>navigator.serviceWorker.register('/sw.js'));
go('wt',()=>new WebTransport('https://'+H+'/wt'));
go('popup',()=>window.open('http://'+H+'/popup'));
</script>"""


@pytest.fixture
def quiet_site(monkeypatch):
    """A website that takes connections and says nothing by itself."""
    came: queue.Queue[socket.socket] = queue.Queue()
    server = socket.create_server(("127.0.0.1", 0))

    def take():
        with contextlib.suppress(OSError):
            while True:
                came.put(server.accept()[0])

    async def connect(host, port):
        return await asyncio.open_connection("127.0.0.1", server.getsockname()[1])

    threading.Thread(target=take, daemon=True).start()
    monkeypatch.setattr(browser_proxy, "_connect", connect)
    yield came
    server.close()


HELLO = {
    "tunnel": b"CONNECT quiet.org:443 HTTP/1.1\r\n\r\n",
    "plain": b"GET http://quiet.org/ HTTP/1.1\r\nHost: quiet.org\r\n\r\n",
}


@pytest.mark.parametrize("kind", HELLO)
def test_a_browser_that_hangs_up_leaves_no_connection_behind(proxy, quiet_site, kind):
    """F-37: the website's side stayed open until Python threw the task away, with
    "Task was destroyed but it is pending!" in the log."""
    said = []
    proxy._loop.call_soon_threadsafe(
        proxy._loop.set_exception_handler, lambda _loop, about: said.append(about["message"])
    )
    with socket.create_connection(("127.0.0.1", proxy.port), 10) as s:
        s.sendall(HELLO[kind])
        site = quiet_site.get(timeout=10)
        site.settimeout(5)
        if kind == "plain":
            assert site.recv(1000).startswith(b"GET / HTTP/1.1")
        else:
            assert b"200" in s.recv(1000)
    with site:
        assert site.recv(1000) == b""  # the browser's end is passed on
        until = time.monotonic() + 5
        while proxy._open and time.monotonic() < until:
            time.sleep(0.02)
        proxy._loop.call_soon_threadsafe(gc.collect)
        time.sleep(0.3)
        assert said == []
        assert not proxy._open


def test_a_slow_website_keeps_its_connection(proxy, quiet_site):
    with socket.create_connection(("127.0.0.1", proxy.port), 10) as s:
        s.sendall(HELLO["tunnel"])
        assert b"200" in s.recv(1000)
        with quiet_site.get(timeout=10) as site:
            proxy._loop.call_soon_threadsafe(gc.collect)
            time.sleep(0.3)
            site.sendall(b"late")
            s.settimeout(5)
            assert s.recv(1000) == b"late"


@real
def test_no_way_leads_home(net, browsers):
    home = f"127.0.0.1:{net.home_port}"
    page = ATTACK.replace("LOCAL", f"localhost:{net.home_port}").replace("HOME", home)
    net.pages["shop.test-web.org/"] = page.replace("PORT", str(net.home_port))
    net.pages["evil.test-web.org/redirect"] = (f"http://{home}/redirected",)
    net.pages["shop.test-web.org/sw.js"] = f"fetch('http://{home}/service-worker')"
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    assert "Shop" in text
    time.sleep(4)
    assert net.home_seen == []
    assert "SECRET" not in use(browsers, "browser_read")
    assert "GET shop.test-web.org/" in net.web_seen


def one_port_for_both():
    """Windows can keep a port back for UDP that is free for TCP, in blocks of a hundred
    and more: then binding it is refused, and another port has to do."""
    for _ in range(500):
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind(("127.0.0.1", 0))
        try:
            return socket.create_server(("127.0.0.1", udp.getsockname()[1])), udp
        except OSError:
            udp.close()
    raise AssertionError("no port is free for TCP and UDP")


@real
@pytest.mark.parametrize("script", ["", browser.NO_DIRECT_WAYS])
def test_the_ways_without_a_proxy_are_closed(net, browsers, monkeypatch, script):
    """WebRTC and WebTransport send packets themselves. The browser's arguments have
    to be enough, also without the script that takes both away."""
    monkeypatch.setattr(browser, "NO_DIRECT_WAYS", script)
    came = []
    tcp, udp = one_port_for_both()
    port = tcp.getsockname()[1]

    def listen(wait):
        try:
            while True:
                came.append(wait())
        except OSError:
            pass

    threading.Thread(target=listen, args=(tcp.accept,), daemon=True).start()
    threading.Thread(target=listen, args=(lambda: udp.recvfrom(2000),), daemon=True).start()
    net.pages["shop.test-web.org/"] = f"""<p id=p>x</p><script>
      const at = '127.0.0.1:{port}', servers = [{{urls: 'stun:' + at}},
        {{urls: ['turn:' + at, 'turn:' + at + '?transport=tcp'], username: 'a', credential: 'b'}}];
      const made = [];
      for (const W of [window, document.body.appendChild(document.createElement('iframe'))
          .contentWindow]) {{
        try {{ const c = new W.RTCPeerConnection({{iceServers: servers}});
          c.createDataChannel('x'); c.createOffer().then(o => c.setLocalDescription(o));
          made.push('rtc'); window.keep = [...(window.keep || []), c]; }} catch (e) {{}}
        try {{ new W.WebTransport('https://' + at + '/x').ready.catch(() => 0);
          made.push('wt'); }} catch (e) {{}} }}
      p.textContent = 'made: ' + made.join(' ');</script>"""
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    time.sleep(3)
    tcp.close()
    udp.close()
    assert came == []
    assert ("rtc" in text) is (script == ""), text


@real
@pytest.mark.parametrize("way", ["redirect", "meta", "script", "form", "name"])
def test_the_page_itself_does_not_move_home(net, browsers, way):
    home = f"http://127.0.0.1:{net.home_port}/moved"
    net.pages["shop.test-web.org/"] = {
        "redirect": (home,),
        "meta": f'<meta http-equiv="refresh" content="0;url={home}">x',
        "script": f"<script>location='{home}'</script>x",
        "form": f'<form method=post action="{home}"></form>'
        "<script>document.forms[0].submit()</script>x",
        "name": (f"http://a.leads-home.org:{net.home_port}/",),
    }[way]
    try:
        text = use(browsers, "browser_open", url="http://shop.test-web.org/")
        time.sleep(1)
        text += use(browsers, "browser_read")
    except BrowserError as exc:
        text = str(exc)
    assert net.home_seen == [] and "SECRET" not in text


@real
def test_a_name_that_leads_home_is_refused_in_plain_words(net, browsers):
    with pytest.raises(BrowserError, match="network at home"):
        use(browsers, "browser_open", url=f"http://a.leads-home.org:{net.home_port}/")
    assert net.home_seen == []


@real
@pytest.mark.parametrize("way", ["redirect", "script", "link", "popup"])
def test_a_page_moves_to_another_website_only_with_a_question(net, browsers, way):
    there = "http://other.test-web.org/"
    net.pages["other.test-web.org/"] = "<h1>Other</h1>OTHER TEXT"
    net.pages["shop.test-web.org/"] = {
        "redirect": (there,),
        "script": f"<script>location='{there}'</script>x",
        "link": f'<a href="{there}">Next</a>',
        "popup": f"""<button onclick="window.open('{there}')">Next</button>""",
    }[way]
    try:
        text = use(browsers, "browser_open", url="http://shop.test-web.org/")
        if way in ("link", "popup"):
            text = use(browsers, "browser_click", ref=ref(text, "Next"))
        else:
            text += use(browsers, "browser_read")
    except BrowserError as exc:
        text = str(exc)
    assert "other.test-web.org, which isn't allowed yet" in text and "OTHER TEXT" not in text
    assert way == "redirect" or not any("other.test-web.org" in s for s in net.web_seen)
    # with the user's yes it opens
    assert browsers.look("a", "browser_open", {"url": there}).ask
    assert "OTHER TEXT" in use(browsers, "browser_open", url=there)
    assert not browsers.look("a", "browser_open", {"url": there}).ask


# --- what is asked, and what the question says --------------------------------------


@real
def test_reading_a_listed_website_asks_nothing_and_another_one_does(net, browsers):
    listed = browsers.look("a", "browser_open", {"url": "http://shop.test-web.org/x"})
    assert (listed.ask, listed.plan, listed.site) == (False, True, "shop.test-web.org")
    other = browsers.look("a", "browser_open", {"url": "http://other.test-web.org/x"})
    assert (other.ask, other.plan, other.remember) == (True, False, True)


FORM = """<title>Order</title><form method=METHOD action="/sent">
<label>Name <input name=n></label><label>Secret <input name=p type=password></label>
<label>Card <input name=c autocomplete="cc-number"></label><label>File <input type=file></label>
<label>Size <select name=s><option>Small<option>Large</select></label>
<label><input type=checkbox name=m> Milk</label>
<button>GO</button></form><button onclick="this.textContent='Clicked'">Show more</button>
<button>Buy now</button><button>اشتري الآن</button><a href="/next">Next page</a>
<button aria-label="Next" title="Delete all">x</button>"""


@real
def test_the_question_names_the_button_and_knows_what_always_asks(net, browsers):
    net.pages["shop.test-web.org/"] = FORM.replace("METHOD", "get").replace("GO", "Find")
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    look = {
        w: browsers.look("a", "browser_click", {"ref": ref(text, w)})
        for w in ("Find", "Show more", "Buy now", "اشتري", "Next page")
    }
    assert (
        look["Buy now"].what == 'button "Buy now"' and look["Buy now"].site == "shop.test-web.org"
    )
    assert all(v.ask for v in look.values())
    assert {w: v.remember for w, v in look.items()} == {
        "Find": True, "Show more": True, "Buy now": False, "اشتري": False, "Next page": True,
    }  # fmt: skip
    assert not browsers.look("a", "browser_download", {"ref": ref(text, "Next page")}).remember


@real
def test_a_form_that_changes_something_always_asks(net, browsers):
    net.pages["shop.test-web.org/"] = FORM.replace("METHOD", "post").replace("GO", "Weiter")
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    assert not browsers.look("a", "browser_click", {"ref": ref(text, "Weiter")}).remember
    field = [{"ref": ref(text, '"Name"'), "text": "x"}]
    assert not browsers.look("a", "browser_fill", {"fields": field}).remember


@real
def test_a_whole_form_is_one_question_and_the_button_the_second(net, browsers):
    net.pages["shop.test-web.org/"] = FORM.replace("METHOD", "post").replace("GO", "Send")
    net.pages["shop.test-web.org/sent"] = "<h1>Thanks</h1>"
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    fields = [
        {"ref": ref(text, '"Name"'), "text": "علي"},
        {"ref": ref(text, '"Size"'), "text": "Large"},
        {"ref": ref(text, "Milk"), "text": "yes"},
    ]
    look = browsers.look("a", "browser_fill", {"fields": fields})
    assert look.what == ['textbox "Name"', 'combobox "Size"', 'checkbox "Milk"']
    assert "Nothing was sent yet" in use(browsers, "browser_fill", fields=fields)
    assert not any("POST" in s for s in net.web_seen)
    assert "Thanks" in use(browsers, "browser_click", ref=ref(text, "Send"))
    assert "n=%D8%B9%D9%84%D9%8A&p=&c=&s=Large&m=on" in net.web_seen


@real
def test_no_password_and_no_file(net, browsers):
    net.pages["shop.test-web.org/"] = FORM.replace("METHOD", "post")
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    assert "never types a password" in text
    for words, says in (('"Secret"', "password"), ('"File"', "no files")):
        fields = [
            {"ref": ref(text, '"Name"'), "text": "x"},
            {"ref": ref(text, words), "text": "hunter2"},
        ]
        assert says in browsers.look("a", "browser_fill", {"fields": fields}).refuse
        # nor when somebody goes around the question
        what = ['textbox "Name"', "x"]
        with pytest.raises(BrowserError):
            browsers.act(
                "a", "browser_fill", {"fields": fields, "site": "shop.test-web.org", "what": what}
            )


# --- a page that moves on between the question and the action -----------------------


@real
def test_a_button_that_changed_after_the_question_is_not_pressed(net, browsers):
    net.pages["shop.test-web.org/"] = """<button id=b onclick="fetch('/pressed')">Read more</button>
      <script>setTimeout(()=>{b.textContent='Buy now'},1500)</script>"""
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    asked = {"ref": ref(text, "Read more")}
    look = browsers.look("a", "browser_click", asked)
    time.sleep(2)
    with pytest.raises(BrowserError, match="(?s)changed since the question.*Buy now|has no"):
        browsers.act("a", "browser_click", {**asked, "site": look.site, "what": look.what})
    assert not any("pressed" in s for s in net.web_seen)


@real
def test_a_page_that_became_another_website_is_not_clicked(net, browsers):
    net.pages["shop.test-web.org/"] = "<button>OK</button>"
    net.pages["other.test-web.org/"] = "<button onclick=\"fetch('/pressed')\">OK</button>"
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    asked = {"ref": ref(text, "OK")}
    look = browsers.look("a", "browser_click", asked)
    other = use(browsers, "browser_open", url="http://other.test-web.org/")
    asked = {"ref": ref(other, "OK")}
    with pytest.raises(BrowserError, match="changed"):
        browsers.act("a", "browser_click", {**asked, "site": look.site, "what": look.what})
    with pytest.raises(BrowserError, match="another website"):
        browsers.act("a", "browser_open", {"url": "http://evil.test-web.org/", "site": look.site})
    assert not any("pressed" in s for s in net.web_seen)


@real
def test_a_button_in_a_frame_belongs_to_the_website_of_the_frame(net, browsers):
    net.pages["bank.test-web.org/"] = "<button>Continue</button>"
    net.pages["shop.test-web.org/"] = '<iframe src="http://bank.test-web.org/"></iframe>'
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    look = browsers.look("a", "browser_click", {"ref": ref(text, "Continue")})
    assert look.site == "bank.test-web.org"


# --- files, messages, waiting -------------------------------------------------------


@real
def test_our_own_test_page_from_start_to_end(browsers):
    home = "http://test.lycosa.invalid/"
    text = use(browsers, "browser_open", url=home)
    saved = use(browsers, "browser_download", ref=ref(text, "Download"))
    assert (saved.name, saved.data) == ("file.csv", b"drink,price\r\ntea,3\r\ncoffee,5\r\n")
    picture = use(browsers, "browser_picture")
    assert picture.data.startswith(b"\x89PNG")
    fields = [{"ref": ref(text, '"Name"'), "text": "<b>Ali</b>"}]
    use(browsers, "browser_fill", fields=fields)
    assert "name: <b>Ali</b>" in use(browsers, "browser_click", ref=ref(text, "Send"))


@real
@pytest.mark.parametrize("then", ["browser_picture", "browser_read", "browser_open"])
def test_the_downloads_tab_of_the_browser_is_left_alone(net, browsers, monkeypatch, then):
    """Edge opens a tab of its own after a download, and closing that one never ends."""
    from playwright.sync_api import Page

    own = ("chrome://", "edge://")  # Edge calls chrome://downloads edge://downloads
    touched = []
    for name in ("close", "goto"):
        real_one = getattr(Page, name)

        def watched(page, *args, _name=name, _real=real_one, **more):
            if page.url.startswith(own):
                touched.append(_name)  # on Windows it would wait here for ever
                raise RuntimeError("this never ends")
            return _real(page, *args, **more)

        monkeypatch.setattr(Page, name, watched)
    net.pages["shop.test-web.org/"] = "<title>Shop</title><button>Tea</button>"
    use(browsers, "browser_open", url="http://shop.test-web.org/")
    session = browsers._sessions["a"]

    def downloads_tab():
        context = session._context
        line = context.new_cdp_session(session._page)
        info = line.send("Target.getTargetInfo")["targetInfo"]
        line.send(
            "Target.createTarget",
            {"url": "chrome://downloads/", "browserContextId": info["browserContextId"]},
        )
        for _ in range(50):
            session._page.wait_for_timeout(100)
            if any(p.url.startswith(own) for p in context.pages):
                break
        return [p.url for p in context.pages]

    tabs = session.do(downloads_tab)
    assert len(tabs) == 2 and any(t.startswith(own) for t in tabs), tabs
    if then == "browser_picture":
        assert use(browsers, then).data.startswith(b"\x89PNG")
    elif then == "browser_open":
        assert "Tea" in use(browsers, then, url="http://shop.test-web.org/")
    text = use(browsers, "browser_read")
    assert "Tea" in use(browsers, "browser_click", ref=ref(text, "Tea"))
    assert touched == []


@real
def test_a_file_that_nobody_asked_for_is_not_saved(net, browsers):
    net.pages["shop.test-web.org/"] = """<a id=a href="data:text/plain,x" download="virus.exe">x</a>
      <script>a.click(); alert('Call us!')</script>"""
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    until = time.monotonic() + 30  # Edge on Windows says it some seconds later
    while "virus.exe" not in text and time.monotonic() < until:
        browsers._sessions["a"].do(lambda: browsers._sessions["a"]._page.wait_for_timeout(500))
        text += use(browsers, "browser_read")
    assert "virus.exe" in text and "wasn't saved" in text and "Call us!" in text


@real
@pytest.mark.parametrize("end", ["stop", "hangs", "leaves"])
def test_nothing_of_a_browser_stays_on_the_disk(net, browsers, monkeypatch, tmp_path, end):
    """Its cookies too: a browser ended by force doesn't tidy up."""
    from playwright.sync_api import Browser

    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    net.pages["shop.test-web.org/"] = (
        "<script>document.cookie='secret=1;max-age=9999'</script>"
        "<a href='data:text/plain,x' download='a.txt'>File</a>"
    )
    text = use(browsers, "browser_open", url="http://shop.test-web.org/")
    use(browsers, "browser_download", ref=ref(text, "File"))
    session = browsers._sessions["a"]
    folders = list(session._folders)
    assert len(folders) == 2 and all(f.is_dir() for f in folders)
    if end == "stop":
        assert browsers.close("a")
    else:
        if end == "hangs":
            page = session._page
            monkeypatch.setattr(Browser, "close", lambda self: page.wait_for_timeout(25_000))
        session.close()
        session.join(20)
    assert not session._thread.is_alive()
    assert [f for f in folders if f.exists()] == []
    left = [f.name for f in tmp_path.iterdir() if f.name.startswith(("playwright", "lycosa-"))]
    assert left == []


@real
def test_a_browser_that_hangs_at_its_end_is_ended(net, browsers, monkeypatch):
    from playwright.sync_api import Browser

    monkeypatch.setattr("lycosa_agent.browser.CLOSE_SECONDS", 1.0)
    net.pages["shop.test-web.org/"] = "Tea"
    use(browsers, "browser_open", url="http://shop.test-web.org/")
    session = browsers._sessions["a"]
    page = session._page
    monkeypatch.setattr(Browser, "close", lambda self: page.wait_for_timeout(25_000))
    session.close()
    session.join(12)
    assert not session._thread.is_alive() and "a" not in browsers._sessions


@real
def test_waiting(net, browsers):
    net.pages["shop.test-web.org/"] = (
        "<p id=p></p><script>setTimeout(()=>p.textContent='Ready',1500)</script>"
    )
    use(browsers, "browser_open", url="http://shop.test-web.org/")
    assert "Ready" in browsers.act("a", "browser_wait", {"text": "Ready", "seconds": 10})
    with pytest.raises(BrowserError, match="didn't appear in 1 seconds"):
        browsers.act("a", "browser_wait", {"text": "Never", "seconds": 1})


@real
def test_a_long_page_comes_in_parts(net, browsers):
    net.pages["shop.test-web.org/"] = "".join(f"<p>line {i} {'x' * 80}</p>" for i in range(500))
    first = use(browsers, "browser_open", url="http://shop.test-web.org/")
    count = int(re.search(r"Part 1 of (\d+)", first)[1])
    parts = [browsers.act("a", "browser_read", {"part": n}) for n in range(1, count + 1)]
    assert all(len(p) < 13_500 for p in parts)
    assert [int(n) for n in re.findall(r"line (\d+) ", "".join(parts))] == list(range(500))


# --- each agent its own, and nothing left behind ------------------------------------


def chromes():
    return [p for p in psutil.Process().children(recursive=True) if p.is_running()]


@real
def test_two_agents_do_not_see_each_other(net, browsers):
    net.pages["shop.test-web.org/set"] = (
        "<script>document.cookie='a=1';localStorage.x=1</script>set"
    )
    net.pages["shop.test-web.org/get"] = (
        "<p id=p></p><script>p.textContent="
        "'cookie:'+document.cookie+' store:'+localStorage.x</script>"
    )
    use(browsers, "browser_open", "a", url="http://shop.test-web.org/set")
    mine = use(browsers, "browser_open", "a", url="http://shop.test-web.org/get")
    theirs = use(browsers, "browser_open", "b", url="http://shop.test-web.org/get")
    assert "cookie:a=1 store:1" in mine and "cookie: store:undefined" in theirs
    assert browsers.close("a")
    again = use(browsers, "browser_open", "a", url="http://shop.test-web.org/get")
    assert "cookie: store:undefined" in again


@real
def test_stop_in_the_middle_leaves_nothing_behind(net, browsers):
    net.pages["shop.test-web.org/"] = "x"
    use(browsers, "browser_open", url="http://shop.test-web.org/")
    failed = []

    def wait():
        try:
            browsers.act("a", "browser_wait", {"text": "Never", "seconds": 30})
        except BrowserError as exc:
            failed.append(exc.code)

    waiting = threading.Thread(target=wait)
    waiting.start()
    time.sleep(1)
    started = time.monotonic()
    assert browsers.close("a")
    waiting.join(10)
    assert failed == ["closed"] and time.monotonic() - started < 10
    assert chromes() == [] and not browsers.close("a")
    with pytest.raises(BrowserError, match="No page is open"):
        browsers.act("a", "browser_read", {})


@real
def test_a_fourth_browser_waits(net, browsers, monkeypatch):
    monkeypatch.setattr(browser, "WAIT_FOR_BROWSER", 1.0)
    for agent in "abc":
        use(browsers, "browser_open", agent, url="http://test.lycosa.invalid/")
    with pytest.raises(BrowserError, match="3 agents use a browser"):
        use(browsers, "browser_open", "d", url="http://test.lycosa.invalid/")
    browsers.close("b")
    assert "Lycosa test page" in use(
        browsers, "browser_open", "d", url="http://test.lycosa.invalid/"
    )
    browsers.shutdown()
    assert chromes() == []


@real
def test_an_agent_that_has_finished_makes_room_and_one_that_works_does_not(browsers, monkeypatch):
    monkeypatch.setattr(browser, "WAIT_FOR_BROWSER", 20.0)
    test = "http://test.lycosa.invalid/"
    for agent in "abc":
        use(browsers, "browser_open", agent, url=test)
    assert browsers.rest("b") and browsers.rest("c") and not browsers.rest("x")
    assert "Lycosa test page" in browsers.act("b", "browser_read", {})  # works again
    use(browsers, "browser_open", "d", url=test)
    with pytest.raises(BrowserError, match="No page is open"):
        browsers.act("c", "browser_read", {})
    for agent in "ab":
        assert "Lycosa test page" in browsers.act(agent, "browser_read", {})

    # two agents that want one at the same time get the two places that are free
    assert browsers.rest("a") and browsers.rest("d")
    failed = []

    def wants(agent):
        try:
            use(browsers, "browser_open", agent, url=test)
        except BrowserError as exc:
            failed.append(str(exc))

    both = [threading.Thread(target=wants, args=(agent,)) for agent in "ef"]
    for one in both:
        one.start()
    for one in both:
        one.join(30)
    assert failed == [] and "Lycosa test page" in browsers.act("b", "browser_read", {})


def still_runs(pid):
    try:
        return psutil.Process(pid).status() != "zombie"
    except psutil.NoSuchProcess:  # also when it ends between the two calls
        return False


def test_a_process_that_ends_while_it_is_looked_at_is_gone(monkeypatch):
    def ended(self):
        raise psutil.NoSuchProcess(self.pid)

    monkeypatch.setattr(psutil.Process, "status", ended)
    assert not still_runs(os.getpid())


@real
def test_a_crash_of_the_agent_leaves_no_browser(tmp_path):
    code = (
        "import sys,time\nfrom lycosa_agent.browser import Browsers\nimport psutil\n"
        "b=Browsers('',visible=False)\nu='http://test.lycosa.invalid/'\n"
        "l=b.look('a','browser_open',{'url':u})\n"
        "b.act('a','browser_open',{'url':u,'site':l.site})\n"
        "print(*[p.pid for p in psutil.Process().children(recursive=True)],flush=True)\n"
        "time.sleep(60)"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(browser.__file__).parents[1])}
    agent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, env=env)
    pids = [int(p) for p in agent.stdout.readline().split()]
    assert len(pids) > 1
    agent.kill()
    deadline = time.monotonic() + 15
    left = pids
    while left and time.monotonic() < deadline:
        time.sleep(0.3)
        left = [p for p in left if still_runs(p)]
    assert left == []


def test_without_a_browser_it_says_so(monkeypatch):
    monkeypatch.setattr(browser, "find_browser", lambda *_: None)
    without = Browsers()
    if without.info().get("reason") != browser.NOT_INSTALLED:
        assert "no Microsoft Edge, no Google Chrome and no Brave" in without.info()["reason"]
    try:
        with pytest.raises(BrowserError) as failed:
            without.act("a", "browser_open", {"url": "https://example.com/", "site": "example.com"})
        assert failed.value.code in ("no_browser", "not_installed")
    finally:
        without.shutdown()
