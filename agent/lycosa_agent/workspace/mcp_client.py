"""Tools from the user's own MCP servers (playbook Phases F and H, ADR-059).

This computer's owner lists the servers in a file, in the format other MCP
clients use: {"mcpServers": {"name": {"command": ...} or {"url": ...}}}. The
controller can't add one. A server is started or called only when an agent
with tools works here, its tools are named mcp__<server>__<tool>, and every
call needs the controller's signature for exactly that call (tools.py).

Protocol: revision 2026-07-28 (no session, metadata on each request) and the
older ones that open with `initialize` (2024-11-05 to 2025-11-25), over stdio
or Streamable HTTP. Which one a server speaks is asked first, as the
specification says. Not supported: the old HTTP+SSE transport, signing in to
a server with OAuth, and servers that ask the user for input.

What a server says, its tool descriptions and annotations included, is data
from outside: it never decides what may run. This is not a sandbox either: a
server started here has this account's permissions, without Lycosa's keys.
"""

import base64
import hashlib
import itertools
import json
import logging
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from lycosa_agent import __version__
from lycosa_agent.workspace.shell import _kill_tree, clean_environment

logger = logging.getLogger("lycosa.agent.mcp")

PREFIX = "mcp__"
MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
UNSUPPORTED_VERSION = -32022
# answers only a server of the new protocol gives: header mismatch, missing
# client capability, unsupported version
MODERN_ERRORS = (-32020, -32021, UNSUPPORTED_VERSION)

START_SECONDS = 30.0  # a first `npx` downloads the server
LISTING_WAIT_SECONDS = 4.0  # the controller asks for the tools before each turn
RELIST_SECONDS = 120.0
RETRY_SECONDS = 30.0  # before a server that failed is tried again
CALL_SECONDS = 120.0
MAX_MESSAGE_BYTES = 10 * 1024 * 1024
MAX_SERVERS = 20
MAX_TOOLS = 100
MAX_SCHEMA_CHARS = 8_000
MAX_ARGUMENT_CHARS = 200_000
SERVER_NAME = re.compile(r"[A-Za-z0-9_-]{1,24}")
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
CLIENT = {"name": "lycosa-agent", "version": __version__}


class McpError(Exception):
    code = "mcp_failed"


class McpTimeout(McpError):
    code = "timeout"


class McpCancelled(McpError):
    code = "cancelled"


class SessionGone(McpError):
    """An older HTTP server forgot this client; it has to say hello again."""


class RpcError(McpError):
    """The server answered with a JSON-RPC error."""

    def __init__(self, error: Any) -> None:
        error = error if isinstance(error, dict) else {}
        self.rpc_code = error.get("code")
        self.data = error.get("data") if isinstance(error.get("data"), dict) else {}
        super().__init__(str(error.get("message") or "the server refused the request")[:500])


# --- one server --------------------------------------------------------------------


