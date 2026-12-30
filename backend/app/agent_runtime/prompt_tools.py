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

from app.llm.types import (
    MAX_TEXT_CHARS,
    ContentPart,
    Message,
    ResponseFormat,
    Role,
    TextPart,
    ToolCall,
    ToolSpec,
)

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

# the same, where the provider binds every reply to `answer_format`
NO_TOOL = "none"
BOUND_PROTOCOL = """\
Tools: you act in the workspace only through the tools listed below. Every \
reply is one JSON object:
{"tool": "<tool name>", "arguments": {<arguments matching the tool's parameters>}, "answer": ""}
Use one tool per reply. The next message will give you the tool's result. Never \
claim a result you did not receive. When you are finished, or need no tool, reply:
{"tool": "none", "arguments": {}, "answer": "<your answer to the user>"}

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


def answer_format(specs: list[ToolSpec]) -> ResponseFormat:
    """Holds the model to one well-formed call or answer. The arguments stay
    open: each tool has its own schema, checked in `parse` and by the agent."""
    return ResponseFormat(
        type="json_schema",
        name="lycosa_step",
        strict=False,
        json_schema={
            "type": "object",
            "properties": {
                "tool": {"type": "string", "enum": [*(s.name for s in specs), NO_TOOL]},
                "arguments": {"type": "object"},
                "answer": {"type": "string"},
            },
            "required": ["tool", "arguments", "answer"],
            "additionalProperties": False,
        },
    )


def system_prompt(base: str, specs: list[ToolSpec], *, bound: bool = False) -> str:
    lines = [base, "", BOUND_PROTOCOL if bound else PROTOCOL]
    for spec in specs:
        schema = json.dumps(spec.parameters, separators=(",", ":"), ensure_ascii=False)
        lines.append(f"- {spec.name}: {spec.description}".rstrip())
        lines.append(f"  parameters: {schema[:MAX_SCHEMA_CHARS]}")
    return "\n".join(lines)


def repair_message(reason: str, *, bound: bool = False) -> Message:
    finish = (
        f'or {{"tool": "{NO_TOOL}", "arguments": {{}}, "answer": "..."}} to finish.'
        if bound
        else "or plain text with no JSON to finish."
    )
    return Message(
        role=Role.USER,
        content=(
            f"Your last reply was not a valid tool call: {reason}. Nothing was run. "
            'Reply with ONLY one JSON object {"tool": "<tool name>", "arguments": {...}} '
            f"to use a tool, {finish}"
        ),
    )


def parse(text: str, specs: dict[str, ToolSpec], *, bound: bool = False) -> Parsed:
    stripped = (text or "").strip()
    if not stripped:
        return Invalid("the reply was empty")
    if bound and (answer := _bound_answer(stripped)) is not None:
        if isinstance(answer, str):
            return Final(answer) if answer.strip() else Invalid('"answer" is empty')
        stripped = json.dumps(answer)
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
    call.arguments = fit(own_arguments(name, arguments, spec.parameters), spec.parameters)
    problem = schema_error(spec.parameters, call.arguments, "arguments")
    if problem:
        return Invalid(f"{name}: {problem}")
    return Call(call)


def spoken_call(text: str, specs: dict[str, ToolSpec]) -> ToolCall | None:
    """A call that a model with native tools wrote as its answer instead, which
    small local models do. Only when the whole answer is that one JSON object, it
    names a tool of this session and its arguments fit; the user is asked as for
    any other call."""
    stripped = text.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    try:
        data = json.loads(stripped)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("type") == "function" and isinstance(data.get("function"), dict):
        data = data["function"]
    name = data.get("name") or data.get("tool")
    arguments = data.get("parameters", data.get("arguments"))
    rest = set(data) - {"type", "id", "name", "tool", "parameters", "arguments"}
    spec = specs.get(name) if isinstance(name, str) else None
    if spec is None or rest or not isinstance(arguments, dict):
        return None
    arguments = fit(own_arguments(spec.name, arguments, spec.parameters), spec.parameters)
    if schema_error(spec.parameters, arguments, "arguments"):
        return None
    return ToolCall(id=f"sc-{uuid.uuid4().hex[:24]}", name=name, arguments=arguments)


def _bound_answer(text: str) -> str | dict[str, Any] | None:
    """The answer, or the call without its empty "answer", of a reply bound to
    `answer_format`; None when it isn't one, which `parse` judges as usual."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("answer", ""), str):
        return None
    if data.get("tool") == NO_TOOL:
        return str(data.get("answer", ""))
    return {k: v for k, v in data.items() if k != "answer"}


# --- calls whose meaning is plain, but that aren't quite right --------------------


