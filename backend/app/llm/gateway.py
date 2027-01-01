"""The one entry point callers use: generate or stream over a route.

For each route entry, in order: capability gate -> connection (credential
decrypted for this call only) -> provider call with bounded retries and
exponential backoff on transient errors -> usage record. Any normalized
failure moves to the next entry (a fallback, logged and counted). A stream
can only fall back before its first event; after that the error is final.
"""

import asyncio
import functools
import json
import logging
import random
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import request_id_var
from app.core.metrics import LLM_FALLBACKS
from app.llm import catalog, discovery, local_model, token_estimate, usage
from app.llm.accounts import (
    Actor,
    annotate_credential_error,
    connection_for,
    note_credential_outcome,
)
from app.llm.errors import LLMError, LLMTimeoutError, MalformedResponseError, NoRouteError
from app.llm.http import Connection
from app.llm.local_model import NodeModel
from app.llm.routing import Target, is_local_target
from app.llm.types import (
    THINKS_LONG,
    LLMRequest,
    LLMResponse,
    ModelInfo,
    StreamEvent,
    StreamEventType,
    ToolCall,
    Usage,
)

logger = logging.getLogger("lycosa.llm")

MAX_BACKOFF_SECONDS = 20.0
T = TypeVar("T")

# Provider JSON that does not have the documented shape surfaces in adapter
# code as one of these; it is a provider fault, normalized like any other.
_SHAPE_ERRORS = (KeyError, IndexError, TypeError, AttributeError, ValueError)

# seam for tests: retries must not actually wait there
sleep: Callable[[float], Awaitable[None]] = asyncio.sleep


@dataclass(frozen=True)
class Trying:
    """The request on its way, in plain values: a Stop rolls the database back, and
    what belongs to it can't be read any more."""

    provider: str
    account_id: uuid.UUID | None
    model: str
    index: int
    stream: bool
    started: float


@dataclass
class CallContext:
    actor: Actor
    purpose: str | None = None
    task_id: uuid.UUID | None = None
    workflow_run_id: uuid.UUID | None = None
    requires_privacy: bool = False
    request_id: str = field(default_factory=lambda: request_id_var.get() or uuid.uuid4().hex[:16])
    trying: Trying | None = None

    def tries(self, target: Target, index: int, started: float, *, stream: bool) -> None:
        self.trying = Trying(
            provider=target.account.provider,
            account_id=target.account.id,
            model=target.model,
            index=index,
            stream=stream,
            started=started,
        )


@dataclass
class GatewayResult:
    response: LLMResponse
    target: Target
    attempts: int
    fallback_index: int
    latency_ms: int
    estimated_cost: float | None
    cost_source: str | None
    skipped: list[dict[str, str]]


def backoff_delay(attempt: int, retry_after: float | None) -> float:
    base = 0.5 * (2**attempt)
    delay = base + random.uniform(0, base / 2)
    if retry_after is not None:
        delay = max(delay, retry_after)
    return min(delay, MAX_BACKOFF_SECONDS)


def _too_early(error: LLMError, retries_left: int) -> bool:
    """The provider asks for a longer wait than all retries left together, so
    they would only be refused, and count against its limit."""
    return (error.retry_after or 0.0) > retries_left * MAX_BACKOFF_SECONDS


async def _connect(db: AsyncSession, target: Target, private_only: bool) -> Connection:
    if isinstance(target.account, NodeModel):
        connection = local_model.connection(target.account, private_only=private_only)
    else:
        connection = await connection_for(db, target.account, private_only=private_only)
    # The answer can take minutes. An open transaction would keep one of the few
    # connections to the database for all that time, and with 15 answers on their
    # way nothing else in Lycosa got one (F-24).
    await db.commit()
    return connection


def known_model(target: Target) -> ModelInfo | None:
    """What is known about the target's model."""
    if isinstance(target.account, NodeModel):
        return target.account.model
    return discovery.cached_model(target.account.id, target.model)


def sees(target: Target) -> bool | None:
    """Whether the model takes pictures; None when nobody said it."""
    adapter = catalog.get(target.account.provider)
    return adapter.capabilities(known_model(target)).vision


