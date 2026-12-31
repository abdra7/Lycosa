"""Why this computer can't work with the controller, in one sentence.

Every failure becomes a `Problem`: a stable code, what happened, what to do
next, whether trying again can help, and the exit code of `lycosa-agent`. The
text never holds a key or a password.
"""

from __future__ import annotations

import errno
import ipaddress
import re
import socket
import ssl
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

# code -> (exit code of the agent, can trying again help?)
CODES: dict[str, tuple[int, bool]] = {
    "bad_address": (10, False),
    "unknown_name": (11, True),
    "refused": (12, True),
    "no_answer": (13, True),
    "no_route": (14, True),
    "tls": (15, False),
    "not_lycosa": (16, False),
    "proxy": (17, True),
    "dropped": (18, True),
    "bad_key": (20, False),
    "damaged_key": (21, False),
    "wrong_key_type": (22, False),
    "missing_key": (23, False),
    "controller_error": (30, True),
    "rejected": (31, False),
    "removed": (40, False),
    "port_taken": (50, False),
    "bad_settings": (51, False),
}

KEY_SHAPE = re.compile(r"lyc_[0-9a-f]{8}_[A-Za-z0-9_-]{43}")
KEY_LENGTH = 56

# commands the controller approves live 5 minutes, checked on this clock
CLOCK_WARNING_SECONDS = 60

ADD_NODE = "Nodes > Add node in the Lycosa app"

_UNREACHABLE = {
    errno.ENETUNREACH,
    errno.EHOSTUNREACH,
    errno.ENETDOWN,
    getattr(errno, "EHOSTDOWN", errno.EHOSTUNREACH),
}
_UNREACHABLE_WINDOWS = {1231, 1232, 10050, 10051, 10064, 10065}
_TIMEOUT_WINDOWS = {121, 10060}
_REFUSED_WINDOWS = {1225, 10061}