class _Link:
    """One connection. `_send` carries a request and returns its result."""

    def __init__(self) -> None:
        self.version = MODERN
        self.modern = True
        self._ids = itertools.count(1)

    def _send(
        self, method: str, params: dict[str, Any], seconds: float, stop: threading.Event | None
    ) -> dict[str, Any]:
        raise NotImplementedError

    def _notify(self, method: str) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    @property
    def alive(self) -> bool:
        return True

    def open(self) -> None:
        """Find out which protocol the server speaks. Anything but an answer of
        the new one means an older server."""
        try:
            found = self.request("server/discover", {}, START_SECONDS)
            versions = found.get("supportedVersions")
        except RpcError as exc:
            if exc.rpc_code not in MODERN_ERRORS:
                return self._initialize()
            versions = exc.data.get("supported") if exc.rpc_code == UNSUPPORTED_VERSION else None
            if versions is None:
                raise
        except McpTimeout:
            return self._initialize()
        if not isinstance(versions, list):
            return self._initialize()
        if MODERN not in versions:
            if any(v in LEGACY for v in versions):
                return self._initialize()
            raise McpError(f"it speaks other MCP versions than Lycosa: {versions}"[:300])

    def _initialize(self) -> None:
        self.modern, self.version = False, LEGACY[0]
        hello = {"protocolVersion": LEGACY[0], "capabilities": {}, "clientInfo": CLIENT}
        answer = self.request("initialize", hello, START_SECONDS)
        version = answer.get("protocolVersion")
        if version not in LEGACY:
            raise McpError(f"it speaks MCP version {str(version)[:40]}, which Lycosa doesn't know")
        self.version = version
        self._notify("notifications/initialized")

    def request(
        self,
        method: str,
        params: dict[str, Any],
        seconds: float,
        stop: threading.Event | None = None,
    ) -> dict[str, Any]:
        if self.modern:
            meta = {"protocolVersion": MODERN, "clientInfo": CLIENT, "clientCapabilities": {}}
            named = {f"io.modelcontextprotocol/{k}": v for k, v in meta.items()}
            params = {**params, "_meta": named}
        return self._send(method, params, seconds, stop)


def _result(message: dict[str, Any]) -> dict[str, Any]:
    if "error" in message:
        raise RpcError(message["error"])
    result = message.get("result")
    if not isinstance(result, dict):
        raise McpError("the server's answer has no result")
    return result


class StdioLink(_Link):
    """A program on this computer: one JSON message per line on stdin and stdout."""

    def __init__(self, command: str, args: list[str], env: dict[str, str], folder: Path) -> None:
        super().__init__()
        environment = {**clean_environment(), **env}
        # npx and uvx are .cmd files on Windows, which only start by their full name
        program = shutil.which(command, path=environment.get("PATH"))
        if program is None:
            raise McpError(f"the program {command} is not installed, or not on the PATH")
        extra: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        folder.mkdir(parents=True, exist_ok=True)
        try:
            self._process = subprocess.Popen(
                [program, *args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=environment,
                cwd=folder,
                **extra,
            )
        except OSError as exc:
            raise McpError(f"it could not start: {exc.strerror or exc}") from None
        self._waiting: dict[int, queue.Queue[dict[str, Any] | None]] = {}
        self._lock = threading.Lock()
        self._said: deque[str] = deque(maxlen=5)
        for read in (self._read_messages, self._read_log):
            threading.Thread(target=read, daemon=True).start()

    @property
    def alive(self) -> bool:
        return self._process.poll() is None

    def _read_log(self) -> None:
        assert self._process.stderr is not None
        for line in iter(lambda: self._process.stderr.readline(4096), b""):  # type: ignore[union-attr]
            if text := line.decode("utf-8", "replace").strip():
                self._said.append(text[:300])

    def _read_messages(self) -> None:
        stdout = self._process.stdout
        assert stdout is not None
        try:
            while line := stdout.readline(MAX_MESSAGE_BYTES + 1):
                if len(line) > MAX_MESSAGE_BYTES:
                    logger.warning("an MCP server sent a message that is too large; stopped it")
                    _kill_tree(self._process)
                    break
                try:
                    message = json.loads(line)
                except ValueError:
                    continue  # some servers print a banner first
                for one in message if isinstance(message, list) else [message]:
                    if isinstance(one, dict):
                        self._take(one)
        except (OSError, ValueError):
            pass  # closed while reading
        with self._lock:
            waiting, self._waiting = list(self._waiting.values()), {}
        for answer in waiting:
            answer.put(None)

    def _take(self, message: dict[str, Any]) -> None:
        if "method" in message:
            # only an older server asks its client something; Lycosa offers nothing
            if "id" in message and not self.modern:
                reply = (
                    {"result": {}}
                    if message["method"] == "ping"
                    else {"error": {"code": -32601, "message": "Method not found"}}
                )
                self._write({"id": message["id"], **reply})
            return
        with self._lock:
            answer = self._waiting.pop(message.get("id"), None)  # type: ignore[arg-type]
        if answer is not None:
            answer.put(message)

    def _write(self, message: dict[str, Any]) -> None:
        data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=True).encode() + b"\n"
        try:
            with self._lock:
                assert self._process.stdin is not None
                self._process.stdin.write(data)
                self._process.stdin.flush()
        except (OSError, ValueError):
            raise McpError(self._why_gone()) from None

    def _why_gone(self) -> str:
        time.sleep(0.05)  # its last words may still be on their way
        last = f" Its last message: {self._said[-1]}" if self._said else ""
        return f"the server ended.{last}"

    def _notify(self, method: str) -> None:
        self._write({"method": method})

    def _send(
        self, method: str, params: dict[str, Any], seconds: float, stop: threading.Event | None
    ) -> dict[str, Any]:
        number = next(self._ids)
        answer: queue.Queue[dict[str, Any] | None] = queue.Queue()
        with self._lock:
            self._waiting[number] = answer
        try:
            self._write({"id": number, "method": method, "params": params})
            until = time.monotonic() + seconds
            while True:
                try:
                    message = answer.get(timeout=0.2)
                    break
                except queue.Empty:
                    if stop is not None and stop.is_set():
                        self._cancel(number)
                        raise McpCancelled("stopped") from None
                    if time.monotonic() > until:
                        self._cancel(number)
                        raise McpTimeout(f"no answer after {seconds:.0f} seconds") from None
                    if not self.alive and answer.empty():
                        raise McpError(self._why_gone()) from None
        finally:
            with self._lock:
                self._waiting.pop(number, None)
        if message is None:
            raise McpError(self._why_gone())
        return _result(message)

    def _cancel(self, number: int) -> None:
        try:
            self._write({"method": "notifications/cancelled", "params": {"requestId": number}})
        except McpError:
            pass

    def close(self) -> None:
        """As the specification says: close its input, wait, then end it."""
        try:
            if self._process.stdin is not None:
                self._process.stdin.close()
            self._process.wait(timeout=2)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        if self.alive:
            _kill_tree(self._process)


