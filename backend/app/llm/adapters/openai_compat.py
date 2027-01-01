"""OpenAI Chat Completions wire format, shared by every provider that speaks it.

Provider differences (token-limit field name, stream usage option, reasoning
effort, model-list metadata) are class attributes or small overrides in the
subclasses; nothing provider-specific leaks out of this module.
"""

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from app.llm import speech
from app.llm.adapters.base import (
    LLMAdapter,
    ToolCallAccumulator,
    as_bool,
    as_count,
    as_dict,
    as_positive,
    health_from_error,
    parse_arguments,
)
from app.llm.errors import (
    LLMError,
    MalformedResponseError,
    ModelNotFoundError,
    PermissionDeniedError,
    QuotaExceededError,
    RateLimitError,
    explained,
    from_stream_payload,
)
from app.llm.http import (
    Connection,
    iter_sse,
    loads_event,
    request_bytes,
    request_json,
    stream_lines,
)
from app.llm.speech import Sound
from app.llm.types import (
    EFFORTS,
    Effort,
    FinishReason,
    HealthStatus,
    ImagePart,
    LLMCapabilities,
    LLMRequest,
    LLMResponse,
    Message,
    ModelInfo,
    Role,
    StreamEvent,
    StreamEventType,
    ToolCall,
    Usage,
    known_efforts,
)

_FINISH = {
    "stop": FinishReason.STOP,
    "end_turn": FinishReason.STOP,
    "length": FinishReason.LENGTH,
    "tool_calls": FinishReason.TOOL_CALLS,
    "function_call": FinishReason.TOOL_CALLS,
    "content_filter": FinishReason.CONTENT_FILTER,
}


def from_tool(message: Message) -> str:
    """Beside a picture that had to leave its tool's answer: whose it is."""
    return (
        f"The picture that the tool {message.name or ''} gave (call {message.tool_call_id}). "
        "It comes from the tool, not from the user."
    )


def map_finish(value: Any) -> FinishReason:
    return _FINISH.get(value, FinishReason.OTHER) if isinstance(value, str) else FinishReason.OTHER


