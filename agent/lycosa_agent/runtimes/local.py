"""The programs that run models on this computer (Sprint 18, phase 3a).

Ollama is one of them, with no special place: every program Lycosa knows is
looked for on this computer's own addresses, and its owner can give any other
address that speaks the OpenAI API. A model is named by its program *and* its
name, since two programs can hold the same one.
"""

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from importlib import resources
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from lycosa_agent.netcheck import is_loopback
from lycosa_agent.runtimes.chat import RuntimeRequest, RuntimeResponse
from lycosa_agent.runtimes.identify import UNKNOWN, identify
from lycosa_agent.runtimes.ollama import OllamaAdapter
from lycosa_agent.runtimes.openai_compat import FORWARDERS, OpenAICompatibleAdapter, ServerError

logger = logging.getLogger("lycosa.agent.models")

OLLAMA_URL = "http://localhost:11434"
SEARCH_SECONDS = 60  # between two looks for programs started since
STRANGER_SECONDS = 600  # an address that answers, but not as a model program
LIST_SECONDS = 10
MAX_SERVERS = 15
# how a container names the computer it runs on
_THIS_COMPUTER = {"host.docker.internal", "host.containers.internal", "gateway.docker.internal"}


def known_servers() -> list[dict[str, str]]:
    """A copy of the controller's local entries (llm_providers.yml), which a
    test keeps equal: the agent is installed without the controller."""
    text = resources.files("lycosa_agent.runtimes").joinpath("servers.json").read_text("utf-8")
    return json.loads(text)


_NAMES = {s["id"]: s["name"].partition(" (")[0] for s in known_servers()}


def origin_of(url: str) -> str:
    """scheme://host:port, the same for each way to write this computer."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    host = "localhost" if is_loopback(host) else f"[{host}]" if ":" in host else host
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return f"{parts.scheme}://{host}:{port}"


class LocalServerSetting(BaseModel):
    """A model program its owner gave the address of, and its key if it has
    one. The key stays on this computer."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=500)
    key: str = Field(default="", max_length=1000, repr=False)

    @field_validator("key")
    @classmethod
    def _bare(cls, value: str) -> str:
        value = value.strip()
        if not value.isprintable() or not value.isascii():
            raise ValueError("the key of a model program holds characters a key can't have")
        return value

    @field_validator("url")
    @classmethod
    def _api_address(cls, value: str) -> str:
        """The address of the API, which ends with /v1 unless another path is
        given."""
        text = value.strip()
        if "://" not in text:
            text = f"http://{text}"
        try:
            parts = urlsplit(text)
            port = parts.port
        except ValueError:
            raise ValueError("the address of a model program isn't valid") from None
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("a model program's address looks like http://localhost:1234/v1")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError(
                "a model program's address holds only host, port and path; "
                "give its key after the address"
            )
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        path = re.sub(r"/(chat/completions|completions|models)$", "", parts.path.rstrip("/"))
        return f"{parts.scheme}://{host}{f':{port}' if port else ''}{path or '/v1'}"


def ollama_address(value: str | None) -> str:
    """Where Ollama is when no address is set: OLLAMA_HOST, read the way
    Ollama reads it (envconfig.ConnectableHost)."""
    text = (value or "").strip().strip("\"'")
    if not text:
        return OLLAMA_URL
    scheme, found, rest = text.partition("://")
    port = {"http": "80", "https": "443"}.get(scheme, "11434") if found else "11434"
    if not found:
        scheme, rest = "http", text
    place = rest.partition("/")[0]
    host = place
    bracketed = re.fullmatch(r"\[([^\]]*)\](?::(\d*))?", place)
    if bracketed:
        host, given = bracketed.group(1), bracketed.group(2)
    elif place.count(":") == 1:
        host, _, given = place.partition(":")
    else:
        given = None  # a bare IPv6 address, or no port at all
    if given and given.isdigit() and int(given) <= 65535:
        port = given
    if host in ("", "0.0.0.0"):
        host = "127.0.0.1"
    elif host == "::":
        host = "::1"
    return f"{scheme}://{f'[{host}]' if ':' in host else host}:{port}"