class Problem(Exception):
    """One cause, one next step."""

    def __init__(self, code: str, message: str, next_step: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
        self.exit_code, self.retry = CODES[code]

    def text(self) -> str:
        return f"[{self.code}] {self.message}\nNext step: {self.next_step}"


# --- what the user typed ----------------------------------------------------------


def check_key(key: str) -> str:
    """The key, or why it can't be one. Checked before anything is sent."""
    key = key.strip()
    if not key:
        raise Problem(
            "missing_key",
            "No node key was given.",
            f"Create one with {ADD_NODE}, then run: "
            "lycosa-agent run --controller-url <address> --api-key <key>",
        )
    if KEY_SHAPE.fullmatch(key):
        return key
    copy_again = (
        f"Copy the key again from {ADD_NODE}, as one line. "
        "Chat apps can remove the _ characters, so send it as a file or type it."
    )
    if len(key) < KEY_LENGTH:
        raise Problem(
            "damaged_key",
            f"This key is incomplete: it has {len(key)} characters, "
            f"and a complete key has {KEY_LENGTH}.",
            copy_again,
        )
    raise Problem(
        "damaged_key",
        f"This key is damaged: it has {len(key)} characters. A key has {KEY_LENGTH}, "
        "and looks like lyc_, 8 characters, _, and 43 characters.",
        copy_again,
    )


def parse_controller_url(value: str) -> str:
    """The controller's address, with http:// added when it was left out."""
    text = value.strip()
    if text and "://" not in text:
        text = f"http://{text}"
    example = f"Use the address shown under {ADD_NODE}, for example http://192.168.1.10:8000"
    try:
        parts = urlsplit(text)
        port_ok = parts.port is None or parts.port > 0
        host = parts.hostname or ""
    except ValueError:
        port_ok, host, parts = False, "", None
    if parts is None or not port_ok or not host or parts.scheme not in ("http", "https"):
        shown = "" if "@" in value else f" ({value.strip()[:100]!r})"
        raise Problem("bad_address", f"The controller's address isn't valid{shown}.", example)
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise Problem(
            "bad_address",
            "The controller's address must hold only a host and a port.",
            example,
        )
    if host in ("0.0.0.0", "::"):
        raise Problem(
            "bad_address",
            f"{host} means 'every network card' and isn't an address to connect to.",
            example,
        )
    return text.rstrip("/")


def is_loopback(host: str) -> bool:
    host = host.strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# --- proxies ----------------------------------------------------------------------


def _proxy_url(url: str) -> str | None:
    """The proxy that this computer uses for `url`, with its credentials."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    names = (host, f"[{host}]") if ":" in host else (host,)  # NO_PROXY may have either
    if is_loopback(host) or any(urllib.request.proxy_bypass(name) for name in names):
        return None
    proxies = urllib.request.getproxies()
    proxy = proxies.get(parts.scheme) or proxies.get("all")
    if not proxy:
        return None
    return proxy if "://" in proxy else f"http://{proxy}"


def http_options(url: str) -> dict[str, Any]:
    """The network settings of an httpx client that talks only to `url`.

    httpx doesn't look for a proxy itself: it reads the proxy of Windows and
    macOS, but not the exceptions set next to it, would send this computer's own
    addresses there, and gives up on a NO_PROXY with `[::1]` for every address.
    SSL_CERT_FILE counts as before.
    """
    proxy = _proxy_url(url)
    try:
        return {
            "proxy": httpx.Proxy(proxy) if proxy else None,
            "trust_env": False,
            "verify": httpx.create_ssl_context(),
        }
    except (httpx.InvalidURL, ValueError):  # the text would hold the proxy's password
        raise Problem(
            "proxy",
            "The address of this computer's proxy isn't valid.",
            "Check this computer's proxy settings, or HTTP_PROXY and HTTPS_PROXY.",
        ) from None


def fresh_connections() -> httpx.Limits:
    """httpx limits that open a connection for every request.

    A server closes a connection it hasn't used for some seconds (uvicorn: 5,
    the same as httpx keeps it), and a request sent at that moment is lost
    without an answer. The agent's requests are seconds apart, so keeping
    connections gains nothing.
    """
    return httpx.Limits(max_connections=100, max_keepalive_connections=0)


def proxy_for(url: str) -> str | None:
    """`host:port` of the proxy used for `url`, without its credentials."""
    proxy = _proxy_url(url)
    if not proxy:
        return None
    try:
        parts = urlsplit(proxy)
        return f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname
    except ValueError:
        return "an address that isn't valid"


# --- what went wrong --------------------------------------------------------------


def _causes(exc: BaseException) -> Iterator[BaseException]:
    stack: list[BaseException] = [exc]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        if isinstance(current, BaseExceptionGroup):
            stack.extend(current.exceptions)
        following = current.__cause__ or current.__context__
        if following is not None:
            stack.append(following)


def _has(causes: list[BaseException], codes: set[int], windows: set[int]) -> bool:
    return any(
        isinstance(c, OSError) and (c.errno in codes or getattr(c, "winerror", None) in windows)
        for c in causes
    )


def explain(exc: Exception, url: str, *, registered: bool = False) -> Problem:
    """Turn an httpx failure (or an answer that isn't the API's) into a Problem.

    `registered` marks a heartbeat, where 404 and 409 mean the computer was
    removed from Lycosa.
    """
    if isinstance(exc, Problem):
        return exc
    problem = (
        _explain_status(exc.response, url, registered)
        if isinstance(exc, httpx.HTTPStatusError)
        else _explain_transport(exc, url)
    )
    proxy = proxy_for(url)
    if proxy and problem.code not in ("bad_key", "wrong_key_type", "removed", "rejected"):
        problem.next_step += (
            f" This computer also sends its web traffic through a proxy ({proxy}), "
            "which may be the cause: add the controller's address to the proxy's exceptions."
        )
    return problem


def _explain_transport(exc: Exception, url: str) -> Problem:
    causes = list(_causes(exc))
    parts = urlsplit(url)
    host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)
    compare = f"compare the address with the one shown under {ADD_NODE}"
    if is_loopback(host):
        compare = (
            f"note that {host} always means this computer itself. If Lycosa runs on another "
            f"computer, use the address shown there under {ADD_NODE}"
        )

    if isinstance(exc, httpx.InvalidURL | httpx.UnsupportedProtocol):
        return Problem(
            "bad_address",
            "The controller's address isn't valid.",
            f"Use the address shown under {ADD_NODE}.",
        )
    if isinstance(exc, httpx.ProxyError):
        return Problem(
            "proxy",
            f"The proxy refused to connect to {url}.",
            "Check this computer's proxy settings.",
        )
    if any(isinstance(c, socket.gaierror) for c in causes):
        return Problem(
            "unknown_name",
            f"No computer named '{host}' was found.",
            f"Check the spelling, or use the controller's IP address, as shown under {ADD_NODE}.",
        )
    tls = next((c for c in causes if isinstance(c, ssl.SSLError)), None)
    if tls is not None:
        return _explain_tls(tls, url, host)
    if any(isinstance(c, ConnectionRefusedError) for c in causes) or _has(
        causes, {errno.ECONNREFUSED}, _REFUSED_WINDOWS
    ):
        return Problem(
            "refused",
            f"{url} refused the connection: nothing is listening there.",
            "On the controller, check that Lycosa is running and that Network is on, "
            f"then {compare}.",
        )
    if _has(causes, _UNREACHABLE, _UNREACHABLE_WINDOWS):
        return Problem(
            "no_route",
            f"This computer has no network path to {host}.",
            f"Check that it is connected to the same network as the controller, then {compare}.",
        )
    if isinstance(exc, httpx.ReadTimeout | httpx.WriteTimeout):
        return Problem(
            "no_answer",
            f"{url} accepted the connection but didn't answer in time.",
            "Check on the controller that Lycosa has finished starting.",
        )
    if isinstance(exc, httpx.TimeoutException) or _has(causes, {errno.ETIMEDOUT}, _TIMEOUT_WINDOWS):
        return Problem(
            "no_answer",
            f"{url} gave no answer.",
            "Check that both computers are on the same network, that Lycosa is running there "
            f"with Network on, and that its firewall allows TCP port {port}. Routers can give a "
            f"computer a new address, so {compare}.",
        )
    if isinstance(exc, ValueError):  # an answer that isn't JSON
        return _not_lycosa(url)
    return Problem(
        "dropped",
        f"{url} cut the connection before it answered.",
        f"Check on the controller that Lycosa is running, then {compare}.",
    )


def _explain_tls(tls: ssl.SSLError, url: str, host: str) -> Problem:
    if isinstance(tls, ssl.SSLCertVerificationError):
        return Problem(
            "tls",
            f"This computer doesn't trust the certificate of {host}: "
            f"{tls.verify_message or 'verification failed'}.",
            "Install the certificate's authority on this computer, or set SSL_CERT_FILE to its "
            "file. Check too that this computer's date is right.",
        )
    return Problem(
        "tls",
        f"{url} doesn't answer with an encrypted (https) connection.",
        "If the controller has no certificate, use http:// instead of https://.",
    )


def _not_lycosa(url: str, detail: str = "") -> Problem:
    return Problem(
        "not_lycosa",
        f"Something answers at {url}, but it isn't a Lycosa controller{detail}.",
        f"Use the address and port shown under {ADD_NODE}.",
    )


def api_error(response: httpx.Response) -> str | None:
    """The message of a Lycosa API error, or None when another program answered."""
    try:
        error = response.json()["error"]
        return str(error["message"]) if "code" in error else None
    except (ValueError, KeyError, TypeError):
        return None


def _explain_status(response: httpx.Response, url: str, registered: bool) -> Problem:
    status, message = response.status_code, api_error(response)
    if status == 407:
        return Problem(
            "proxy", "The proxy asks for a sign-in.", "Check this computer's proxy settings."
        )
    if status >= 500:
        return Problem(
            "controller_error",
            f"The controller answered with an error ({status}).",
            "It may still be starting. If this goes on, look at the logs on the controller.",
        )
    if status == 429:
        return Problem(
            "controller_error",
            "The controller is limiting requests from this computer.",
            "Wait a minute; the agent tries again by itself.",
        )
    if message is None:
        target = response.headers.get("location", "")
        moved = f" (it points to {target[:100]})" if response.is_redirect and target else ""
        return _not_lycosa(url, moved)
    if status == 401:
        return Problem(
            "bad_key",
            "This computer's key was revoked."
            if registered
            else "The controller doesn't know this key: it is wrong, or it was revoked.",
            f"Create a new key with {ADD_NODE}, then run the agent with it.",
        )
    if status == 403:
        return wrong_key_type()
    if registered and status in (404, 409):
        return Problem(
            "removed",
            "This computer was removed from Lycosa.",
            "Run the agent again to add it back.",
        )
    if status == 422:
        return Problem(
            "rejected",
            "The controller didn't accept this computer's details.",
            "The agent and the controller may be different versions: update both.",
        )
    return _not_lycosa(url)


def wrong_key_type() -> Problem:
    return Problem(
        "wrong_key_type",
        "This key is for people or programs, not for a computer.",
        f"Create a node key with {ADD_NODE}.",
    )


# --- who answers ------------------------------------------------------------------


@dataclass(frozen=True)
class ControllerInfo:
    version: str | None
    clock_ahead: float | None  # seconds this computer's clock is ahead


def read_identity(response: httpx.Response, url: str) -> str | None:
    """The controller's version from `/healthz`, or a Problem."""
    data: Any = response.json() if response.is_success else None
    if isinstance(data, dict) and data.get("status") == "ok":
        if isinstance(data.get("version"), str):
            return data["version"][:50]
        raise Problem(
            "not_lycosa",
            f"{url} is another computer's Lycosa agent, not the controller.",
            f"Use the address and port shown under {ADD_NODE}.",
        )
    response.raise_for_status()
    raise _not_lycosa(url)


