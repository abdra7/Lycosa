"""The one way the controller calls a node's agent.

Every failure becomes a `NodeLinkError`: a stable code and a sentence a person
can act on. The request is sent again only when no connection was made, so an
agent never does the same work twice.

`check_node` tests the way back. A heartbeat only proves that the agent can
reach the controller; tasks need the other direction.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import re
import socket
import ssl
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.agenturl import InvalidAgentUrl, normalize_agent_url
from app.core.config import get_settings
from app.core.events import get_event_bus
from app.models.node import Node, NodeStatus
from app.services.audit import audit
from app.version import APP_VERSION

logger = logging.getLogger("lycosa.node_link")

AGENT_TOKEN_HEADER = "X-Agent-Token"
RETRY_DELAY_SECONDS = 0.3
CHECK_ANSWER_SECONDS = 10.0
CHECKS_AT_ONCE = 20

# a node is asked again this long after its last check
RECHECK_OK_SECONDS = 60
RECHECK_FAILED_SECONDS = 15
# older agents open their port just after they register
FIRST_CHECK_AFTER_SECONDS = 5
# an old result says nothing any more (the timer stopped, or a long sleep)
CHECK_VALID_SECONDS = 180

# the connection was never made: nothing can have started on the node
_NOT_CONNECTED = {"unknown_name", "refused", "no_answer", "no_route"}

_UNREACHABLE = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN}
_UNREACHABLE_WINDOWS = {1231, 1232, 10050, 10051, 10064, 10065}
_TIMEOUT_WINDOWS = {121, 10060}
_REFUSED_WINDOWS = {1225, 10061}


class NodeLinkError(Exception):
    """Why the controller got no usable answer from an agent. The text is safe
    to show: no token, no response body beyond the agent's own `detail`."""

    def __init__(self, code: str, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status  # the agent's HTTP status, when it answered


@dataclass(frozen=True)
class AgentTarget:
    name: str
    url: str
    token: str = field(repr=False)


def target_of(node: Node) -> AgentTarget:
    if not node.agent_url or not node.agent_token:
        raise NodeLinkError("no_agent", f"No agent is registered for {node.name}.")
    try:
        return AgentTarget(node.name, normalize_agent_url(node.agent_url), node.agent_token)
    except InvalidAgentUrl:
        raise NodeLinkError(
            "bad_address", f"{node.name} registered an address that isn't valid."
        ) from None


async def request(
    node: Node | AgentTarget,
    method: str,
    path: str,
    *,
    json: Any = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    answer_seconds: float = 30.0,
) -> httpx.Response:
    """One call to an agent; any answer except 401 is returned as it is.

    Connecting has its own short limit, so an agent behind a firewall fails in
    seconds while a slow model may still take minutes.
    """
    target = target_of(node) if isinstance(node, Node) else node
    connect = get_settings().node_connect_timeout_seconds
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(answer_seconds, connect=connect),
        # agents are on the local network, never behind the system proxy
        mounts={"http://": None, "https://": None},
    ) as client:
        for attempt in (1, 2):
            try:
                response = await client.request(
                    method,
                    f"{target.url}{path}",
                    json=json,
                    params=params,
                    headers={**(headers or {}), AGENT_TOKEN_HEADER: target.token},
                )
                break
            except httpx.HTTPError as exc:
                error = explain(exc, target, answer_seconds)
                if attempt == 2 or error.code not in _NOT_CONNECTED:
                    raise error from None
            await asyncio.sleep(RETRY_DELAY_SECONDS)
    if response.status_code == 401:
        raise NodeLinkError(
            "token_refused",
            f"The agent at {target.url} refused the controller's token. Another agent may be "
            f"using that address now; start the agent on {target.name} again.",
            status=401,
        )
    return response


async def call(node: Node | AgentTarget, method: str, path: str, **options: Any) -> Any:
    """`request`, then the JSON of a successful answer."""
    response = await request(node, method, path, **options)
    if not response.is_success:
        raise answered_with_error(node.name, response)
    try:
        return response.json()
    except ValueError:
        raise NodeLinkError(
            "agent_error", f"{node.name}'s agent sent an answer that can't be read."
        ) from None


def answered_with_error(name: str, response: httpx.Response) -> NodeLinkError:
    detail = None
    try:
        body = response.json()
        detail = body.get("detail") if isinstance(body, dict) else None
        if isinstance(detail, dict):  # a typed error from a newer agent
            detail = detail.get("message")
    except ValueError:
        pass
    if isinstance(detail, str) and detail:
        text = f"{name}'s agent: {detail[:500]}"
    else:
        text = f"{name}'s agent answered with an error ({response.status_code})."
    return NodeLinkError("agent_error", text, status=response.status_code)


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


def explain(exc: httpx.HTTPError, target: AgentTarget, answer_seconds: float) -> NodeLinkError:
    causes = list(_causes(exc))
    name, url = target.name, target.url
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if any(isinstance(c, socket.gaierror) for c in causes):
        return NodeLinkError(
            "unknown_name",
            f"The controller can't find {name} under the name '{parts.hostname}'. On {name}, "
            "start the agent with an address the controller can reach (--advertise-url).",
        )
    if any(isinstance(c, ssl.SSLError) for c in causes):
        return NodeLinkError(
            "tls", f"The secure connection to {name} at {url} failed: check its certificate."
        )
    if any(isinstance(c, ConnectionRefusedError) for c in causes) or _has(
        causes, {errno.ECONNREFUSED}, _REFUSED_WINDOWS
    ):
        return NodeLinkError(
            "refused",
            f"{name} refused the connection at {url}: no agent is listening there. "
            f"Check on {name} that lycosa-agent is running, and on which port.",
        )
    if _has(causes, _UNREACHABLE, _UNREACHABLE_WINDOWS):
        return NodeLinkError(
            "no_route",
            f"The controller has no network path to {name} at {url}. "
            "Check that both computers are on the same network.",
        )
    connecting = isinstance(exc, httpx.ConnectTimeout | httpx.ConnectError | httpx.PoolTimeout)
    if not connecting and isinstance(exc, httpx.TimeoutException):
        return NodeLinkError(
            "answer_timeout",
            f"{name}'s agent took the request but didn't finish within {answer_seconds:.0f} s.",
        )
    if connecting or _has(causes, {errno.ETIMEDOUT}, _TIMEOUT_WINDOWS):
        return NodeLinkError(
            "no_answer",
            f"{name} gave no answer at {url}. Its firewall may block TCP port {port}, or its "
            f"address changed. Allow the port on {name}, or start its agent again.",
        )
    return NodeLinkError(
        "dropped", f"{name}'s agent cut the connection at {url} before it answered."
    )