class HttpLink(_Link):
    """A server at an address: every message is one POST. `direct`: over IPv4 and
    without a proxy, for one that takes nothing else (Exa, web_search.py)."""

    def __init__(self, url: str, headers: dict[str, str], *, direct: bool = False) -> None:
        super().__init__()
        self._url = url
        self._session: str | None = None
        host = httpx.URL(url).host
        # a system proxy must not see calls to this computer
        local = host in ("localhost", "127.0.0.1", "::1")
        self._client = httpx.Client(
            headers=headers,
            follow_redirects=False,
            trust_env=not local and not direct,
            transport=httpx.HTTPTransport(local_address="0.0.0.0") if direct else None,
        )
        self.schemas: dict[str, Any] = {}  # by tool name, for the headers some want

    def request(
        self,
        method: str,
        params: dict[str, Any],
        seconds: float,
        stop: threading.Event | None = None,
    ) -> dict[str, Any]:
        try:
            return super().request(method, params, seconds, stop)
        except SessionGone:  # it refused the request, so nothing ran
            self._initialize()
            return super().request(method, params, seconds, stop)

    def _headers(self, method: str, params: dict[str, Any]) -> dict[str, str]:
        headers = {"Accept": "application/json, text/event-stream"}
        if self.modern:
            headers.update({"MCP-Protocol-Version": MODERN, "Mcp-Method": method})
            if method == "tools/call":
                headers["Mcp-Name"] = _header_value(params["name"])
                headers.update(_parameter_headers(self.schemas.get(params["name"]), params))
        elif method != "initialize":
            headers["MCP-Protocol-Version"] = self.version
            if self._session:
                headers["Mcp-Session-Id"] = self._session
        return headers

    def _notify(self, method: str) -> None:
        self._post({"method": method}, self._headers(method, {}), START_SECONDS, None)

    def _send(
        self, method: str, params: dict[str, Any], seconds: float, stop: threading.Event | None
    ) -> dict[str, Any]:
        number = next(self._ids)
        message = {"id": number, "method": method, "params": params}
        headers = self._headers(method, params)
        done: queue.Queue[Any] = queue.Queue()

        def work() -> None:
            try:
                done.put(self._post(message, headers, seconds, number))
            except Exception as exc:  # noqa: BLE001 — handed to the caller below
                done.put(exc)

        threading.Thread(target=work, daemon=True).start()
        until = time.monotonic() + seconds + 5
        while True:
            try:
                answer = done.get(timeout=0.2)
                break
            except queue.Empty:
                if stop is not None and stop.is_set():
                    raise McpCancelled("stopped") from None
                if time.monotonic() > until:
                    raise McpTimeout(f"no answer after {seconds:.0f} seconds") from None
        if isinstance(answer, httpx.TimeoutException):
            raise McpTimeout(f"no answer after {seconds:.0f} seconds")
        if isinstance(answer, httpx.HTTPError):
            raise McpError(f"it can't be reached: {type(answer).__name__}")
        if isinstance(answer, Exception):
            raise answer
        return _result(answer)

    def _post(
        self, message: dict[str, Any], headers: dict[str, str], seconds: float, number: int | None
    ) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", **message}
        with self._client.stream(
            "POST", self._url, json=body, headers=headers, timeout=seconds
        ) as response:
            if message["method"] == "initialize" and response.is_success:
                self._session = response.headers.get("mcp-session-id")
            if number is None:
                return {}
            kind = response.headers.get("content-type", "")
            if response.is_success and kind.startswith("text/event-stream"):
                return _from_events(response, number)
            data = _read(response)
        try:
            answer = json.loads(data)
        except ValueError:
            answer = None
        if response.status_code == 404 and self._session and message["method"] != "initialize":
            self._session = None
            raise SessionGone("the server ended the session")
        if isinstance(answer, dict) and ("error" in answer or response.is_success):
            return answer
        if response.status_code in (401, 403):
            raise McpError("it needs a sign-in: put its key under headers in the MCP file")
        # to `open`, an older server; to a call, a plain failure
        raise RpcError({"message": f"the server answered with HTTP {response.status_code}"})

    def close(self) -> None:
        self._client.close()