class LocalServer:
    """One model program, and what it said last."""

    def __init__(
        self,
        id: str,
        adapter: Any,
        *,
        kind: str,
        label: str,
        chosen: bool = False,
        fixed: bool = False,
        usable: bool = True,
    ) -> None:
        self.id = id
        self.adapter = adapter
        self.kind = kind
        self.label = label
        self.chosen = chosen  # its owner gave the address: shown even when closed
        self.fixed = fixed or chosen  # stays, whatever answers at its address
        self.usable = usable  # False: found, but its owner hasn't said yes
        self.state = "unknown"
        self.message: str | None = None
        self.models: list[str] = []
        self.said: dict[str, Any] = {}
        self._late = 0

    @property
    def seen(self) -> bool:
        """Whether it is, or was, on this computer. Ollama's address is always
        asked, also where there is no Ollama."""
        return self.chosen or bool(self.said) or self.state not in ("unknown", "not_answering")

    @property
    def answering(self) -> bool:
        return self.state in ("ready", "no_models")

    def remote(self, model: str) -> bool:
        return any(
            d.get("name") == model and d.get("remote") for d in self.said.get("details") or []
        )

    async def ask(self, seconds: float | None = None, *, full: bool = False) -> bool:
        """Ask it for its models; whether the answer differs from the last."""
        before = (self.state, self.models)
        if not self.usable:
            return False
        try:
            async with asyncio.timeout(seconds):
                names = None if full else await self.adapter.list_models()
                if full or names != self.models or not self.said:
                    describe = getattr(self.adapter, "describe", None)
                    self.said = await describe() if describe else {"models": names}
                    names = list(self.said["models"] or [])
            self.models = names or []
            self.state, self.message = ("ready", None) if names else self._empty()
            self._late = 0
        except TimeoutError:
            # a program at work can be slow to answer: believe it the second time
            self._late += 1
            if self._late > 1 or not self.answering:
                self._stopped()
        except ServerError as exc:
            self.state = {"runtime_not_answering": "not_answering"}.get(exc.code, exc.code)
            self.message = str(exc)
        except Exception:  # noqa: BLE001 - whatever a program answers, the agent goes on
            self._stopped()
        return before != (self.state, self.models)

    def _empty(self) -> tuple[str, str]:
        return "no_models", f"{self.label} is running, but has no models yet."

    def _stopped(self) -> None:
        self.state = "not_answering"
        where = f" at {self.adapter.url}" if getattr(self.adapter, "url", "") else ""
        self.message = (
            f"{self.label} isn't answering{where}. Start it on that computer, then try again."
        )

    def public(self) -> dict[str, Any]:
        """For the controller; never the key. While a program is stopped, its
        models stay in the list, marked by its state."""
        return {
            "version": None,
            "details": [],
            **self.said,
            "name": self.id,
            "models": self.models,
            "kind": self.kind,
            "label": self.label,
            "state": self.state,
            "message": self.message,
        }


Finder = Callable[[str], Awaitable[tuple[str, bool] | None]]