async def _note(db: AsyncSession, target: Target, error: LLMError | None) -> None:
    """A computer's own model has no account, and so no credential to judge."""
    if isinstance(target.account, NodeModel):
        return
    if error is not None:
        annotate_credential_error(error, target.account)
    await note_credential_outcome(db, target.account.id, error)


class _Budget:
    """Wall-clock budget for one gateway call across every retry and route
    entry, so a long chain cannot outlive the caller's own timeout."""

    def __init__(self, seconds: float) -> None:
        self.ends_at = time.monotonic() + seconds

    def remaining(self) -> float:
        return self.ends_at - time.monotonic()

    def check(self) -> None:
        if self.remaining() <= 0:
            raise LLMTimeoutError("The LLM request ran out of its overall time budget")


def _limits(request: LLMRequest) -> tuple[float, float]:
    """The seconds for one try, and for all of them. A model that was told to
    think hard gets more: ended early and asked again, it would use up a plan
    and never answer. The second limit then also allows no second long try."""
    settings = get_settings()
    one = float(settings.llm_request_timeout_seconds)
    everything = float(settings.llm_total_timeout_seconds)
    if request.reasoning_effort in THINKS_LONG:
        one = max(one, float(settings.llm_thinking_timeout_seconds))
        everything = max(everything, one)
    return one, everything


async def with_retries(
    call: Callable[[], Awaitable[T]], *, deadline: float, budget: _Budget | None = None
) -> tuple[T, int]:
    """Run `call`, retrying only retryable errors. Returns (result, attempts)."""
    max_retries = get_settings().llm_max_retries
    attempt = 0
    while True:
        attempt += 1
        if budget is not None:
            budget.check()
        limit = deadline if budget is None else min(deadline, budget.remaining())
        try:
            async with asyncio.timeout(limit):
                return await call(), attempt
        except TimeoutError:
            error: LLMError = LLMTimeoutError()
        except LLMError as exc:
            error = exc
        except _SHAPE_ERRORS:
            error = MalformedResponseError()
        error.attempts = attempt  # type: ignore[attr-defined]
        if not error.retryable or attempt > max_retries:
            raise error
        if _too_early(error, max_retries - attempt + 1):
            raise error
        delay = backoff_delay(attempt - 1, error.retry_after)
        if budget is not None and delay >= budget.remaining():
            raise error  # waiting would exhaust the budget: give up on this entry
        await sleep(delay)


async def _guarded(events: AsyncIterator[StreamEvent]) -> AsyncIterator[StreamEvent]:
    try:
        async for event in events:
            yield event
    except _SHAPE_ERRORS:
        raise MalformedResponseError() from None


def _redact_text(text: str | None, secret: str | None) -> str | None:
    if text is None or not secret or len(secret) < 8:
        return text
    return text.replace(secret, "[REDACTED]")


def _redact(response: LLMResponse, secret: str | None) -> LLMResponse:
    """Providers occasionally echo input; a key must never flow back out."""
    if not secret or len(secret) < 8:
        return response
    calls = []
    for call in response.tool_calls:
        raw = json.dumps(call.arguments)
        if secret in raw:
            call = call.model_copy(
                update={"arguments": json.loads(raw.replace(secret, "[REDACTED]"))}
            )
        calls.append(call)
    return response.model_copy(
        update={
            "content": _redact_text(response.content, secret),
            "reasoning": _redact_text(response.reasoning, secret),
            "tool_calls": calls,
        }
    )


def _note_fallback(
    ctx: CallContext, target: Target, index: int, total: int, error: LLMError
) -> None:
    if index + 1 < total:
        LLM_FALLBACKS.labels(target.account.provider).inc()
        logger.warning(
            "llm fallback after %s",
            error.code,
            extra={
                "llm_request_id": ctx.request_id,
                "provider": target.account.provider,
                "account_id": str(target.account.id),
                "model": target.model,
                "error_code": error.code,
                "fallback_index": index,
            },
        )