def _read(response: httpx.Response) -> bytes:
    data = bytearray()
    for chunk in response.iter_bytes():
        data += chunk
        if len(data) > MAX_MESSAGE_BYTES:
            raise McpError("its answer is too large")
    return bytes(data)


def _from_events(response: httpx.Response, number: int) -> dict[str, Any]:
    size, lines = 0, []
    for line in response.iter_lines():
        size += len(line)
        if size > MAX_MESSAGE_BYTES:
            raise McpError("its answer is too large")
        if line.startswith("data:"):
            lines.append(line[5:].removeprefix(" "))
        elif not line and lines:
            try:
                message = json.loads("\n".join(lines))
            except ValueError:
                message = None
            lines = []
            for one in message if isinstance(message, list) else [message]:
                if isinstance(one, dict) and one.get("id") == number and "method" not in one:
                    return one
    raise McpError("the server closed the connection before it answered")


# --- parameters a server wants as HTTP headers (x-mcp-header) ------------------------


def _header_value(value: Any) -> str:
    text = str(value).lower() if isinstance(value, bool) else str(value)
    plain = all(" " <= c <= "~" or c == "\t" for c in text) and text == text.strip()
    if plain and not (text.startswith("=?base64?") and text.endswith("?=")):
        return text
    return f"=?base64?{base64.b64encode(text.encode()).decode()}?="