class LocalModels:
    """Every model program of this computer, behind the contract of one."""

    name = "local"

    def __init__(self, servers: list[LocalServer], *, search: list[str] | None = None) -> None:
        self.servers = servers
        self._places = search or []  # addresses where a known program may start
        self._strangers: dict[str, float] = {}
        self._searched: float | None = None
        self._lock = asyncio.Lock()

    @classmethod
    def of(cls, adapter: Any) -> "LocalModels":
        if isinstance(adapter, cls):
            return adapter
        kind = getattr(adapter, "name", "ollama")
        return cls([LocalServer(kind, adapter, kind=kind, label=_label(kind), fixed=True)])

    # --- finding them -------------------------------------------------------

    async def refresh(self, *, search: bool = True) -> None:
        """Everything about every program, as it is now."""
        if search:
            self._strangers.clear()
            await self.look()
        await asyncio.gather(*(s.ask(full=True) for s in self.servers))

    async def check(self, seconds: float = 2) -> bool:
        """A short look at each program, and now and then for new ones;
        whether anything changed since the last."""
        changed = await asyncio.gather(*(self._check(s, seconds) for s in self.servers))
        due = self._searched is None or time.monotonic() - self._searched >= SEARCH_SECONDS
        return (await self.look() if due else False) or any(changed)

    async def _check(self, server: LocalServer, seconds: float) -> bool:
        was_down = server.state == "not_answering"
        changed = await server.ask(seconds)
        if was_down and server.answering and not server.fixed:
            # another program may have taken the same address since
            again = await self._who(origin_of(server.adapter.url))
            if again is None or again[0] != server.kind:
                self.servers.remove(server)
                await server.adapter.aclose()
                self._searched = None
                return True
        return changed

    async def look(self) -> bool:
        """Look for known programs on this computer's own addresses."""
        async with self._lock:
            self._searched = time.monotonic()
            # what may not be used isn't asked in between: look at it again now
            waiting = {s.id: s for s in self.servers if not s.usable}
            self.servers = [s for s in self.servers if s.usable]
            taken = {origin_of(s.adapter.url) for s in self.servers if hasattr(s.adapter, "url")}
            now = time.monotonic()
            places = [
                p
                for p in self._places
                if origin_of(p) not in taken
                and now - self._strangers.get(p, -STRANGER_SECONDS) >= STRANGER_SECONDS
            ]
            found = await asyncio.gather(*(self._who(p) for p in places))
            new = []
            for place, who in zip(places, found, strict=True):
                if who is not None and len(self.servers) + len(new) < MAX_SERVERS:
                    new.append(self._found(place, *who))
            await asyncio.gather(*(s.ask(full=True) for s in new))
            self.servers += new
        for server in waiting.values():
            await server.adapter.aclose()
        started = [s for s in new if s.id not in waiting]
        for server in started:
            logger.info("found %s at %s", server.label, server.adapter.url)
            if server.message:
                logger.info("%s", server.message)
        return bool(started) or bool(waiting.keys() - {s.id for s in new})

    async def _who(self, origin: str) -> tuple[str, bool] | None:
        try:
            who = await identify(origin)
        except httpx.HTTPError:
            self._strangers.pop(origin, None)  # nothing there: look again soon
            return None
        except Exception:  # noqa: BLE001 - any program may answer there
            who = None
        if who is None:
            self._strangers[origin] = time.monotonic()
        return who

    def _found(self, origin: str, kind: str, locked: bool) -> LocalServer:
        port = urlsplit(origin).port
        home = next((s["url"] for s in known_servers() if s["id"] == kind), "")
        id = kind if home and origin_of(home) == origin_of(origin) else f"{kind}-{port}"
        label = _label(kind) if kind != UNKNOWN else f"A program at {origin}"
        adapter: Any = (
            OllamaAdapter(origin)
            if kind == "ollama"
            else OpenAICompatibleAdapter(f"{origin}/v1", kind=kind, label=label)
        )
        usable = kind not in FORWARDERS and kind != UNKNOWN
        server = LocalServer(id, adapter, kind=kind, label=label, chosen=False, usable=usable)
        if not usable:
            why = (
                "can send your prompts to other companies, and may cost money"
                if kind in FORWARDERS
                else "speaks the OpenAI API, but doesn't say what it is"
            )
            server.state = "not_allowed"
            server.message = (
                f"{label} {why}, so Lycosa doesn't use it by itself. To allow it, run on that "
                f"computer: lycosa-agent run --local-server {origin}/v1"
                + (" YOUR-KEY" if locked else "")
            )
        return server

    # --- what they have -----------------------------------------------------

    def runtimes(self) -> list[dict[str, Any]]:
        """The programs worth showing: all but one never seen here."""
        return [s.public() for s in self.servers if s.seen or s.answering]

    def health(self) -> dict[str, bool]:
        """Per program. One that was never seen here isn't reported, or a
        computer without Ollama would look broken."""
        known = {s.id: s.answering for s in self.servers if s.seen and s.usable}
        if any(known.values()):
            return known
        return known or {s.id: False for s in self.servers[:1]}

    def problem(self) -> ServerError:
        """Why nothing answers here."""
        first = next((s for s in self.servers if s.message), None)
        if first is None or first.message is None:
            return ServerError("runtime_not_answering", "No model program runs on this computer.")
        code = "runtime_not_answering" if first.state == "not_answering" else first.state
        return ServerError(code, first.message)

    async def list_models(self) -> list[str]:
        await asyncio.gather(*(s.ask(LIST_SECONDS) for s in self.servers))
        if not any(s.answering for s in self.servers):
            raise self.problem()
        return list(dict.fromkeys(m for s in self.servers if s.answering for m in s.models))

    # --- using them ---------------------------------------------------------

    async def server_for(self, model: str, runtime: str | None = None) -> LocalServer:
        """The program to run `model`. A controller that names no program knows
        only Ollama's models, so Ollama goes first."""
        if runtime is None and len(self.servers) == 1:
            return self.servers[0]
        for attempt in range(2):
            if runtime is not None:
                server = next((s for s in self.servers if s.id == runtime), None)
                if server is not None and server.usable:
                    return server
            else:
                holding = [
                    s
                    for s in self.servers
                    if s.usable
                    and model in s.models
                    # an older controller doesn't know that a prompt would leave
                    # this computer
                    and (s.kind == "ollama" or not s.remote(model))
                ]
                holding.sort(key=lambda s: (s.kind != "ollama", not s.answering))
                if holding:
                    return holding[0]
            if attempt == 0:
                await self.refresh()  # started, or installed, since the last look
        if runtime is not None:
            if server is not None and server.message:
                raise ServerError("not_allowed", server.message)
            raise ServerError("unknown_runtime", f"No model program named {runtime} runs here now.")
        if not self.servers[0].answering and any(s.answering for s in self.servers):
            raise ServerError("unknown_model", f"No program on this computer has {model} now.")
        return self.servers[0]

    async def complete(
        self, request: RuntimeRequest, credential: str | None = None
    ) -> RuntimeResponse:
        server = await self.server_for(request.model)
        return await server.adapter.complete(request)

    async def pull_model(self, model: str) -> None:
        ollama = next((s for s in self.servers if s.kind == "ollama"), self.servers[0])
        await ollama.adapter.pull_model(model)

    async def aclose(self) -> None:
        for server in self.servers:
            close = getattr(server.adapter, "aclose", None)
            if close is not None:
                await close()