async def _record(
    db: AsyncSession,
    ctx: CallContext,
    target: Target,
    *,
    status: str,
    error: LLMError | None,
    attempts: int,
    index: int,
    started: float,
    stream: bool,
    result_usage: Usage | None,
) -> tuple[float | None, str | None, int]:
    ctx.trying = None
    latency_ms = int((time.monotonic() - started) * 1000)
    cost, source = await usage.record(
        db,
        request_id=ctx.request_id,
        user_id=ctx.actor.user_id,
        api_key_id=ctx.actor.api_key_id,
        account_id=target.account.id,
        provider=target.account.provider,
        model=target.model,
        purpose=ctx.purpose,
        task_id=ctx.task_id,
        workflow_run_id=ctx.workflow_run_id,
        status=status,
        error_code=error.code if error else None,
        attempts=attempts,
        fallback_index=index,
        stream=stream,
        latency_ms=latency_ms,
        usage=result_usage,
    )
    return cost, source, latency_ms


async def record_stopped(db: AsyncSession, ctx: CallContext) -> None:
    """The request that a Stop ended. The provider may have worked on it, but it
    never said how many tokens that were, so they stay unknown (ADR-079)."""
    if (tried := ctx.trying) is None:
        return
    ctx.trying = None
    await usage.record(
        db,
        request_id=ctx.request_id,
        user_id=ctx.actor.user_id,
        api_key_id=ctx.actor.api_key_id,
        account_id=tried.account_id,
        provider=tried.provider,
        model=tried.model,
        purpose=ctx.purpose,
        task_id=ctx.task_id,
        workflow_run_id=ctx.workflow_run_id,
        status="stopped",
        error_code=None,
        attempts=1,
        fallback_index=tried.index,
        stream=tried.stream,
        latency_ms=int((time.monotonic() - tried.started) * 1000),
        usage=None,
    )