def own_arguments(name: str, arguments: dict[str, Any], schema: Any) -> dict[str, Any]:
    """The arguments without a second copy of the call around or among them:
    `{"tool": "create_file", "arguments": {"tool": "create_file", "path": ...}}`.
    Only where the tool would refuse the extra key anyway, and never when the
    copy names another tool: then nobody knows which one was meant."""
    if not isinstance(schema, dict) or schema.get("additionalProperties") is not False:
        return arguments
    declared = schema.get("properties") or {}

    def says_nothing_new(key: str, value: Any) -> bool:
        if key in declared:
            return False
        return (key in ("tool", "name") and value == name) or (key == "answer" and value == "")

    left = {k: v for k, v in arguments.items() if not says_nothing_new(k, v)}
    inner = left.get("arguments")
    if set(left) == {"arguments"} and "arguments" not in declared and isinstance(inner, dict):
        return inner
    return left


def _fitted(value: Any, kind: str) -> Any:
    """The value as that type when it can only mean one thing, else unchanged. A
    number for a text isn't one of them: 1.10 has already lost its zero."""
    if isinstance(value, float) and kind == "integer" and value.is_integer():
        return int(value)
    if not isinstance(value, str):
        return value
    text = value.strip()
    if kind == "boolean":
        return {"true": True, "false": False}.get(text.lower(), value)
    if kind == "integer":
        return int(text) if re.fullmatch(r"-?\d{1,15}", text, re.A) else value
    if kind == "number":
        return float(text) if re.fullmatch(r"-?\d{1,15}(\.\d{1,15})?", text, re.A) else value
    if kind in ("object", "array"):
        try:
            read = json.loads(text)
        except ValueError:
            return value
        return read if _is_type(read, kind) else value
    return value


def _into_the_list(arguments: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """`{"path": "a.txt", "edits": [{"old_text": …}]}`: the file named once beside
    its edits, or a single edit without the list around it. Only for a tool that
    takes one list of objects and nothing else, and would refuse the call."""
    properties = schema["properties"]
    if len(properties) != 1 or schema.get("additionalProperties") is not False:
        return arguments
    name, spec = next(iter(properties.items()))
    item = spec.get("items") if isinstance(spec, dict) else None
    if not isinstance(item, dict) or not isinstance(item.get("properties"), dict):
        return arguments
    beside = {k: v for k, v in arguments.items() if k != name}
    if name not in arguments:
        whole = set(item.get("required") or []) <= set(beside) <= set(item["properties"])
        return {name: [beside]} if beside and whole else arguments
    listed = _fitted(arguments[name], "array")
    if set(beside) != {"path"} or "path" not in item["properties"]:
        return arguments
    if not isinstance(listed, list) or not all(isinstance(one, dict) for one in listed):
        return arguments
    return {name: [{**beside, **one} for one in listed]}


def fit(arguments: dict[str, Any], schema: Any) -> dict[str, Any]:
    """Small models write `"false"` for false, or name an optional argument and
    leave it empty. Such a call was refused although its meaning is plain. This
    runs before the user is asked, so they approve exactly what will run."""
    properties = (schema or {}).get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return arguments
    arguments = _into_the_list(arguments, schema)
    required = set(schema.get("required") or [])
    out: dict[str, Any] = {}
    for name, value in arguments.items():
        kind = (properties.get(name) or {}).get("type")
        if not isinstance(kind, str):
            out[name] = value
            continue
        empty = value is None or (kind != "string" and value == "")
        if empty and name not in required and kind != "null":
            continue
        value = _fitted(value, kind)
        items = properties[name].get("items")
        if kind == "array" and isinstance(value, list) and isinstance(items, dict):
            value = [fit(item, items) if isinstance(item, dict) else item for item in value]
        out[name] = value
    return out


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
                takes = ", ".join(properties)[:200] or "nothing"
                return f"{where}.{key} is not a parameter of this tool, which takes: {takes}"
    return None


# --- the transcript a prompt-JSON model sees ------------------------------------


def call_json(call: ToolCall) -> str:
    return json.dumps({"tool": call.name, "arguments": call.arguments}, ensure_ascii=False)


def render(messages: list[Message]) -> list[Message]:
    """Turn the canonical transcript (assistant tool_calls + tool messages) into
    plain user/assistant text, since these models (and the Claude plan
    adapter) take no tool roles. Consecutive same-role messages are merged. A
    picture stays where it was, right behind the text of its tool (ADR-080)."""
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
        last = out[-1] if out and out[-1].role == role else None
        if last is not None and len(last.text()) + len(text) + 2 <= MAX_TEXT_CHARS:
            before, text = _parts(last), f"\n\n{text}"
            if len(before) == 1:
                before, text = [], f"{last.text()}{text}"
        else:
            last, before = None, []
        pictures = message.images()
        content: str | list[ContentPart] = text
        if before or pictures:
            content = [*before, TextPart(text=text), *pictures]
        if last is None:
            out.append(Message(role=role, content=content))
        else:
            out[-1] = Message(role=role, content=content)
    return out


def _parts(message: Message) -> list[ContentPart]:
    if isinstance(message.content, str):
        return [TextPart(text=message.content)]
    return list(message.content)