# --- the way back -----------------------------------------------------------------


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _checked_at(node: Node) -> datetime | None:
    raw = (node.reachability or {}).get("checked_at")
    try:
        return _utc(datetime.fromisoformat(raw)) if isinstance(raw, str) else None
    except ValueError:
        return None


def unreachable_reason(node: Node) -> str | None:
    """Why this node can't receive tasks, if a recent check failed."""
    result = node.reachability or {}
    checked = _checked_at(node)
    if result.get("ok") is not False or checked is None:
        return None
    if datetime.now(UTC) - checked > timedelta(seconds=CHECK_VALID_SECONDS):
        return None
    return str(result.get("message") or f"{node.name} can't be reached from the controller.")


def agent_version(node: Node) -> str | None:
    """The version its lycosa-agent said it has; None from one that says none."""
    version = ((node.hardware_profile or {}).get("extra") or {}).get("agent_version")
    return version[:20] if isinstance(version, str) and version else None


def _release(version: str) -> tuple[int, ...] | None:
    numbers = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    return tuple(map(int, numbers.groups())) if numbers else None


def agent_outdated(version: str | None) -> bool:
    """Whether that agent is older than this controller. Unknown isn't old."""
    theirs, ours = _release(version or ""), _release(APP_VERSION)
    return theirs is not None and ours is not None and theirs < ours


async def probe(target: AgentTarget) -> NodeLinkError | None:
    """Can the controller reach this agent, and does it take the token?"""
    try:
        response = await request(
            target, "GET", "/capabilities", answer_seconds=CHECK_ANSWER_SECONDS
        )
    except NodeLinkError as exc:
        return exc
    # an agent without this route still answered and could run tasks
    if response.is_success or response.status_code == 404:
        return None
    return answered_with_error(target.name, response)


async def record(db: AsyncSession, node: Node, problem: NodeLinkError | None) -> bool:
    """Store a result, unless the agent registered again meanwhile. Says
    whether the node changed between reachable and unreachable."""
    before = (node.reachability or {}).get("ok")
    result = {
        "ok": problem is None,
        "code": problem.code if problem else None,
        "message": str(problem) if problem else None,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    stored = await db.execute(
        update(Node)
        .where(Node.id == node.id, Node.agent_token == node.agent_token)
        .values(reachability=result)
        .execution_options(synchronize_session=False)
    )
    changed = stored.rowcount == 1 and before is not (problem is None)
    if changed and not (before is None and problem is None):
        await audit(
            db,
            action="node.reachable" if problem is None else "node.unreachable",
            resource_type="node",
            resource_id=str(node.id),
            detail={"code": result["code"]} if problem else None,
        )
    await db.commit()
    await db.refresh(node)
    if changed:
        get_event_bus().publish(
            "node.reachability", {"node_id": str(node.id), "name": node.name, **result}
        )
    return changed


async def check_node(db: AsyncSession, node: Node) -> NodeLinkError | None:
    try:
        problem = await probe(target_of(node))
    except NodeLinkError as exc:
        problem = exc
    await record(db, node, problem)
    return problem


def _due(node: Node, now: datetime) -> bool:
    checked = _checked_at(node)
    if checked is None:
        return True
    wait = {True: RECHECK_OK_SECONDS, False: RECHECK_FAILED_SECONDS}.get(
        (node.reachability or {}).get("ok"), FIRST_CHECK_AFTER_SECONDS
    )
    return now - checked >= timedelta(seconds=wait)


def not_checked_yet() -> dict[str, Any]:
    """The state of a node that just registered: unknown, not unreachable."""
    now = datetime.now(UTC).isoformat(timespec="seconds")
    return {"ok": None, "code": None, "message": None, "checked_at": now}


async def check_due_nodes(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Check the online nodes whose last result is old. Returns how many. The
    network calls hold no database connection."""
    async with sessions() as db:
        online = (
            (
                await db.execute(
                    select(Node).where(
                        Node.status == NodeStatus.ONLINE,
                        Node.agent_url.is_not(None),
                        Node.agent_token.is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        now = datetime.now(UTC)
        due = [node for node in online if _due(node, now)]
    if not due:
        return 0
    slots = asyncio.Semaphore(CHECKS_AT_ONCE)

    async def ask(node: Node) -> NodeLinkError | None:
        async with slots:
            try:
                return await probe(target_of(node))
            except NodeLinkError as exc:
                return exc

    results = await asyncio.gather(*(ask(node) for node in due))
    async with sessions() as db:
        for node, problem in zip(due, results, strict=True):
            current = await db.get(Node, node.id)
            if current is None or current.agent_token != node.agent_token:
                continue  # removed or registered again while it was checked
            if await record(db, current, problem) and problem is not None:
                logger.warning("node %s is online but unreachable: %s", node.name, problem)
    return len(due)