def _label(kind: str) -> str:
    return _NAMES.get(kind, kind.capitalize())


def _chosen(setting: LocalServerSetting) -> LocalServer:
    """A program at an address its owner gave. It is named by that address, so
    a saved choice of its model survives a restart while it is closed."""
    parts = urlsplit(setting.url)
    host = parts.hostname or ""
    here = is_loopback(host) or host in _THIS_COMPUTER
    port = parts.port or (443 if parts.scheme == "https" else 80)
    id = re.sub(r"[^a-z0-9.]+", "-", f"custom-{'localhost' if here else host}-{port}".lower())[:50]
    label = f"The program at {parts.netloc}"
    adapter = OpenAICompatibleAdapter(setting.url, label=label, key=setting.key, remote=not here)
    return _ChosenServer(id, adapter, kind=UNKNOWN, label=label, chosen=True)


class _ChosenServer(LocalServer):
    """Finds out what it is once it answers, for its name and its details."""

    async def ask(self, seconds: float | None = None, *, full: bool = False) -> bool:
        adapter: OpenAICompatibleAdapter = self.adapter
        if self.kind == UNKNOWN and not self.said:
            try:
                async with asyncio.timeout(seconds):
                    path = urlsplit(adapter.url).path
                    who = await identify(adapter.origin, key=adapter.key, path=path)
            except Exception:  # noqa: BLE001 - asking for its models tells why
                who = None
            if who is not None and who[0] != UNKNOWN:
                self.kind = who[0]
                self.label = adapter.label = f"{_label(who[0])} ({urlsplit(adapter.url).netloc})"
                adapter.remote = adapter.remote or who[0] in FORWARDERS
                # Ollama's OpenAI address stays with the OpenAI adapter
                adapter.kind = who[0]
        return await super().ask(seconds, full=full)


