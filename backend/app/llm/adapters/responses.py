"""OpenAI Responses API wire format (`POST /responses`, server-sent events).

Used by the ChatGPT-plan provider (ADR-045), which OpenAI documents as
Responses-only with `store: false` and `stream: true` on every request, and
reusable by other Responses-native providers. A call counts as successful
only after `response.completed` (or a well-formed `response.incomplete`); an
interrupted stream is an error, never a partial success.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

from app.llm.adapters.base import (
    LLMAdapter,
    ToolCallAccumulator,
    as_count,
    as_dict,
    collect,
)
from app.llm.errors import (
    LLMError,
    MalformedResponseError,
    PermissionDeniedError,
    ProviderUnavailableError,
    QuotaExceededError,
    UnsupportedCapabilityError,
    from_stream_payload,
    known_code,
)
from app.llm.http import Connection, iter_sse, loads_event, request_json, stream_lines
from app.llm.types import (
    EFFORTS,
    Effort,
    FinishReason,
    LLMRequest,
    LLMResponse,
    Message,
    ModelInfo,
    Role,
    StreamEvent,
    StreamEventType,
    Usage,
    known_efforts,
)

_NOT_ELIGIBLE = (
    "OpenAI doesn't let this ChatGPT account use its plan in other apps. It needs a paid plan "
    "such as Plus or Pro; in a workspace, its administrator decides"
)
_NOT_GRANTED = (
    "OpenAI hasn't allowed Lycosa to use this plan. Disconnect the account, then connect it again "
    "and allow plan usage"
)
_NOT_CHECKED = "OpenAI couldn't check this ChatGPT plan just now; try again in a moment"
_LIMIT = "The ChatGPT plan's usage limit is reached; see Usage in ChatGPT's settings"
_NOT_SUPPORTED = "A ChatGPT plan doesn't support this model or part of this request"

# what OpenAI documents for a plan in another app ("Errors and recovery", 2026-12-25)
_PLAN_ERRORS: dict[str, tuple[type[LLMError], str]] = {
    "subscription_sharing_user_not_eligible": (PermissionDeniedError, _NOT_ELIGIBLE),
    "chatpass_v2_scope_not_authorized": (PermissionDeniedError, _NOT_GRANTED),
    "chatpass_v2_invalid_authorization_context": (PermissionDeniedError, _NOT_GRANTED),
    "subscription_sharing_invalid_user": (PermissionDeniedError, _NOT_GRANTED),
    "subscription_sharing_usage_limit_exceeded": (QuotaExceededError, _LIMIT),
    "insufficient_quota": (QuotaExceededError, _LIMIT),
    "subscription_sharing_usage_unavailable": (ProviderUnavailableError, _NOT_CHECKED),
    "subscription_sharing_user_unavailable": (ProviderUnavailableError, _NOT_CHECKED),
    "subscription_sharing_unsupported_capability": (UnsupportedCapabilityError, _NOT_SUPPORTED),
    "subscription_sharing_route_not_supported": (UnsupportedCapabilityError, _NOT_SUPPORTED),
}


class OpenAIResponsesAdapter(LLMAdapter):
    responses_path = "/responses"
    models_path = "/models"
    reasoning_effort_param = True
    store = False  # never ask the provider to keep the conversation

    def headers(self, conn: Connection) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if conn.credential:
            headers["Authorization"] = f"Bearer {conn.credential}"
        return headers

    # --- request -------------------------------------------------------------------

    @staticmethod
    def _user_content(message: Message) -> list[dict[str, Any]]:
        if isinstance(message.content, str):
            return [{"type": "input_text", "text": message.content}]
        parts: list[dict[str, Any]] = []
        for part in message.content:
            if part.type == "text":
                parts.append({"type": "input_text", "text": part.text})
            else:
                parts.append(
                    {
                        "type": "input_image",
                        "image_url": f"data:{part.media_type};base64,{part.data}",
                    }
                )
        return parts

    def build_input(self, request: LLMRequest) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == Role.SYSTEM:
                continue  # sent as top-level instructions
            if message.role == Role.USER:
                items.append({"role": "user", "content": self._user_content(message)})
            elif message.role == Role.ASSISTANT:
                text = message.text()
                if text:
                    items.append(
                        {"role": "assistant", "content": [{"type": "output_text", "text": text}]}
                    )
                for call in message.tool_calls:
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": call.id,
                            "name": call.name,
                            "arguments": json.dumps(call.arguments),
                        }
                    )
            elif message.role == Role.TOOL:
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.tool_call_id,
                        "output": self._user_content(message)
                        if message.images()  # the answer itself may hold a picture (ADR-080)
                        else message.text(),
                    }
                )
        return items

    def build_payload(self, request: LLMRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model,
            "input": self.build_input(request),
            "stream": True,
            "store": self.store,
        }
        instructions = request.system_text()
        if instructions:
            payload["instructions"] = instructions
        if request.max_tokens is not None:
            payload["max_output_tokens"] = request.max_tokens
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                }
                for t in request.tools
            ]
        if request.tool_choice is not None:
            mode = request.tool_choice.mode
            payload["tool_choice"] = (
                {"type": "function", "name": request.tool_choice.name} if mode == "tool" else mode
            )
        if request.parallel_tool_calls is not None:
            payload["parallel_tool_calls"] = request.parallel_tool_calls
        rf = request.response_format
        if rf is not None and rf.type == "json_schema":
            payload["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": rf.name,
                    "schema": rf.json_schema,
                    "strict": rf.strict,
                }
            }
        elif rf is not None and rf.type == "json_object":
            payload["text"] = {"format": {"type": "json_object"}}
        if request.reasoning_effort:
            payload["reasoning"] = {"effort": request.reasoning_effort}
        return payload

    # --- response ------------------------------------------------------------------

    def parse_usage(self, raw: Any) -> Usage:
        if not isinstance(raw, dict):
            return Usage()
        details = as_dict(raw.get("output_tokens_details"))
        return Usage(
            prompt_tokens=as_count(raw.get("input_tokens")),
            completion_tokens=as_count(raw.get("output_tokens")),
            total_tokens=as_count(raw.get("total_tokens")),
            reasoning_tokens=as_count(details.get("reasoning_tokens")),
            cached_tokens=as_count(as_dict(raw.get("input_tokens_details")).get("cached_tokens")),
        ).with_total()

    def _failure(self, payload: Any) -> LLMError:
        error = as_dict(as_dict(payload).get("error")) or as_dict(
            as_dict(as_dict(payload).get("response")).get("error")
        )
        failure = from_stream_payload({"error": error or payload}, provider=self.provider)
        failure.provider_code = known_code({"error": error} if error else payload)
        return failure

    async def stream(self, conn: Connection, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        self.require_credential(conn)
        lines = stream_lines(
            conn,
            "POST",
            self.responses_path,
            headers=self.headers(conn),
            json_body=self.build_payload(request),
        )
        calls = ToolCallAccumulator(self.provider)
        call_index: dict[str, int] = {}  # item id -> output index
        finish: FinishReason | None = None
        usage: Usage | None = None
        async for event_name, data in iter_sse(lines):
            if data.strip() == "[DONE]":
                break
            event = loads_event(data, self.provider)
            if not isinstance(event, dict):
                raise MalformedResponseError(provider=self.provider)
            kind = event.get("type") or event_name
            if kind == "response.output_text.delta":
                delta = event.get("delta")
                if isinstance(delta, str) and delta:
                    yield StreamEvent(type=StreamEventType.TEXT, text=delta)
            elif kind in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
                delta = event.get("delta")
                if isinstance(delta, str) and delta:
                    yield StreamEvent(type=StreamEventType.REASONING, text=delta)
            elif kind == "response.output_item.added":
                item = as_dict(event.get("item"))
                if item.get("type") == "function_call":
                    index = event.get("output_index")
                    index = index if isinstance(index, int) else len(call_index)
                    if isinstance(item.get("id"), str):
                        call_index[item["id"]] = index
                    calls.add(index, item.get("call_id"), item.get("name"), None)
                    yield StreamEvent(
                        type=StreamEventType.TOOL_CALL_DELTA,
                        index=index,
                        tool_call_id=item.get("call_id"),
                        tool_name=item.get("name"),
                    )
            elif kind == "response.function_call_arguments.delta":
                index = event.get("output_index")
                if not isinstance(index, int):
                    index = call_index.get(str(event.get("item_id")), 0)
                delta = event.get("delta")
                if isinstance(delta, str) and delta:
                    calls.add(index, arguments=delta)
                    yield StreamEvent(
                        type=StreamEventType.TOOL_CALL_DELTA, index=index, arguments_delta=delta
                    )
            elif kind == "response.completed":
                response = as_dict(event.get("response"))
                usage = self.parse_usage(response.get("usage"))
                finish = FinishReason.TOOL_CALLS if calls else FinishReason.STOP
            elif kind == "response.incomplete":
                response = as_dict(event.get("response"))
                usage = self.parse_usage(response.get("usage"))
                reason = as_dict(response.get("incomplete_details")).get("reason")
                finish = (
                    FinishReason.CONTENT_FILTER
                    if reason == "content_filter"
                    else FinishReason.LENGTH
                    if reason == "max_output_tokens"
                    else FinishReason.OTHER
                )
            elif kind in ("response.failed", "error"):
                raise self._failure(event)
        if finish is None:
            # no response.completed/incomplete: the stream was cut off
            raise ProviderUnavailableError(
                "The response stream ended before completion", provider=self.provider
            )
        for call in calls.complete():
            yield StreamEvent(type=StreamEventType.TOOL_CALL, tool_call=call)
        if usage is not None:
            yield StreamEvent(type=StreamEventType.USAGE, usage=usage)
        yield StreamEvent(type=StreamEventType.FINISH, finish_reason=finish)

    async def generate(self, conn: Connection, request: LLMRequest) -> LLMResponse:
        # streaming is required; fold the events into one response
        return await collect(
            self.stream(conn, request), provider=self.provider, model=request.model
        )

    async def list_models(self, conn: Connection) -> list[ModelInfo]:
        self.require_credential(conn)
        data = await request_json(conn, "GET", self.models_path, headers=self.headers(conn))
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise MalformedResponseError(provider=self.provider)
        return [
            ModelInfo(provider=self.provider, id=item["id"])
            for item in items
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
        ]


class ChatGPTPlanAdapter(OpenAIResponsesAdapter):
    """A ChatGPT Plus/Pro plan through Sign in with ChatGPT. Its model list is
    the account's own: a `models` array, shown when `visibility == "list"`, each
    with the reasoning levels it takes."""

    effort_values = EFFORTS

    def build_payload(self, request: LLMRequest) -> dict[str, Any]:
        payload = super().build_payload(request)
        # a plan refuses a request that names one of these ("Preview limitations")
        for name in ("max_output_tokens", "temperature"):
            payload.pop(name, None)
        return payload

    def _explained(self, exc: LLMError) -> LLMError:
        """The documented plan errors, in words that say what to do."""
        known = _PLAN_ERRORS.get(exc.provider_code or "")
        if known is None:
            return exc
        kind, message = known
        error = kind(
            message, provider=self.provider, status=exc.status, retry_after=exc.retry_after
        )
        error.provider_code = exc.provider_code
        return error

    async def stream(self, conn: Connection, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        try:
            async for event in super().stream(conn, request):
                yield event
        except LLMError as exc:
            raise self._explained(exc) from None

    @staticmethod
    def _levels(raw: Any) -> list[Effort]:
        return known_efforts([as_dict(level).get("effort") for level in raw or []])

    async def list_models(self, conn: Connection) -> list[ModelInfo]:
        self.require_credential(conn)
        try:
            data = await request_json(conn, "GET", self.models_path, headers=self.headers(conn))
        except LLMError as exc:
            raise self._explained(exc) from None
        items = data.get("models") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise MalformedResponseError(provider=self.provider)
        return [
            ModelInfo(
                provider=self.provider,
                id=item["slug"],
                display_name=item.get("display_name")
                if isinstance(item.get("display_name"), str)
                else None,
                effort_levels=self._levels(item.get("supported_reasoning_levels")),
            )
            for item in items
            if isinstance(item, dict)
            and isinstance(item.get("slug"), str)
            and item["slug"]
            and item.get("visibility", "list") == "list"
        ]