def clock_ahead(date_header: str | None, sent: datetime, received: datetime) -> float | None:
    """How far this clock is ahead of the server's (negative: behind)."""
    if not date_header:
        return None
    try:
        theirs = parsedate_to_datetime(date_header)
    except (TypeError, ValueError):
        return None
    if theirs.tzinfo is None:
        theirs = theirs.replace(tzinfo=UTC)
    return (sent + (received - sent) / 2 - theirs).total_seconds()


def clock_warning(ahead: float | None) -> str | None:
    if ahead is None or abs(ahead) < CLOCK_WARNING_SECONDS:
        return None
    seconds = round(abs(ahead))
    minutes, rest = divmod(seconds, 60)
    amount = f"{minutes} min {rest} s" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"
    return (
        f"This computer's clock is {amount} {'ahead of' if ahead > 0 else 'behind'} the "
        "controller's. Approvals for agent actions can expire too early or be refused. "
        "Turn on automatic time on both computers."
    )


# --- this computer's own address --------------------------------------------------


def _route_ip(host: str, port: int) -> str | None:
    """The IPv4 address this computer uses to reach `host`; nothing is sent."""
    try:
        found = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(found[0][4])
            ip = s.getsockname()[0]
    except (OSError, IndexError, UnicodeError):
        return None
    return None if ip == "0.0.0.0" else ip


def own_ip(controller_url: str) -> str:
    """The address the controller can use to reach this computer.

    It is the one that routes to the controller, which matters with a VPN or
    several network cards. A controller on this same computer may run in a
    container, where 127.0.0.1 is the container: then the network address is
    the one that works, if there is one.
    """
    parts = urlsplit(controller_url)
    toward = _route_ip(parts.hostname or "", parts.port or 80)
    if toward and not is_loopback(toward):
        return toward
    return _route_ip("10.255.255.255", 1) or toward or "127.0.0.1"


def advertised_url_problem(value: str) -> str | None:
    """Why the controller would refuse this advertised address."""
    try:
        parts = urlsplit(value.strip())
        _ = parts.port
    except ValueError:
        return "its host or port isn't valid"
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "it must start with http:// and hold a host"
    if parts.username is not None or parts.password is not None:
        return "it must not hold a name or password"
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return "it must hold only a host and a port"
    if parts.hostname in ("0.0.0.0", "::"):
        return f"{parts.hostname} isn't an address others can use"
    return None
