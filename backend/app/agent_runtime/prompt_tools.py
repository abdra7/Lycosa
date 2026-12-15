"""Prompt-JSON tool calling (playbook Phase G, Sprint 17 §13).

For models without native tool calling, including the Claude plan (official
Claude Code with every Claude Code tool turned off): the permitted tool
schemas go in the system prompt, and the model answers with exactly one JSON
object `{"tool": ..., "arguments": {...}}` to use a tool, or plain text to
finish.

The reply is parsed strictly. A tool call is accepted only when the whole
reply is that one JSON object and its arguments match the tool's schema.
Anything that looks like an attempt but is not exactly that gets a repair
message; code fences and free text are never executed. Accepted calls become
ordinary ToolCalls, so the runtime's mode policy, approvals, signed
destructive calls, checkpoints and audit apply exactly as for native calls.
"""

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any

from app.llm.types import MAX_TEXT_CHARS, Message, Role, ToolCall, ToolSpec

MAX_REPAIRS = 2
MAX_SCHEMA_CHARS = 4_000
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# an attempt at a call that is not exactly one JSON object: repair, never run
_ATTEMPT = re.compile(r'\{\s*"tool"\s*:|^\s*[\[{]|```')

PROTOCOL = """\
Tools: you act in the workspace only through the tools listed below. To use a \
tool, reply with ONLY one JSON object, with no other text and no code fence:
{"tool": "<tool name>", "arguments": {<arguments matching the tool's parameters>}}
Use one tool per reply. The next message will give you the tool's result. Never \
claim a result you did not receive. When you are finished, or need no tool, \
reply in plain text with no JSON object.

Available tools:"""


@dataclass(frozen=True)
class Final:
    text: str


@dataclass(frozen=True)
class Call:
    call: ToolCall


@dataclass(frozen=True)
class Invalid:
    reason: str


Parsed = Final | Call | Invalid


def system_prompt(base: str, specs: list[ToolSpec]) -> str:
    lines = [base, "", PROTOCOL]
    for spec in specs:
        schema = json.dumps(spec.parameters, separators=(",", ":"), ensure_ascii=False)
        lines.append(f"- {spec.name}: {spec.description}".rstrip())
        lines.append(f"  parameters: {schema[:MAX_SCHEMA_CHARS]}")
    return "\n".join(lines)


def repair_message(reason: str) -> Message:
    return Message(
        role=Role.USER,
        content=(
            f"Your last reply was not a valid tool call: {reason}. Nothing was run. "
            'Reply with ONLY one JSON object {"tool": "<tool name>", "arguments": {...}} '
            "to use a tool, or plain text with no JSON to finish."
        ),
    )


def parse(text: str, specs: dict[str, ToolSpec]) -> Parsed:
    stripped = (text or "").strip()
    if not stripped:
        return Invalid("the reply was empty")
    if not (stripped.startswith("{") and stripped.endswith("}")):
        if _ATTEMPT.search(stripped):
            return Invalid("the reply must be only the JSON object, with no other text or fence")
        return Final(stripped)
    try:
        data = json.loads(stripped)
    except ValueError:
        return Invalid("the JSON object could not be parsed")
    if not isinstance(data, dict):
        return Invalid("the reply must be a JSON object")
    if set(data) - {"tool", "arguments"} or "tool" not in data:
        return Invalid('the object must have exactly the keys "tool" and "arguments"')
    name = data["tool"]
    arguments = data.get("arguments", {})
    if not isinstance(name, str) or not TOOL_NAME.match(name):
        return Invalid('"tool" must be one of the listed tool names')
    if not isinstance(arguments, dict):
        return Invalid('"arguments" must be a JSON object')
    call = ToolCall(id=f"pj-{uuid.uuid4().hex[:24]}", name=name, arguments=arguments)
    spec = specs.get(name)
    if spec is None:
        # like a native call to an unknown tool: the runtime denies it and says so
        return Call(call)
    problem = schema_error(spec.parameters, arguments, "arguments")
    if problem:
        return Invalid(f"{name}: {problem}")
    return Call(call)


# --- a strict subset of JSON Schema: what the Local Agent's tool schemas use -----
# The agent validates again before running anything (ADR-046); this check only
# keeps malformed calls from reaching approvals and the node.

_TYPES: dict[str, Any] = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


def _is_type(value: Any, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    expected = _TYPES.get(kind)
    return expected is None or isinstance(value, expected)


def schema_error(schema: Any, value: Any, where: str) -> str | None:
    if not isinstance(schema, dict):
        return None
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else [kind] if isinstance(kind, str) else []
    if kinds and not any(_is_type(value, k) for k in kinds):
        return f"{where} must be {' or '.join(kinds)}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{where} must be one of {schema['enum']}"
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 10**9):
            return f"{where} has an invalid length"
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and not re.fullmatch(pattern, value):
            return f"{where} has an invalid format"
    if isinstance(value, int | float) and not isinstance(value, bool):
        if value < schema.get("minimum", float("-inf")) or value > schema.get(
            "maximum", float("inf")
        ):
            return f"{where} is out of range"
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            if problem := schema_error(schema["items"], item, f"{where}[{index}]"):
                return problem
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in value:
                return f"{where}.{key} is required"
        for key, item in value.items():
            if key in properties:
                if problem := schema_error(properties[key], item, f"{where}.{key}"):
                    return problem
            elif schema.get("additionalProperties") is False:
                return f"{where}.{key} is not a parameter of this tool"
    return None


# --- the transcript a prompt-JSON model sees ------------------------------------


def call_json(call: ToolCall) -> str:
    return json.dumps({"tool": call.name, "arguments": call.arguments}, ensure_ascii=False)


def render(messages: list[Message]) -> list[Message]:
    """Turn the canonical transcript (assistant tool_calls + tool messages) into
    plain user/assistant text, since these models (and the Claude plan
    adapter) take no tool roles. Consecutive same-role messages are merged."""
    out: list[Message] = []
    for message in messages:
        if message.role == Role.ASSISTANT:
            parts = [message.text()] if message.text() else []
            parts += [call_json(c) for c in message.tool_calls]
            role, text = Role.ASSISTANT, "\n".join(parts)
        elif message.role == Role.TOOL:
            role = Role.USER
            text = f"Result of {message.name or 'the tool'} (call {message.tool_call_id}):\n"
            text += message.text()
        elif message.role == Role.USER:
            role, text = Role.USER, message.text()
        else:
            continue
        if not text:
            continue
        text = text[:MAX_TEXT_CHARS]
        if out and out[-1].role == role and len(out[-1].text()) + len(text) + 2 <= MAX_TEXT_CHARS:
            out[-1] = Message(role=role, content=f"{out[-1].text()}\n\n{text}")
        else:
            out.append(Message(role=role, content=text))
    return out
