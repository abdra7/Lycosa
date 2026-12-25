"""Stand-ins for the programs that run models, on real sockets.

Each answers as its own source or documentation says (read on 2026-12-24), so
these are contract tests: they show that Lycosa follows what is documented,
not that the real program was run.
"""

import contextlib
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

UNAUTHORIZED: dict[str, Any] = {
    "llamacpp": {"error": {"message": "Invalid API Key", "type": "authentication_error"}},
    "vllm": {"error": "Unauthorized"},
}


def _model(id: str, owner: str | None = None, **more: Any) -> dict[str, Any]:
    entry = {"id": id, "object": "model", **more}
    return {**entry, "owned_by": owner} if owner else entry


def _list(*models: dict[str, Any]) -> dict[str, Any]:
    return {"object": "list", "data": list(models)}


# program -> (paths that need no key, paths that do)
PROGRAMS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "llamacpp": (
        {"/health": {"status": "ok"}, "/": b"<html>llama.cpp</html>"},
        {
            "/v1/models": _list(
                _model(
                    "qwen3-8b",
                    "llamacpp",
                    architecture={"input_modalities": ["text"], "output_modalities": ["text"]},
                    meta={
                        "n_ctx": 8192,
                        "n_params": 8030261248,
                        "size": 5027783488,
                        "ftype": "Q4_K_M",
                    },
                )
            )
        },
    ),
    "vllm": (
        {"/version": {"version": "0.24.0"}, "/health": {}},
        {"/v1/models": _list(_model("Qwen/Qwen3-8B", "vllm", max_model_len=40960))},
    ),
    "sglang": ({}, {"/v1/models": _list(_model("qwen", "sglang", max_model_len=32768))}),
    "lmstudio": (
        {},
        {
            "/v1/models": _list(_model("google/gemma-4", "organization_owner"), _model("embed")),
            "/api/v1/models": {
                "models": [
                    {
                        "type": "llm",
                        "key": "google/gemma-4",
                        "architecture": "gemma4",
                        "quantization": {"name": "Q4_K_M", "bits_per_weight": 4},
                        "size_bytes": 17990911801,
                        "params_string": "26B-A4B",
                        "max_context_length": 262144,
                        "capabilities": {
                            "vision": True,
                            "trained_for_tool_use": True,
                            "reasoning": {"allowed_options": ["off", "on"], "default": "on"},
                        },
                    },
                    {
                        "type": "embedding",
                        "key": "embed",
                        "quantization": None,
                        "size_bytes": 84106624,
                        "params_string": None,
                        "max_context_length": 2048,
                    },
                ]
            },
        },
    ),
    "localai": (
        {
            "/.well-known/localai.json": {"version": "v4.9.0", "endpoints": {"models": "/v1"}},
            "/": b"Ollama is running",  # it answers for Ollama too
            "/readyz": b"OK",
        },
        {
            "/v1/models": _list(_model("phi-4"), _model("whisper-1")),
            "/v1/models/capabilities": _list(
                _model("phi-4", capabilities=["chat", "tools"], context_size=4096),
                _model("whisper-1", capabilities=["transcript"]),
            ),
        },
    ),
    "jan": (
        {
            "/openapi.json": {"info": {"title": "Jan API Server Endpoints", "version": "1.0"}},
            "/": b"<html>docs</html>",
        },
        {"/v1/models": _list(_model("jan-v3", "llama.cpp"), _model("gpt-6", "remote"))},
    ),
    "litellm": (
        {"/health/liveliness": "I'm alive!", "/health/readiness": {"status": "healthy"}},
        {"/v1/models": _list(_model("gpt-6", "openai"))},
    ),
    "clawrouter": (
        {
            "/health": {"status": "ok", "authMode": "wallet", "wallet": "0x0", "gateway": "https"},
            "/v1/models": _list(
                _model("blockrun/auto", "blockrun", context_window=128000, tool_calling=True)
            ),
        },
        {},
    ),
    "ollama": (
        {
            "/": b"Ollama is running",
            "/api/version": {"version": "0.32.6"},
            "/api/tags": {"models": [{"name": "llama3.2:1b", "size": 1321098329}]},
            "/v1/models": _list(_model("llama3.2:1b", "library")),
        },
        {},
    ),
    # another program that speaks the OpenAI API and doesn't name itself
    "stranger": ({}, {"/v1/models": _list(_model("some-model", "someone"))}),
    # on vLLM's port there may be this instead
    "lycosa": ({"/healthz": {"status": "ok", "version": "0.7.0"}}, {}),
}