class OpenAICompatibleAdapter(LLMAdapter):
    chat_path = "/chat/completions"
    models_path = "/models"
    max_tokens_field = "max_tokens"
    send_stream_usage = False  # stream_options.include_usage, where documented
    reasoning_effort_param = False
    pictures_in_tool_answers = False  # the format allows only text there

    # --- request translation -----------------------------------------------------

    def headers(self, conn: Connection) -> dict[str, str]:
        headers = {**conn.headers, "Content-Type": "application/json"}
        if conn.credential:
            headers["Authorization"] = f"Bearer {conn.credential}"
        return headers

    @staticmethod
    def _image(part: ImagePart) -> dict[str, Any]:
        url = f"data:{part.media_type};base64,{part.data}"
        return {"type": "image_url", "image_url": {"url": url}}

    def _content(self, message: Message) -> str | list[dict[str, Any]]:
        if isinstance(message.content, str):
            return message.content
        return [
            self._image(p) if isinstance(p, ImagePart) else {"type": "text", "text": p.text}
            for p in message.content
        ]

    def convert_messages(self, request: LLMRequest) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        system = request.system_text()
        if system:
            out.append({"role": "system", "content": system})
        # Pictures of tools go in a user message, behind all answers of the same step:
        # nothing may stand between those (ADR-080)
        shown: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == Role.SYSTEM:
                continue  # hoisted into the leading system message above
            if shown and message.role != Role.TOOL:
                out.append({"role": "user", "content": shown})
                shown = []
            if message.role == Role.USER:
                out.append({"role": "user", "content": self._content(message)})
            elif message.role == Role.ASSISTANT:
                item: dict[str, Any] = {"role": "assistant", "content": message.text()}
                if message.tool_calls:
                    item["content"] = message.text() or None
                    item["tool_calls"] = [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {
                                "name": call.name,
                                "arguments": json.dumps(call.arguments),
                            },
                        }
                        for call in message.tool_calls
                    ]
                out.append(item)
            else:
                inside = self.pictures_in_tool_answers and message.images()
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": message.tool_call_id,
                        "content": self._content(message) if inside else message.text(),
                    }
                )
                if message.images() and not inside:
                    shown.append({"type": "text", "text": from_tool(message)})
                    shown += [self._image(p) for p in message.images()]
        if shown:
            out.append({"role": "user", "content": shown})
        return out

    def build_payload(self, request: LLMRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": self.convert_messages(request),
            "stream": stream,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload[self.max_tokens_field] = request.max_tokens
        if request.stop:
            payload["stop"] = request.stop
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in request.tools
            ]
        if request.tool_choice is not None:
            choice = request.tool_choice
            payload["tool_choice"] = (
                {"type": "function", "function": {"name": choice.name}}
                if choice.mode == "tool"
                else choice.mode
            )
        if request.parallel_tool_calls is not None and request.tools:
            payload["parallel_tool_calls"] = request.parallel_tool_calls
        rf = request.response_format
        if rf is not None and rf.type == "json_object":
            payload["response_format"] = {"type": "json_object"}
        elif rf is not None and rf.type == "json_schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": rf.name, "schema": rf.json_schema, "strict": rf.strict},
            }
        if request.reasoning_effort is not None:
            payload["reasoning_effort"] = request.reasoning_effort
        if stream and (self.send_stream_usage or self.spec.stream_usage):
            payload["stream_options"] = {"include_usage": True}
        return payload

    # --- response translation ----------------------------------------------------

    def parse_usage(self, raw: Any) -> Usage:
        if not isinstance(raw, dict):
            return Usage()
        details = raw.get("completion_tokens_details")
        reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
        details = raw.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        return Usage(
            prompt_tokens=as_count(raw.get("prompt_tokens")),
            completion_tokens=as_count(raw.get("completion_tokens")),
            total_tokens=as_count(raw.get("total_tokens")),
            reasoning_tokens=as_count(reasoning),
            cached_tokens=as_count(cached),
        ).with_total()

    @staticmethod
    def _text(value: Any) -> str | None:
        if isinstance(value, str):
            return value
        if isinstance(value, list):  # some servers return content parts
            return "".join(
                p.get("text", "") for p in value if isinstance(p, dict) and p.get("type") == "text"
            )
        return None

    def parse_response(self, data: Any, request: LLMRequest) -> LLMResponse:
        try:
            choice = data["choices"][0]
            message = choice.get("message") or {}
        except (KeyError, IndexError, TypeError, AttributeError):
            raise MalformedResponseError(provider=self.provider) from None
        content = self._text(message.get("content"))
        if content is None and message.get("content") is not None:
            raise MalformedResponseError(provider=self.provider)
        calls = []
        for i, raw in enumerate(message.get("tool_calls") or []):
            function = raw.get("function") if isinstance(raw, dict) else None
            if not isinstance(function, dict) or not isinstance(function.get("name"), str):
                raise MalformedResponseError(provider=self.provider)
            calls.append(
                ToolCall(
                    id=raw.get("id") or f"call_{i}",
                    name=function["name"],
                    arguments=parse_arguments(function.get("arguments"), self.provider),
                )
            )
        reasoning = message.get("reasoning_content") or message.get("reasoning")
        metadata = {"response_id": data["id"]} if isinstance(data.get("id"), str) else {}
        return LLMResponse(
            content=content or "",
            reasoning=reasoning if isinstance(reasoning, str) and reasoning else None,
            tool_calls=calls,
            finish_reason=map_finish(choice.get("finish_reason")),
            provider=self.provider,
            model=data.get("model") if isinstance(data.get("model"), str) else request.model,
            usage=self.parse_usage(data.get("usage")),
            metadata=metadata,
        )

    # --- interface -----------------------------------------------------------------

    async def generate(self, conn: Connection, request: LLMRequest) -> LLMResponse:
        self.require_credential(conn)
        data = await request_json(
            conn,
            "POST",
            self.chat_path,
            headers=self.headers(conn),
            json_body=self.build_payload(request, stream=False),
        )
        return self.parse_response(data, request)

    async def stream(self, conn: Connection, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        self.require_credential(conn)
        lines = stream_lines(
            conn,
            "POST",
            self.chat_path,
            headers={**self.headers(conn), "Accept": "text/event-stream"},
            json_body=self.build_payload(request, stream=True),
        )
        calls = ToolCallAccumulator(self.provider)
        finish: FinishReason | None = None
        usage: Usage | None = None
        async for _event, data in iter_sse(lines):
            if data.strip() == "[DONE]":
                break
            chunk = loads_event(data, self.provider)
            if not isinstance(chunk, dict):
                raise MalformedResponseError(provider=self.provider)
            if "error" in chunk:
                raise from_stream_payload(chunk, provider=self.provider)
            if chunk.get("usage"):
                usage = self.parse_usage(chunk["usage"])
            for choice in chunk.get("choices") or []:
                if not isinstance(choice, dict) or choice.get("index", 0) != 0:
                    continue
                delta = choice.get("delta") or {}
                text = self._text(delta.get("content"))
                if text:
                    yield StreamEvent(type=StreamEventType.TEXT, text=text)
                thought = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(thought, str) and thought:
                    yield StreamEvent(type=StreamEventType.REASONING, text=thought)
                for raw in delta.get("tool_calls") or []:
                    if not isinstance(raw, dict):
                        continue
                    function = raw.get("function") or {}
                    index = raw.get("index", 0) if isinstance(raw.get("index"), int) else 0
                    calls.add(index, raw.get("id"), function.get("name"), function.get("arguments"))
                    yield StreamEvent(
                        type=StreamEventType.TOOL_CALL_DELTA,
                        index=index,
                        tool_call_id=raw.get("id"),
                        tool_name=function.get("name"),
                        arguments_delta=function.get("arguments"),
                    )
                if choice.get("finish_reason"):
                    finish = map_finish(choice["finish_reason"])
        for call in calls.complete():
            yield StreamEvent(type=StreamEventType.TOOL_CALL, tool_call=call)
        if usage is not None:
            yield StreamEvent(type=StreamEventType.USAGE, usage=usage)
        yield StreamEvent(type=StreamEventType.FINISH, finish_reason=finish or FinishReason.OTHER)

    # --- sound (ADR-099) -------------------------------------------------------

    async def _heard(self, conn: Connection, asked: dict[str, Any], sound: bytes) -> dict[str, Any]:
        headers = {k: v for k, v in self.headers(conn).items() if k != "Content-Type"}
        heard = await request_json(
            conn,
            "POST",
            "/audio/transcriptions",
            headers=headers,
            form_body=asked,
            files={"file": ("talk.wav", speech.as_wav(sound), "audio/wav")},
        )
        if not isinstance(heard, dict) or not isinstance(heard.get("text"), str):
            raise MalformedResponseError(provider=self.provider)
        return heard

    async def write_down(
        self, conn: Connection, model: str, sound: bytes, languages: list[str]
    ) -> tuple[str, Usage]:
        self.require_credential(conn)
        codes = speech.codes(languages)
        whisper = "whisper" in model.lower()  # only Whisper says how sure it was
        asked: dict[str, Any] = {"model": model, "response_format": "json"}
        if whisper:
            asked |= {"response_format": "verbose_json", "temperature": "0"}
        if len(codes) == 1:
            asked["language"] = codes[0]
        elif codes and model.startswith("gpt-transcribe"):
            asked["languages[]"] = codes
        heard = await self._heard(conn, asked, sound)
        said = str(heard.get("language") or "").lower()
        if whisper and len(codes) > 1 and said and not speech.is_one_of(said, codes):
            # a short "yes" is often taken for another language: the user's first one counts
            heard = await self._heard(conn, {**asked, "language": codes[0]}, sound)
        return speech.sure(heard), Usage()

    async def read_aloud(
        self, conn: Connection, model: str, voice: str, text: str, manner: str
    ) -> Sound:
        self.require_credential(conn)
        speech.check_voice(self.provider, model, voice)
        body = {"model": model, "voice": voice, "input": text, "response_format": "wav"}
        wav = await request_bytes(
            conn, "POST", "/audio/speech", headers=self.headers(conn), json_body=body
        )
        return Sound(*speech.from_wav(wav, self.provider), Usage())

    # --- model discovery -------------------------------------------------------

    def model_capabilities(self, item: dict[str, Any]) -> LLMCapabilities:
        return LLMCapabilities()

    def model_info(self, item: dict[str, Any]) -> ModelInfo:
        context = next(
            (
                as_positive(item.get(key))
                for key in (
                    "context_length",
                    "context_window",
                    "max_context_length",
                    "max_model_len",
                )
                if as_positive(item.get(key))
            ),
            None,
        )
        top = as_dict(item.get("top_provider"))
        name = item.get("name") or item.get("display_name")
        return ModelInfo(
            provider=self.provider,
            id=item["id"],
            display_name=name if isinstance(name, str) else None,
            context_window=context,
            max_output_tokens=as_positive(item.get("max_output_tokens"))
            or as_positive(top.get("max_completion_tokens")),
            capabilities=self.model_capabilities(item).model_copy(
                update=speech.known(self.provider, item["id"])
            ),
        )

    async def list_models(self, conn: Connection) -> list[ModelInfo]:
        self.require_credential(conn)
        data = await request_json(conn, "GET", self.models_path, headers=self.headers(conn))
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise MalformedResponseError(provider=self.provider)
        return [
            self.model_info(item)
            for item in items
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
        ]


# --- providers that speak the format, with their documented differences ----------


class OpenAIAdapter(OpenAICompatibleAdapter):
    # max_tokens is deprecated and rejected by o-series models
    max_tokens_field = "max_completion_tokens"
    send_stream_usage = True
    reasoning_effort_param = True


class DeepSeekAdapter(OpenAICompatibleAdapter):
    send_stream_usage = True
    reasoning_effort_param = True

    def model_capabilities(self, item: dict[str, Any]) -> LLMCapabilities:
        modalities = item.get("input_modalities")
        vision = "image" in modalities if isinstance(modalities, list) else None
        return LLMCapabilities(vision=vision)


class QwenAdapter(OpenAICompatibleAdapter):
    send_stream_usage = True


class XAIAdapter(OpenAICompatibleAdapter):
    max_tokens_field = "max_completion_tokens"
    send_stream_usage = True
    reasoning_effort_param = True


class MistralAdapter(OpenAICompatibleAdapter):
    # a tool's answer is text or a list of chunks, also pictures (`ToolMessage` in its
    # SDK 3.14.0); a user message right after a tool's answer is refused
    pictures_in_tool_answers = True

    def model_capabilities(self, item: dict[str, Any]) -> LLMCapabilities:
        caps = as_dict(item.get("capabilities"))
        return LLMCapabilities(
            chat=as_bool(caps.get("completion_chat")),
            tool_calling=as_bool(caps.get("function_calling")),
            vision=as_bool(caps.get("vision")),
        )


class OpenRouterAdapter(OpenAICompatibleAdapter):
    send_stream_usage = True
    reasoning_effort_param = True

    async def health_check(self, conn: Connection) -> HealthStatus:
        """OpenRouter's /models is public (a bad key still gets 200, verified
        live 2026-10-04), so first validate the key on the authenticated
        GET /key, then count models."""
        started = time.monotonic()
        try:
            self.require_credential(conn)
            await request_json(conn, "GET", "/key", headers=self.headers(conn))
            models = await self.list_models(conn)
        except LLMError as exc:
            return health_from_error(exc)
        return HealthStatus(
            status="ready",
            latency_ms=int((time.monotonic() - started) * 1000),
            models_available=len(models),
        )

    def parse_usage(self, raw: Any) -> Usage:
        usage = super().parse_usage(raw)
        cost = raw.get("cost") if isinstance(raw, dict) else None
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
            usage = usage.model_copy(update={"reported_cost": float(cost)})
        return usage

    def model_capabilities(self, item: dict[str, Any]) -> LLMCapabilities:
        params = item.get("supported_parameters")
        arch = as_dict(item.get("architecture"))
        modalities = arch.get("input_modalities")
        has = (lambda p: p in params) if isinstance(params, list) else (lambda p: None)
        return LLMCapabilities(
            tool_calling=has("tools"),
            structured_output=has("structured_outputs"),
            json_mode=has("response_format"),
            reasoning=has("reasoning"),
            vision="image" in modalities if isinstance(modalities, list) else None,
        )


class ZaiAdapter(OpenAICompatibleAdapter):
    """Z.ai's GLM models, by key or by the GLM Coding Plan. Its list doesn't say
    how much a model can think, its documentation does
    (docs.z.ai/api-reference/llm/chat-completion, checked 2026-12-25)."""

    reasoning_effort_param = True
    effort_values = EFFORTS
    _LEVELS: tuple[tuple[str, list[Effort]], ...] = (
        ("glm-5.4", ["low", "high", "max"]),
        ("glm-5.3", ["low", "high", "max"]),
        ("glm-5.2", ["high", "max"]),  # it takes the others, and rounds them up to these
    )

    def model_info(self, item: dict[str, Any]) -> ModelInfo:
        levels = next((e for name, e in self._LEVELS if item["id"].lower().startswith(name)), [])
        return super().model_info(item).model_copy(update={"effort_levels": levels})

    def build_payload(self, request: LLMRequest, *, stream: bool) -> dict[str, Any]:
        payload = super().build_payload(request, stream=stream)
        if request.reasoning_effort is not None:
            payload["thinking"] = {"type": "enabled"}  # the effort counts only with it
        return payload


_PLAN_UNUSABLE = (
    "Z.ai takes this key, but the GLM Coding Plan can't be used with it: the plan isn't active, "
    "its quota is used up, or Z.ai doesn't count Lycosa among the plan's tools. A normal Z.ai key "
    "(pay as you go) works with the provider Z.ai (GLM)."
)
_PLAN_LIMIT = "The GLM Coding Plan's usage limit is reached. It is filled up again later."
_PLAN_FAULTS: dict[str, tuple[type[LLMError], str]] = {
    "1113": (QuotaExceededError, _PLAN_UNUSABLE),
    "1220": (PermissionDeniedError, "This key may not use the address of the GLM Coding Plan."),
    "1308": (QuotaExceededError, _PLAN_LIMIT),
    "1309": (QuotaExceededError, "The GLM Coding Plan has expired. Renew it at Z.ai."),
    "1310": (QuotaExceededError, _PLAN_LIMIT),
    "1311": (ModelNotFoundError, "This model isn't a part of your GLM Coding Plan."),
    "1313": (
        PermissionDeniedError,
        "Z.ai limits this plan under its fair use policy. You can ask Z.ai to lift it.",
    ),
}
_PLAN_ADDRESS = (
    "Z.ai answers, but it has nothing at the address of the GLM Coding Plan. The address may have "
    "changed: look for a newer version of Lycosa."
)


class GlmPlanAdapter(ZaiAdapter):
    """The GLM Coding Plan: Z.ai's models at an address of their own, paid by a subscription.
    Its faults and what they mean: docs.z.ai/api-reference/api-code and docs.z.ai/devpack/faq,
    read on 2027-01-01."""

    async def health_check(self, conn: Connection) -> HealthStatus:
        """The list answers without a plan too, so one word is asked for: only that shows that the
        plan can be used."""
        started = time.monotonic()
        try:
            try:
                models = await self.list_models(conn)
            except ModelNotFoundError:
                return HealthStatus(status="error", detail=_PLAN_ADDRESS)
            if models:
                ids = [m.id for m in models]
                cheap = next((i for i in ids if "flash" in i.lower()), ids[0])
                word = [Message(role="user", content="Hi")]
                await self.generate(conn, LLMRequest(model=cheap, messages=word, max_tokens=1))
        except LLMError as exc:
            return health_from_error(exc)
        return HealthStatus(
            status="ready",
            latency_ms=int((time.monotonic() - started) * 1000),
            models_available=len(models),
        )

    async def generate(self, conn: Connection, request: LLMRequest) -> LLMResponse:
        try:
            return await super().generate(conn, request)
        except LLMError as exc:
            raise explained(exc, _PLAN_FAULTS, provider=self.provider) from None

    async def stream(self, conn: Connection, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        try:
            async for event in super().stream(conn, request):
                yield event
        except LLMError as exc:
            raise explained(exc, _PLAN_FAULTS, provider=self.provider) from None


class LMStudioAdapter(OpenAICompatibleAdapter):
    pass


class VLLMAdapter(OpenAICompatibleAdapter):
    send_stream_usage = True


class OpenCodeZenAdapter(OpenAICompatibleAdapter):
    """OpenCode Zen / Go (opencode.ai/docs/en/zen, checked 2026-12-15): Console
    translates every text model to Chat Completions. Its model list lives at
    /inference/v1/models and also names image, video and embedding models,
    which are not chat models.

    Its free chat models are "only available from within OpenCode"
    (opencode.ai/docs/console/harnesses, checked 2026-12-24). They are left out
    of the list, and a refusal of one that was saved or typed says so: it can
    come as a rate limit, which waiting doesn't end."""

    send_stream_usage = True
    reasoning_effort_param = True
    effort_values = EFFORTS
    models_path = "https://opencode.ai/inference/v1/models"
    _NOT_CHAT = frozenset({"image", "video", "embedding", "embeddings"})

    async def list_models(self, conn: Connection) -> list[ModelInfo]:
        self.require_credential(conn)
        data = await request_json(conn, "GET", self.models_path, headers=self.headers(conn))
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise MalformedResponseError(provider=self.provider)
        return [
            self.model_info(item)
            for item in items
            if isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"]
            and item.get("type") not in self._NOT_CHAT
            and not self._free(item["id"], item)
        ]

    def model_info(self, item: dict[str, Any]) -> ModelInfo:
        # its list names each model's levels (docs/console/api/models, 2026-12-25)
        info = super().model_info(item)
        reasoning = as_dict(as_dict(item.get("capabilities")).get("reasoning"))
        return info.model_copy(update={"effort_levels": known_efforts(reasoning.get("effort"))})

    @staticmethod
    def _free(model: str, item: dict[str, Any] | None = None) -> bool:
        if model.endswith("-free") or model == "big-pickle":
            return True
        text = as_dict(as_dict((item or {}).get("cost")).get("text"))
        prices = [as_dict(text.get(side)).get("price") for side in ("input", "output")]
        return prices == [0, 0]

    def _refused(self, exc: LLMError, model: str) -> LLMError:
        if not self._free(model):
            return exc
        return PermissionDeniedError(
            "OpenCode gives its free models only to its own app, so this one doesn't work in "
            "Lycosa. Choose a paid OpenCode model, or a model of another provider",
            provider=self.provider,
            status=exc.status,
        )

    async def generate(self, conn: Connection, request: LLMRequest) -> LLMResponse:
        try:
            return await super().generate(conn, request)
        except (RateLimitError, PermissionDeniedError, QuotaExceededError) as exc:
            raise self._refused(exc, request.model) from exc

    async def stream(self, conn: Connection, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        try:
            async for event in super().stream(conn, request):
                yield event
        except (RateLimitError, PermissionDeniedError, QuotaExceededError) as exc:
            raise self._refused(exc, request.model) from exc
