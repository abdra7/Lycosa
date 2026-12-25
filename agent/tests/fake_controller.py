"""A controller stand-in on a real socket, for tests of the agent's side.

It answers like the real API (paths, error envelope, `Date` header) and
records what it received, so tests can check what was sent and when.
"""

import json
import threading
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

GOOD_KEY = "lyc_0123abcd_" + "A" * 43


def envelope(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


class FakeController:
    def __init__(self, *, key: str = GOOD_KEY, version: str = "0.7.0", clock_offset: int = 0):
        self.key = key
        self.version = version
        self.clock_offset = clock_offset  # seconds the controller's clock is ahead
        self.role = "node"
        self.requests: list[tuple[str, str]] = []
        self.registrations: list[dict[str, Any]] = []
        self.heartbeats = 0
        # answers to override, by path: (status, JSON body or raw bytes)
        self.answers: dict[str, tuple[int, Any]] = {}
        self.on_register = lambda body: None
        # after this many accepted heartbeats, answer with this (status, code, message)
        self.after: tuple[int, int, str, str] | None = None
        self.keys_seen: list[tuple[str, str | None]] = []

    def __enter__(self) -> "FakeController":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # noqa: D102 - quiet
                pass

            def date_time_string(self, timestamp=None):
                import time

                return formatdate(time.time() + fake.clock_offset, usegmt=True)

            def _send(self, status: int, body: Any) -> None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                kind = "text/html" if isinstance(body, bytes) else "application/json"
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                presented = self.headers.get("X-API-Key")
                fake.requests.append((method, self.path))
                fake.keys_seen.append((self.path, presented))
                if self.path in fake.answers:
                    return self._send(*fake.answers[self.path])
                if self.path == "/healthz":
                    return self._send(200, {"status": "ok", "version": fake.version})
                if presented != fake.key:
                    return self._send(401, envelope("unauthorized", "Invalid API key"))
                if self.path == "/api/v1/me":
                    return self._send(200, {"type": "api_key", "id": "k1", "role": fake.role})
                if self.path == "/api/v1/nodes/register":
                    fake.registrations.append(body)
                    fake.on_register(body)
                    return self._send(201, {"id": "node-1", "recommended_role": "tool"})
                if self.path == "/api/v1/nodes/heartbeat":
                    if fake.after is not None and fake.heartbeats >= fake.after[0]:
                        _, status, code, message = fake.after
                        return self._send(status, envelope(code, message))
                    fake.heartbeats += 1
                    return self._send(200, {"status": "ok", "heartbeat_interval_seconds": 0})
                return self._send(404, envelope("not_found", "Not Found"))

            def do_GET(self):  # noqa: N802
                self._handle("GET")

            def do_POST(self):  # noqa: N802
                self._handle("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