class FakeModelServer:
    def __init__(self, program: str, *, key: str = "", port: int = 0) -> None:
        self.program, self.key, self.port = program, key, port
        self.public, self.private = (dict(part) for part in PROGRAMS[program])
        self.requests: list[tuple[str, str, str | None]] = []
        self.chats: list[dict[str, Any]] = []
        self.usage: dict[str, Any] | None = {"prompt_tokens": 12, "completion_tokens": 3}
        self.chat: tuple[int, Any] | None = None  # another answer to a chat
        self.wait: threading.Event | None = None  # answer only after this
        self.hung_up = threading.Event()  # the caller left before the answer
        self._open: list[socket.socket] = []

    @property
    def origin(self) -> str:
        return f"http://localhost:{self.port}"

    def __enter__(self) -> "FakeModelServer":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # noqa: D102 - quiet
                pass

            def version_string(self) -> str:
                return "llama.cpp" if fake.program == "llamacpp" else "uvicorn"

            def _send(self, status: int, body: Any) -> None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _allowed(self) -> bool:
                sent = self.headers.get("Authorization")
                fake.requests.append((self.command, self.path, sent))
                return not fake.key or sent == f"Bearer {fake.key}"

            def do_GET(self):  # noqa: N802
                allowed = self._allowed()
                if self.path in fake.public:
                    return self._send(200, fake.public[self.path])
                if self.path.startswith(("/v1", "/api")) and not allowed:
                    return self._send(401, UNAUTHORIZED.get(fake.program, {"detail": "no key"}))
                if self.path in fake.private:
                    return self._send(200, fake.private[self.path])
                self._send(404, {"detail": "Not Found"})

            def do_POST(self):  # noqa: N802
                allowed = self._allowed()
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not allowed:
                    return self._send(401, UNAUTHORIZED.get(fake.program, {"detail": "no key"}))
                native = self.path == "/api/chat" and fake.program == "ollama"
                if self.path != "/v1/chat/completions" and not native:
                    return self._send(404, {"detail": "Not Found"})
                fake.chats.append(body)
                if fake.wait is not None:
                    self.connection.settimeout(0.02)
                    while not fake.wait.is_set():
                        with contextlib.suppress(TimeoutError):
                            if self.connection.recv(1) == b"":
                                fake.hung_up.set()
                                return None
                if fake.chat is not None:
                    return self._send(*fake.chat)
                if native:
                    said = f"native: {body['messages'][-1]['content']}"
                    return self._send(
                        200,
                        {
                            "model": body["model"],
                            "message": {"role": "assistant", "content": said},
                            "done": True,
                            "done_reason": "stop",
                            "prompt_eval_count": 12,
                            "eval_count": 3,
                        },
                    )
                if body.get("stream"):
                    return self._stream(body)
                said = f"{fake.program}: {body['messages'][-1]['content']}"
                answer: dict[str, Any] = {
                    "object": "chat.completion",
                    "model": body["model"],
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": said}},
                    ],
                }
                if fake.usage is not None:
                    answer["usage"] = fake.usage
                self._send(200, answer)

            def _stream(self, body: dict[str, Any]) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for word in ("one ", "two"):
                    event = {"choices": [{"index": 0, "delta": {"content": word}}]}
                    data = f"data: {json.dumps(event)}\n\n".encode()
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                end = b"data: [DONE]\n\n"
                self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(end), end))

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def process_request(self, request, address):
                fake._open.append(request)
                super().process_request(request, address)

        self._server = Server(("127.0.0.1", self.port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.02,))
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        for connection in self._open:  # a program that ends closes these too
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
        self._thread.join()
