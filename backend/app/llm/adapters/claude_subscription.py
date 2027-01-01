"""Claude subscription (ADR-032): the call runs on a Lycosa node, in the node
owner's own signed-in Claude Code, through the agent's /claude endpoints.

Lycosa never performs Claude.ai sign-in and never holds a Claude credential:
the connection's credential is the node's agent token, and the agent runs
the unmodified Claude Code binary under the sign-in its owner made with
`claude auth login`.
"""

import math
import re
import time
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from app.llm.adapters.base import LLMAdapter, as_count, collect, health_from_error
from app.llm.errors import (
    AuthenticationError,
    LLMError,
    LLMTimeoutError,
    MalformedResponseError,
    ModelNotFoundError,
    PermissionDeniedError,
    QuotaExceededError,
    ResponseTooLargeError,
)
from app.llm.http import Connection, loads_event, request_json, stream_lines
from app.llm.node_runtime import AGENT_TOKEN_HEADER
from app.llm.types import (
    EFFORTS,
    Effort,
    FinishReason,
    HealthStatus,
    LLMRequest,
    LLMResponse,
    ModelInfo,
    ProviderCommand,
    Role,
    StreamEvent,
    StreamEventType,
    Usage,
    known_efforts,
)

# Claude Code's model aliases, for an agent that can't list its models; "default"
# lets the plan pick its default model
MODEL_ALIASES = {
    "default": "Plan default",
    "sonnet": "Claude Sonnet (latest)",
    "opus": "Claude Opus (latest)",
    "haiku": "Claude Haiku (latest)",
}
_FULL: list[Effort] = list(EFFORTS)
# Claude Code names only the newest version of each family. It runs these too, by
# their full name. Active versions and their levels, checked 2026-12-25:
# platform.claude.com/docs/en/about-claude/model-deprecations,
# code.claude.com/docs/en/model-config. Sonnet 4.6 is left out: it is no longer
# in the plans' own list.
VERSIONS: dict[str, list[Effort]] = {
    "claude-fable-5-2": _FULL,
    "claude-fable-5-1": _FULL,
    "claude-fable-5": _FULL,
    "claude-opus-5-6": _FULL,
    "claude-opus-5-5": _FULL,
    "claude-opus-5": _FULL,
    "claude-opus-4-8": _FULL,
    "claude-opus-4-7": _FULL,
    "claude-opus-4-6": ["low", "medium", "high", "max"],
    "claude-sonnet-5-6": _FULL,
    "claude-sonnet-5-5": _FULL,
    "claude-sonnet-5": _FULL,
    "claude-haiku-5-5": _FULL,
}
_NAME = re.compile(r"claude-([a-z]+)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{8})?")


def model_name(model: str) -> str:
    """claude-opus-5-6 -> Claude Opus 5.6"""
    match = _NAME.fullmatch(model)
    if match is None:
        return model
    family, major, minor = match.groups()
    return f"Claude {family.capitalize()} {major}{f'.{minor}' if minor else ''}"


def _extra_cost(model: str, plan: Any, told: bool = False) -> str:
    """Fable is part of Max and Ultra; on other plans it can be billed on top."""
    if told or (plan == "pro" and "fable" in model):
        return ", needs usage credits"
    if "fable" in model and plan not in ("max", "ultra"):
        return ", can need usage credits"
    return ""


NOT_ENABLED = (
    "Claude isn't turned on for this computer. In its Lycosa app: Settings, This computer, "
    "Local node, Claude plan. Without the app: LYCOSA_CLAUDE_SUBSCRIPTION=true for its agent"
)
SIGN_IN_HINT = "Claude Code on the node is not signed in; run `claude auth login` on that machine"


class _NodeTimeout(LLMTimeoutError):
    # the node already waited its own timeout; repeating the run would only
    # spend more of the user's plan
    retryable = False


