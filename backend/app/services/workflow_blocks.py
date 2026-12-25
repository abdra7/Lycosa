"""What the blocks of a workflow do (ADR-062): If judges an answer, HTTP request
asks a web address, and a schedule knows when it is due. When they do it is
decided by the run (agent_workflow.py) and the triggers (api/v1/triggers.py)."""

import asyncio
import contextlib
import hashlib
import json
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx
from pydantic import TypeAdapter

from app.core.config import get_settings
from app.core.logging import provider_request_var
from app.llm.errors import LLMError
from app.llm.http import Connection, build_client
from app.llm.netpolicy import PUBLIC_ONLY, AddressPolicy, local_policy, parse_networks
from app.llm.vault import get_cipher
from app.models import WorkflowBlock
from app.schemas.blocks import (
    Block,
    BlockOut,
    BlockResult,
    HttpBlock,
    IfBlock,
    ScheduleBlock,
    WebhookBlock,
)
from app.services.knowledge.formats import html_to_text

HTTP_SECONDS = 60.0
MAX_REDIRECTS = 5
MAX_READ_BYTES = 1024 * 1024
MAX_OUTPUT_CHARS = 24_000
_BLOCK: TypeAdapter[Block] = TypeAdapter(Block)
_TEXT = re.compile(r"^(text/|application/([\w.+-]*\+)?(json|xml|javascript|x-www-form))", re.I)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


# --- what is saved ------------------------------------------------------------------


def parse(row: WorkflowBlock) -> Block:
    config = dict(row.config)
    config.pop("token", None)
    if "headers" in config:
        config["headers"] = [{"name": h["name"]} for h in config["headers"]]
    return _BLOCK.validate_python(config)


def _purpose(session_id: uuid.UUID) -> str:
    return f"lycosa:workflow-block:v1:{session_id}"


def _seal(session_id: uuid.UUID, value: str) -> str:
    return get_cipher().seal(value.encode(), _purpose(session_id))


def _unseal(session_id: uuid.UUID, sealed: str) -> str:
    return get_cipher().unseal(sealed, _purpose(session_id)).decode()


def headers_of(row: WorkflowBlock) -> dict[str, str]:
    try:
        return {h["name"]: _unseal(row.session_id, h["sealed"]) for h in row.config["headers"]}
    except ValueError:
        raise BlockFailed("The saved headers can't be read any more. Enter them again.") from None


def store(row: WorkflowBlock, block: Block) -> None:
    """Take over new settings. A header without a value keeps the saved one."""
    config = block.model_dump(mode="json")
    if isinstance(block, HttpBlock):
        saved = {h["name"].lower(): h["sealed"] for h in (row.config or {}).get("headers", [])}
        config["headers"] = []
        for header in block.headers:
            sealed = saved.get(header.name.lower())
            if header.value is not None:
                sealed = _seal(row.session_id, header.value)
            if sealed is None:
                raise ValueError(f"Enter the value of the header {header.name}.")
            config["headers"].append({"name": header.name, "sealed": sealed})
    elif isinstance(block, WebhookBlock):
        if not (row.config or {}).get("token"):
            new_address(row)
        config["token"] = row.config["token"]
    elif isinstance(block, ScheduleBlock) and config != row.config:
        row.next_run_at = next_time(block, datetime.now(UTC))
    row.config = config


def new_address(row: WorkflowBlock) -> None:
    token = secrets.token_urlsafe(32)
    row.hook_hash = hash_of(token)
    row.config = {**(row.config or {}), "token": _seal(row.session_id, token)}