def header_parameters(schema: Any) -> dict[str, tuple[str, ...]]:
    """Header name -> path of the parameter. ValueError for a definition that
    breaks the rules, whose tool must not be offered."""
    found: dict[str, tuple[str, ...]] = {}

    def walk(node: Any, path: tuple[str, ...] | None) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item, None)
        if not isinstance(node, dict):
            return
        if "x-mcp-header" in node:
            name = node["x-mcp-header"]
            if not path or node.get("type") not in ("integer", "string", "boolean"):
                raise ValueError("x-mcp-header on something that is no simple parameter")
            if not isinstance(name, str) or not HEADER_NAME.fullmatch(name):
                raise ValueError("x-mcp-header is no valid header name")
            if name.lower() in {n.lower() for n in found}:
                raise ValueError(f"x-mcp-header {name} is used twice")
            found[name] = path
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                for name, child in value.items():
                    walk(child, None if path is None else (*path, name))
            elif key not in ("default", "enum", "const", "examples"):  # data, not schema
                walk(value, None)

    walk(schema, ())
    return found


def _parameter_headers(schema: Any, params: dict[str, Any]) -> dict[str, str]:
    headers = {}
    for name, path in header_parameters(schema).items():
        value: Any = params.get("arguments")
        for part in path:
            value = value.get(part) if isinstance(value, dict) else None
        if value is not None:
            headers[f"Mcp-Param-{name}"] = _header_value(value)
    return headers


# --- the owner's servers -------------------------------------------------------------


@dataclass
class _Server:
    name: str
    config: dict[str, Any]
    status: str = "starting"  # starting | ready | failed
    error: str | None = None
    link: _Link | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)
    checked: float = 0.0  # time.monotonic() of the last attempt
    busy: threading.Thread | None = None


def _connect(config: dict[str, Any], folder: Path) -> _Link:
    kind = config.get("type")
    if isinstance(url := config.get("url"), str):
        if kind == "sse":
            raise McpError("it uses the old SSE connection, which Lycosa doesn't support")
        if not url.startswith(("http://", "https://")):
            raise McpError("its url must start with http:// or https://")
        return HttpLink(url, _strings(config.get("headers"), "headers"))
    command, args = config.get("command"), config.get("args", [])
    if not isinstance(command, str) or not command:
        raise McpError('it needs a "command" or a "url"')
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise McpError('"args" must be a list of texts')
    return StdioLink(command, args, _strings(config.get("env"), "env"), folder)