class _Heard:
    """What a streamed answer said, to estimate the counts its program left out."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.calls: list[ToolCall] = []

    def add(self, event: StreamEvent) -> None:
        if event.text:
            self.texts.append(event.text)
        if event.tool_call is not None:
            self.calls.append(event.tool_call)

    def usage(self, reported: Usage | None, request: LLMRequest) -> Usage:
        return token_estimate.fill(
            reported or Usage(),
            lambda: token_estimate.of_request(request),
            lambda: token_estimate.of_answer("".join(self.texts), calls=self.calls),
        )


async def generate(
    db: AsyncSession, ctx: CallContext, request: LLMRequest, targets: list[Target]
) -> GatewayResult:
    if not targets:
        raise NoRouteError()
    deadline, total = _limits(request)
    budget = _Budget(total)
    skipped: list[dict[str, str]] = []
    later: list[LLMError] = []  # the entries that could answer after a wait
    last_error: LLMError = NoRouteError()
    for index, target in enumerate(targets):
        if budget.remaining() <= 0:
            break  # out of time: the last error stands, remaining entries untried
        adapter = catalog.get(target.account.provider)
        call_request = request.model_copy(update={"model": target.model})
        started = time.monotonic()
        attempts = 0
        credential: str | None = None
        try:
            adapter.check_request(call_request, known_model(target))
            conn = await _connect(db, target, ctx.requires_privacy)
            conn = replace(conn, timeout=max(conn.timeout, deadline))
            credential = conn.credential
            ctx.tries(target, index, started, stream=False)
            if isinstance(target.account, NodeModel):
                call = functools.partial(
                    local_model.generate, adapter, conn, call_request, target.account
                )
                # its own, longer limit: the connection ends the call before this
                limit = conn.timeout + 10
                response, attempts = await with_retries(call, deadline=limit)
            else:
                response, attempts = await with_retries(
                    functools.partial(adapter.generate, conn, call_request),
                    deadline=deadline,
                    budget=budget,
                )
        except LLMError as exc:
            attempts = getattr(exc, "attempts", attempts)
            await _note(db, target, exc)
            await _record(
                db,
                ctx,
                target,
                status="failed",
                error=exc,
                attempts=attempts,
                index=index,
                started=started,
                stream=False,
                result_usage=None,
            )
            skipped.append(
                {
                    "provider": target.account.provider,
                    "account_id": str(target.account.id),
                    "error": exc.code,
                }
            )
            _note_fallback(ctx, target, index, len(targets), exc)
            if exc.wait_reason is not None:
                later.append(exc)
            last_error = exc
            continue
        response = _redact(response, credential)
        credential = None
        if is_local_target(target.account):
            response.usage = token_estimate.for_response(call_request, response)
        await _note(db, target, None)
        cost, source, latency_ms = await _record(
            db,
            ctx,
            target,
            status="succeeded",
            error=None,
            attempts=attempts,
            index=index,
            started=started,
            stream=False,
            result_usage=response.usage,
        )
        response.metadata.update(
            {"account_id": str(target.account.id), "request_id": ctx.request_id}
        )
        return GatewayResult(
            response=response,
            target=target,
            attempts=attempts,
            fallback_index=index,
            latency_ms=latency_ms,
            estimated_cost=cost,
            cost_source=source,
            skipped=skipped,
        )
    last_error.skipped = skipped  # type: ignore[attr-defined]
    last_error.later = later  # type: ignore[attr-defined]
    raise last_error


async def stream(
    db: AsyncSession, ctx: CallContext, request: LLMRequest, targets: list[Target]
) -> AsyncIterator[StreamEvent]:
    """Normalized stream with retry/fallback until the first event is out."""
    if not targets:
        raise NoRouteError()
    max_retries = get_settings().llm_max_retries
    deadline, _ = _limits(request)
    last_error: LLMError = NoRouteError()
    for index, target in enumerate(targets):
        adapter = catalog.get(target.account.provider)
        call_request = request.model_copy(update={"model": target.model})
        started = time.monotonic()
        attempts = 0
        try:
            adapter.check_request(call_request, known_model(target))
            conn = await _connect(db, target, ctx.requires_privacy)
            conn = replace(conn, timeout=max(conn.timeout, deadline))
        except LLMError as exc:
            await _note(db, target, exc)
            await _record(
                db,
                ctx,
                target,
                status="failed",
                error=exc,
                attempts=0,
                index=index,
                started=started,
                stream=True,
                result_usage=None,
            )
            _note_fallback(ctx, target, index, len(targets), exc)
            last_error = exc
            continue
        secret = conn.credential
        ctx.tries(target, index, started, stream=True)
        while True:
            attempts += 1
            emitted = False
            final_usage: Usage | None = None
            # a local program's counts are completed when its answer is
            heard = _Heard() if is_local_target(target.account) else None
            try:
                async for event in _guarded(adapter.stream(conn, call_request)):
                    if not emitted:
                        emitted = True
                        yield StreamEvent(
                            type=StreamEventType.START,
                            metadata={
                                "provider": target.account.provider,
                                "account_id": str(target.account.id),
                                "model": target.model,
                                "fallback_index": index,
                                "request_id": ctx.request_id,
                            },
                        )
                    if event.type == StreamEventType.USAGE:
                        final_usage = event.usage
                        if heard is not None:
                            continue
                    if heard is not None:
                        heard.add(event)
                        if event.type == StreamEventType.FINISH:
                            final_usage = heard.usage(final_usage, call_request)
                            yield StreamEvent(type=StreamEventType.USAGE, usage=final_usage)
                    if event.text:
                        event = event.model_copy(update={"text": _redact_text(event.text, secret)})
                    yield event
            except LLMError as exc:
                if (
                    not emitted
                    and exc.retryable
                    and attempts <= max_retries
                    and not _too_early(exc, max_retries - attempts + 1)
                ):
                    await sleep(backoff_delay(attempts - 1, exc.retry_after))
                    continue
                await _note(db, target, exc)
                await _record(
                    db,
                    ctx,
                    target,
                    status="failed",
                    error=exc,
                    attempts=attempts,
                    index=index,
                    started=started,
                    stream=True,
                    result_usage=final_usage,
                )
                if emitted:
                    raise  # output already reached the caller: no silent switch
                _note_fallback(ctx, target, index, len(targets), exc)
                last_error = exc
                break
            await _note(db, target, None)
            await _record(
                db,
                ctx,
                target,
                status="succeeded",
                error=None,
                attempts=attempts,
                index=index,
                started=started,
                stream=True,
                result_usage=final_usage,
            )
            return
    raise last_error