def hash_of(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def out(row: WorkflowBlock) -> BlockOut:
    token = None
    if sealed := row.config.get("token"):
        with contextlib.suppress(ValueError):  # another key now: the user makes a new address
            token = _unseal(row.session_id, sealed)
    return BlockOut(
        type=row.type,
        config=parse(row).model_dump(mode="json"),
        result=BlockResult.model_validate(row.result) if row.result else None,
        next_run_at=row.next_run_at,
        token=token,
    )


def did(
    row: WorkflowBlock, status: str, output: str | None = None, error: str | None = None
) -> None:
    row.result = {
        "status": status,
        "at": datetime.now(UTC).isoformat(),
        "output": output,
        "error": error and error[:2000],
    }


class BlockFailed(Exception):
    """In words for the user. `after`: the other side asks to come again in so
    many seconds, or doesn't say when (0)."""

    def __init__(self, message: str, after: float | None = None) -> None:
        super().__init__(message)
        self.after = after


def shorten(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + " … (shortened)"


# --- If -----------------------------------------------------------------------------


def _value_at(text: str, path: str) -> str:
    """The value at `a.b.0` of a JSON answer, also inside a ``` block; "" when
    there is none."""
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    try:
        value: Any = json.loads(fenced[1] if fenced else text)
        for key in path.split("."):
            value = value[int(key)] if isinstance(value, list) else value[key]
    except (ValueError, KeyError, IndexError, TypeError):
        return ""
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _plain(text: str) -> str:
    """As a person compares: `Yes.` and `**yes**` are both "yes"."""
    return text.strip().strip("*_`\"'“”.!").strip().casefold()


def judge(block: IfBlock, text: str) -> bool:
    text = _value_at(text, block.field.strip()) if block.field.strip() else text
    if block.test in ("greater", "less"):
        found = _NUMBER.search(text)
        if found is None:
            return False
        number, limit = float(found[0].replace(",", "")), float(block.value)
        return number > limit if block.test == "greater" else number < limit
    if block.test in ("empty", "not_empty"):
        return (not text.strip()) == (block.test == "empty")
    if block.test in ("equals", "not_equals"):
        return (_plain(text) == _plain(block.value)) == (block.test == "equals")
    return (block.value.strip().casefold() in text.casefold()) == (block.test == "contains")


# --- HTTP request -------------------------------------------------------------------


def _fill(template: str, values: dict[str, str]) -> str:
    return re.sub(r"\{\{\s*(answer|input)\s*\}\}", lambda m: values[m[1]], template, flags=re.ASCII)


def _fill_json(value: Any, values: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _fill(value, values)
    if isinstance(value, list):
        return [_fill_json(v, values) for v in value]
    if isinstance(value, dict):
        return {k: _fill_json(v, values) for k, v in value.items()}
    return value


def _body(template: str, values: dict[str, str]) -> tuple[bytes, str]:
    """An answer goes into JSON as text, whatever quotes it has."""
    try:
        filled = json.dumps(_fill_json(json.loads(template), values), ensure_ascii=False)
        return filled.encode(), "application/json"
    except ValueError:
        return _fill(template, values).encode(), "text/plain; charset=utf-8"


def policy_for(admin: bool) -> AddressPolicy:
    """The networks an account of this user may reach (ADR-031): an
    administrator's calls may stay at home, another user's go out only."""
    settings = get_settings()
    networks = settings.llm_local_networks if admin else settings.llm_user_endpoint_networks
    return local_policy(parse_networks(networks))


async def call_http(
    block: HttpBlock, headers: dict[str, str], values: dict[str, str], policy: AddressPolicy
) -> str:
    """The text of the answer. Raises BlockFailed for anything but success."""
    url = _fill(block.url, {k: quote(v, safe="") for k, v in values.items()})
    content, kind = _body(block.body, values) if block.body.strip() else (b"", "")
    sent = {"user-agent": "Lycosa", "accept": "*/*"}
    if kind:
        sent["content-type"] = kind
    sent |= {name.lower(): value for name, value in headers.items()}
    server = urlsplit(url).hostname
    token = provider_request_var.set(True)  # addresses can hold keys: not into the log
    try:
        async with asyncio.timeout(HTTP_SECONDS):
            return await _ask(block.method, url, sent, content, policy)
    except TimeoutError:
        raise BlockFailed(f"{server} took longer than {HTTP_SECONDS:.0f} seconds.") from None
    except httpx.TimeoutException:
        raise BlockFailed(f"{server} did not answer.") from None
    except LLMError as exc:  # from the address guard
        if exc.code == "endpoint_not_allowed":
            raise BlockFailed(
                f"Lycosa may not call {server}: it is not a public address."
            ) from None
        raise BlockFailed(f"There is no server with the name {server}.") from None
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise BlockFailed(f"{server} can't be reached: {type(exc).__name__}.") from None
    finally:
        provider_request_var.reset(token)


async def _ask(
    method: str, url: str, headers: dict[str, str], content: bytes, policy: AddressPolicy
) -> str:
    for _ in range(MAX_REDIRECTS + 1):
        conn = Connection("http block", url, policy=policy, timeout=HTTP_SECONDS)
        async with (
            build_client(conn) as client,
            client.stream(method, url, headers=headers, content=content or None) as response,
        ):
            to = response.headers.get("location")
            if not response.is_redirect or not to:
                return await _read(response)
        new = urljoin(url, to)
        if urlsplit(new).scheme not in ("http", "https") or (
            urlsplit(url).scheme == "https" and urlsplit(new).scheme != "https"
        ):
            raise BlockFailed("The address moved to one that Lycosa doesn't follow.")
        if urlsplit(new)[:2] != urlsplit(url)[:2]:
            # The user named the first server only: keys are not for another one,
            # and it can't send Lycosa to a computer at home.
            headers = {"user-agent": "Lycosa", "accept": "*/*"}
            policy = PUBLIC_ONLY
        if response.status_code in (301, 302, 303) and method != "GET":
            method, content = "GET", b""
            headers = {k: v for k, v in headers.items() if k != "content-type"}
        url = new
    raise BlockFailed("The address moves on and on.")


async def _read(response: httpx.Response) -> str:
    data = b""
    async for chunk in response.aiter_bytes():
        data += chunk
        if len(data) >= MAX_READ_BYTES:
            break
    kind = response.headers.get("content-type", "")
    text = ""
    if not kind or _TEXT.match(kind):
        text = data[:MAX_READ_BYTES].decode(response.charset_encoding or "utf-8", "replace")
        if "html" in kind.lower():
            text = html_to_text(text)
    code = response.status_code
    if not response.is_success:
        wait = response.headers.get("retry-after", "")
        busy = code in (429, 503)
        said = f": {' '.join(text.split())[:300]}" if text.strip() else "."
        raise BlockFailed(
            f"The server answered with {code} {response.reason_phrase}".strip() + said,
            after=(float(wait) if wait.isdigit() else 0.0) if busy else None,
        )
    if data and not text:
        raise BlockFailed(f"The answer is not text ({kind.split(';')[0]}).")
    return shorten(text.strip().replace("\0", ""))


# --- Schedule -----------------------------------------------------------------------


def next_time(
    block: ScheduleBlock, after: datetime, last: datetime | None = None
) -> datetime | None:
    """When it is due after this moment, by the clock and the summer time of the
    computer the controller runs on. None while it is off. `last`: when it was due
    before, to keep the rhythm."""
    if not block.enabled:
        return None
    if block.every_minutes is not None:
        pause = timedelta(minutes=block.every_minutes)
        if last is not None:
            last = last if last.tzinfo else last.replace(tzinfo=UTC)  # SQLite
            if last + pause > after:
                return last + pause
        return after + pause
    assert block.at is not None
    hour, minute = map(int, block.at.split(":"))
    today = after.astimezone().date()
    for days in range(9):
        day = today + timedelta(days=days)
        moment = datetime(day.year, day.month, day.day, hour, minute).astimezone()
        if day.weekday() in block.days and moment > after:
            return moment.astimezone(UTC)
    return None