def build(
    ollama_url: str, chosen: list[LocalServerSetting] | None = None, *, search: bool = True
) -> LocalModels:
    """The programs in the settings, and where to look for others."""
    ollama = LocalServer(
        "ollama", OllamaAdapter(ollama_url), kind="ollama", label="Ollama", fixed=True
    )
    servers = [ollama]
    for setting in chosen or []:
        server = _chosen(setting)
        if all(s.id != server.id for s in servers):
            servers.append(server)
    places = list(dict.fromkeys(origin_of(s["url"]) for s in known_servers())) if search else []
    return LocalModels(servers, search=places)


# --- for the owner of this computer ---------------------------------------------

# a model file does nothing by itself: which program serves it, and how
# (each program's own documentation, 2026-12-24)
_SERVE_A_FILE = {
    "llama-server": ("llama.cpp", 'llama-server -m "model.gguf"'),
    "ollama": (
        "Ollama",
        "put the line  FROM ./model.gguf  in a file named Modelfile, then: ollama create my-model",
    ),
    "lms": ("LM Studio", 'lms import "model.gguf", then: lms server start'),
}


def _described(server: LocalServer, name: str) -> str:
    info = next((d for d in server.said.get("details") or [] if d.get("name") == name), {})
    size = info.get("size_bytes")
    said = info.get("capabilities")
    words = {"completion": "chat", "thinking": "reasoning"}
    facts = [None if not size else f"{size / 1e9:.1f} GB" if size >= 5e7 else "under 0.1 GB"]
    facts += [words.get(c, c) for c in said] if said else ["abilities unknown"]
    facts.append("can leave this computer" if info.get("remote") else None)
    return f"  {name}  ({', '.join(f for f in facts if f)})"


def report(models: LocalModels, which: Callable[[str], str | None]) -> tuple[str, bool]:
    """What `lycosa-agent models` prints, and whether a model can be used."""
    lines: list[str] = []
    for server in models.servers:
        if not (server.seen or server.answering):
            continue
        version = server.said.get("version")
        lines.append(f"{server.label}{f' {version}' if version else ''}  [{server.id}]")
        lines += [f"  {server.message}"] if server.message else []
        lines += [_described(server, name) for name in server.models]
        lines.append("")
    ready = any(s.state == "ready" for s in models.servers)
    if ready:
        return "\n".join(lines).rstrip(), True
    there = [program for program in _SERVE_A_FILE if which(program)]
    if not lines:
        lines = ["No program that runs models answers on this computer.", ""]
        if there:
            names = " or ".join(_SERVE_A_FILE[p][0] for p in there)
            lines += [f"{names} is installed. Start it, then try again.", ""]
        else:
            lines += ["Install one, for example Ollama, LM Studio or llama.cpp.", ""]
    lines.append("If you have a model as a file (.gguf), a program must run it:")
    for program in there or _SERVE_A_FILE:
        name, how = _SERVE_A_FILE[program]
        lines.append(f"  {name}: {how}")
    return "\n".join(lines), False