def _strings(value: Any, name: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise McpError(f'"{name}" must hold texts only')
    return value


def _list_tools(link: _Link) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    cursor: Any = None
    for _ in range(20):
        params = {"cursor": cursor} if cursor else {}
        page = link.request("tools/list", params, START_SECONDS)
        tools += [t for t in page.get("tools") or [] if isinstance(t, dict)]
        cursor = page.get("nextCursor")
        if not cursor or len(tools) >= MAX_TOOLS:
            break
    return tools[:MAX_TOOLS]


def tool_id(server: str, tool: str) -> str:
    """A name every model provider accepts: letters, digits, _ and -, 64 at most."""
    name = f"{PREFIX}{server}__{re.sub(r'[^A-Za-z0-9_-]', '_', tool)}"
    if len(name) <= 64 and name.endswith(f"__{tool}"):
        return name
    return f"{name[:55]}_{hashlib.sha256(tool.encode()).hexdigest()[:8]}"


class McpServers:
    """`own`: servers that belong to Lycosa itself, under names that the file can't
    take (web search, ADR-071)."""

    def __init__(self, file: Path, own: dict[str, dict[str, Any]] | None = None) -> None:
        self.file = file
        self._own = own or {}
        self.problem: str | None = None  # with the file itself
        self._servers: dict[str, _Server] = {}
        self._seen: tuple[int, int] | None = None
        self._ids: dict[str, tuple[str, str]] = {}  # tool id -> server, tool
        self._running: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    # --- the file ---

    def _configs(self) -> dict[str, dict[str, Any]] | None:
        """None when the file didn't change since the last look."""
        try:
            stat = self.file.stat()
            seen = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            seen = None
        if seen == self._seen and (seen is not None or not self._servers):
            return None
        self._seen, self.problem = seen, None
        if seen is None:
            return {}
        try:
            data = json.loads(self.file.read_text(encoding="utf-8-sig"))
            servers = data["mcpServers"]
            if not isinstance(servers, dict):
                raise TypeError
        except (OSError, ValueError, KeyError, TypeError):
            self.problem = f'{self.file} must look like {{"mcpServers": {{"name": {{...}}}}}}'
            logger.warning("MCP servers: %s", self.problem)
            return {}
        return {
            name: config if isinstance(config, dict) else {}
            for name, config in list(servers.items())[:MAX_SERVERS]
            if not (isinstance(config, dict) and config.get("disabled") is True)
        }

    def refresh(self, wait: float = 0.0) -> None:
        """Follow the file, and start what isn't running. Waits a moment for
        servers that are starting."""
        with self._lock:
            configs = self._configs()
            if configs is None and not self._servers and self._own:
                configs = {}  # there is no file, and that is fine
            if configs is not None:
                configs = {**configs, **self._own}
                for name in list(self._servers):
                    if self._servers[name].config != configs.get(name):
                        self._close(self._servers.pop(name))
                for name, config in configs.items():
                    self._servers.setdefault(name, _Server(name, config))
            busy = [t for s in self._servers.values() if (t := self._check(s)) is not None]
        until = time.monotonic() + wait
        for thread in busy:
            thread.join(max(0.0, until - time.monotonic()))

    def _check(self, server: _Server) -> threading.Thread | None:
        """Start, restart or ask again, where it's time to; the thread doing it."""
        if server.busy is not None and server.busy.is_alive():
            return server.busy
        age = time.monotonic() - server.checked
        gone = server.link is None or not server.link.alive
        if server.checked and age < (RETRY_SECONDS if gone else RELIST_SECONDS):
            if server.status != "ready" or not gone:
                return None  # a server that was ready and ended is started at once
        server.busy = threading.Thread(target=self._start, args=(server,), daemon=True)
        server.busy.start()
        return server.busy

    def _start(self, server: _Server) -> None:
        try:
            if not SERVER_NAME.fullmatch(server.name):
                raise McpError("its name may have letters, digits, _ and -, 24 at most")
            if server.link is None or not server.link.alive:
                server.status, server.link = "starting", None
                link = _connect(server.config, self.file.parent)
                try:
                    link.open()
                except BaseException:
                    link.close()
                    raise
                server.link = link
            server.tools = _list_tools(server.link)
            if isinstance(server.link, HttpLink):
                server.link.schemas = {t.get("name"): t.get("inputSchema") for t in server.tools}
            server.status, server.error = "ready", None
        except McpError as exc:
            server.status, server.error = "failed", str(exc)[:500]
            logger.warning("MCP server %s: %s", server.name, server.error)
        except Exception:  # noqa: BLE001 — one broken server must not end the others
            server.status, server.error = "failed", "something went wrong; see the agent's log"
            logger.exception("MCP server %s", server.name)
        finally:
            server.checked = time.monotonic()

    @staticmethod
    def _close(server: _Server) -> None:
        if server.link is not None:
            threading.Thread(target=server.link.close, daemon=True).start()

    # --- its tools ---

    def describe(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"name": s.name, "status": s.status, "tools": len(s.tools), "error": s.error}
                for s in self._servers.values()
            ]

    def tools(self) -> list[dict[str, Any]]:
        """Ids, descriptions and schemas of what the servers offer now."""
        self.refresh(LISTING_WAIT_SECONDS)
        offered: list[dict[str, Any]] = []
        ids: dict[str, tuple[str, str]] = {}
        with self._lock:
            for server in self._servers.values():
                for tool in server.tools if server.status == "ready" else []:
                    name, schema = tool.get("name"), tool.get("inputSchema")
                    if not isinstance(name, str) or not name or not isinstance(schema, dict):
                        continue
                    if len(json.dumps(schema)) > MAX_SCHEMA_CHARS:
                        logger.warning("MCP tool %s/%s: its schema is too long", server.name, name)
                        continue
                    if isinstance(server.link, HttpLink):
                        try:
                            header_parameters(schema)
                        except ValueError as exc:
                            logger.warning("MCP tool %s/%s left out: %s", server.name, name, exc)
                            continue
                    known = tool_id(server.name, name)
                    if known in ids or len(offered) >= MAX_TOOLS:
                        continue
                    ids[known] = (server.name, name)
                    about = str(tool.get("description") or tool.get("title") or name)[:1000]
                    offered.append(
                        {
                            "id": known,
                            "description": f"[MCP server {server.name}] {about}",
                            "schema": {k: v for k, v in schema.items() if k != "$schema"},
                        }
                    )
            self._ids = ids
        return offered

    def call(self, call_id: str, known: str, arguments: Any) -> tuple[dict[str, Any], bool]:
        """(what the tool said, whether it failed)."""
        if not isinstance(arguments, dict) or len(json.dumps(arguments)) > MAX_ARGUMENT_CHARS:
            raise McpError("the arguments must be an object, and not too long")
        if known not in self._ids:
            self.tools()
        else:
            self.refresh(LISTING_WAIT_SECONDS)
        with self._lock:
            name, tool = self._ids.get(known, ("", ""))
            server = self._servers.get(name)
        if server is None or server.link is None or server.status != "ready":
            why = f": {server.error}" if server is not None and server.error else ""
            raise McpError(f"the MCP server of {known} is not available{why}")
        stop = self._running[call_id] = threading.Event()
        try:
            params = {"name": tool, "arguments": arguments}
            result = server.link.request("tools/call", params, CALL_SECONDS, stop)
        finally:
            self._running.pop(call_id, None)
        if result.get("resultType") == "input_required":
            raise McpError("the server asks for more input, which Lycosa can't give it yet")
        said = {"server": name, "content": _content(result)}
        return said, result.get("isError") is True

    def cancel(self, call_id: str) -> bool:
        stop = self._running.get(call_id)
        if stop is not None:
            stop.set()
        return stop is not None

    def shutdown(self) -> None:
        with self._lock:
            servers, self._servers = list(self._servers.values()), {}
        for server in servers:
            if server.link is not None:
                server.link.close()