def _dollars(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _agent_error(code: Any, provider: str) -> LLMError:
    match code:
        case "not_signed_in":
            return AuthenticationError(SIGN_IN_HINT, provider=provider)
        case "usage_limit":
            return QuotaExceededError(
                "Your Claude plan's usage limit is reached; it resets later", provider=provider
            )
        case "model_unavailable":
            return ModelNotFoundError(
                "This model is not available on your Claude plan", provider=provider
            )
        case "timeout":
            return _NodeTimeout("Claude Code on the node did not finish in time", provider=provider)
        case "output_too_large":
            return ResponseTooLargeError(provider=provider)
        case "not_installed":
            return LLMError("Claude Code is not installed on the node", provider=provider)
        case _:
            return LLMError("Claude Code failed on the node", provider=provider)


def _from_agent_status(exc: LLMError, provider: str) -> LLMError:
    """The agent's own HTTP refusals, which the generic mapping would read as
    a provider key problem."""
    match exc.status:
        case 401:
            return LLMError(
                "The node did not accept the controller; wait for its next heartbeat",
                provider=provider,
                status=401,
            )
        case 403:
            return PermissionDeniedError(
                "This node's Claude plan serves a different Lycosa user "
                "(LYCOSA_CLAUDE_SUBSCRIPTION_OWNER on the node)",
                provider=provider,
                status=403,
            )
        case 404:
            return LLMError(
                NOT_ENABLED,
                provider=provider,
                status=404,
            )
    return exc


class ClaudeSubscriptionAdapter(LLMAdapter):
    reasoning_effort_param = True
    effort_values = EFFORTS

    def headers(self, conn: Connection) -> dict[str, str]:
        return {**conn.headers, AGENT_TOKEN_HEADER: conn.credential or ""}

    @staticmethod
    def convert_messages(request: LLMRequest) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        system = request.system_text()
        if system:
            messages.append({"role": "system", "content": system})
        for message in request.messages:
            if message.role in (Role.USER, Role.ASSISTANT):
                # an agent from before ADR-080 refuses parts, so no picture is lost silently
                content: Any = message.text()
                if message.images() and not isinstance(message.content, str):
                    content = [part.model_dump() for part in message.content]
                messages.append({"role": message.role.value, "content": content})
        return messages

    async def generate(self, conn: Connection, request: LLMRequest) -> LLMResponse:
        return await collect(
            self.stream(conn, request), provider=self.provider, model=request.model
        )

    async def stream(self, conn: Connection, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        body: dict[str, Any] = {
            "model": request.model or "default",
            "messages": self.convert_messages(request),
        }
        if request.reasoning_effort is not None:
            body["effort"] = request.reasoning_effort
        finished = False
        counted: Usage | None = None  # sent on with the model that answered, at the end
        try:
            async for line in stream_lines(
                conn, "POST", "/claude/complete", headers=self.headers(conn), json_body=body
            ):
                if not line.strip():
                    continue
                event = loads_event(line, self.provider)
                if not isinstance(event, dict):
                    raise MalformedResponseError(provider=self.provider)
                kind = event.get("type")
                text = event.get("text")
                if kind == "text" and isinstance(text, str):
                    yield StreamEvent(type=StreamEventType.TEXT, text=text)
                elif kind == "reasoning" and isinstance(text, str):
                    yield StreamEvent(type=StreamEventType.REASONING, text=text)
                elif kind == "usage":
                    counted = Usage(
                        prompt_tokens=as_count(event.get("input_tokens")),
                        completion_tokens=as_count(event.get("output_tokens")),
                        cached_tokens=as_count(event.get("cached_tokens")),
                        cache_write_tokens=as_count(event.get("cache_write_tokens")),
                        list_cost=_dollars(event.get("list_cost_usd")),
                    ).with_total()
                elif kind == "finish":
                    finished = True
                    if counted is not None:
                        name = event.get("model")
                        answered = name if isinstance(name, str) and name else None
                        yield StreamEvent(
                            type=StreamEventType.USAGE,
                            usage=counted.model_copy(update={"answered_model": answered}),
                        )
                    reason = event.get("reason")
                    yield StreamEvent(
                        type=StreamEventType.FINISH,
                        finish_reason=FinishReason(reason)
                        if reason in ("stop", "length")
                        else FinishReason.OTHER,
                    )
                elif kind == "error":
                    raise _agent_error(event.get("code"), self.provider)
        except LLMError as exc:
            raise _from_agent_status(exc, self.provider) from None
        if not finished:
            raise MalformedResponseError(provider=self.provider)

    async def list_models(self, conn: Connection) -> list[ModelInfo]:
        """What Claude Code on the computer offers, then the earlier versions."""
        try:
            answer = await request_json(conn, "GET", "/claude/models", headers=self.headers(conn))
        except LLMError as exc:
            if exc.status != 404:
                raise _from_agent_status(exc, self.provider) from None
            answer = None  # an agent from before ADR-069
        answer = answer if isinstance(answer, dict) else {}
        plan = answer.get("plan")
        models: list[ModelInfo] = []
        newest: set[str] = set()
        for item in answer.get("models") or []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            resolved = item["resolved"] if isinstance(item.get("resolved"), str) else item["id"]
            newest.add(resolved)
            if item["id"] == "default":
                name = f"Plan default ({model_name(resolved)})"
            else:
                name = f"{model_name(resolved)} (latest)"
            name += _extra_cost(resolved, plan, item.get("credits") is True)
            models.append(self._model(item["id"], name, known_efforts(item.get("efforts"))))
        if not models:
            return [self._model(alias, name, []) for alias, name in MODEL_ALIASES.items()]
        for version, levels in VERSIONS.items():
            if version not in newest:
                name = model_name(version) + _extra_cost(version, plan)
                models.append(self._model(version, name, levels))
        return models

    async def commands(self, conn: Connection) -> list[ProviderCommand]:
        try:
            answer = await request_json(conn, "GET", "/claude/commands", headers=self.headers(conn))
        except LLMError as exc:
            if exc.status == 404:  # an agent from before ADR-091
                return []
            raise _from_agent_status(exc, self.provider) from None
        found = answer.get("commands") if isinstance(answer, dict) else None
        return [ProviderCommand.model_validate(c) for c in found or []]

    async def run_command(self, conn: Connection, name: str) -> str:
        path = f"/claude/commands/{quote(name, safe='')}"
        try:
            answer = await request_json(conn, "POST", path, headers=self.headers(conn))
        except LLMError as exc:
            raise _from_agent_status(exc, self.provider) from None
        text = answer.get("text") if isinstance(answer, dict) else None
        if not isinstance(text, str):
            raise MalformedResponseError(provider=self.provider)
        return text

    def _model(self, name: str, display_name: str, levels: list[Effort]) -> ModelInfo:
        return ModelInfo(
            provider=self.provider, id=name, display_name=display_name, effort_levels=levels
        )

    async def node_status(self, conn: Connection) -> dict[str, Any]:
        """The agent's view: installed, version, signed in, plan, plan usage,
        and whether it serves the Lycosa user named on the connection."""
        try:
            data = await request_json(conn, "GET", "/claude/status", headers=self.headers(conn))
        except LLMError as exc:
            raise _from_agent_status(exc, self.provider) from None
        if not isinstance(data, dict):
            raise MalformedResponseError(provider=self.provider)
        return data

    async def health_check(self, conn: Connection) -> HealthStatus:
        started = time.monotonic()
        try:
            status = await self.node_status(conn)
        except LLMError as exc:
            return health_from_error(exc)
        latency = int((time.monotonic() - started) * 1000)
        if not status.get("enabled"):
            return HealthStatus(
                status="error",
                detail=NOT_ENABLED,
                latency_ms=latency,
            )
        if not status.get("installed"):
            return HealthStatus(
                status="error",
                detail="Claude Code is not installed on the node",
                latency_ms=latency,
            )
        if not status.get("owner_matches"):
            return HealthStatus(
                status="unauthorized",
                detail="This node's Claude plan serves a different Lycosa user",
                latency_ms=latency,
            )
        if not status.get("signed_in"):
            return HealthStatus(status="unauthorized", detail=SIGN_IN_HINT, latency_ms=latency)
        plan = status.get("plan") if isinstance(status.get("plan"), str) else None
        version = status.get("version") if isinstance(status.get("version"), str) else None
        detail = f"Claude Code {version or ''} signed in".replace("  ", " ")
        if plan:
            detail += f" ({plan} plan)"
        return HealthStatus(
            status="ready",
            detail=detail,
            latency_ms=latency,
            models_available=len(MODEL_ALIASES),
        )