def _content(result: dict[str, Any]) -> str:
    """The text of a tool's answer. Pictures and sound are named, not sent."""
    parts = []
    for item in result.get("content") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        resource = item.get("resource") if isinstance(item.get("resource"), dict) else {}
        if kind == "text":
            parts.append(str(item.get("text") or ""))
        elif kind == "resource" and isinstance(resource.get("text"), str):
            parts.append(f"{resource.get('uri')}\n{resource['text']}")
        elif kind == "resource_link":
            parts.append(f"[{item.get('name') or 'link'}: {item.get('uri')}]")
        else:
            media = item.get("mimeType") or resource.get("mimeType") or "data"
            parts.append(f"[{kind or 'content'} ({media}), not shown]")
    if not parts and "structuredContent" in result:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(parts)


def report(servers: McpServers, show: Callable[[str], None]) -> bool:
    """`lycosa-agent mcp`: start every server once and say what it offers."""
    servers.refresh(START_SECONDS * 3)
    if servers.problem:
        show(servers.problem)
        return False
    offered, states = servers.tools(), servers.describe()
    if not states:
        show(f"No MCP servers. Lycosa reads them from {servers.file}")
        return True
    for state in states:
        show(f"{state['name']}: {state['status']}" + (f" ({e})" if (e := state["error"]) else ""))
        for tool in offered:
            if tool["id"].startswith(f"{PREFIX}{state['name']}__"):
                show(f"  {tool['id']}")
    return all(state["status"] == "ready" for state in states)
