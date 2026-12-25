"""Prompt-JSON parsing and transcript rendering (Sprint 17 §13): only a reply
that is exactly one valid JSON object becomes a tool call; anything else is
a final answer or a repair, never something that runs."""

import json

import pytest

from app.agent_runtime import prompt_tools as pt
from app.llm.types import Message, ToolCall, ToolSpec

CREATE = ToolSpec(
    name="create_file",
    description="Create a file.",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 100},
            "content": {"type": "string"},
            "overwrite": {"type": "boolean"},
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    },
)
EDIT = ToolSpec(
    name="edit_file",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "expected_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "max": {"type": "integer", "minimum": 1, "maximum": 5},
        },
        "required": ["path"],
    },
)
SPECS = {s.name: s for s in (CREATE, EDIT)}


def test_exact_json_object_is_a_call():
    parsed = pt.parse(
        '  {"tool": "create_file", "arguments": {"path": "a", "content": "x"}}\n', SPECS
    )
    assert isinstance(parsed, pt.Call)
    assert parsed.call.name == "create_file"
    assert parsed.call.arguments == {"path": "a", "content": "x"}
    assert parsed.call.id.startswith("pj-")


def test_plain_text_is_the_final_answer():
    parsed = pt.parse("I created a.txt with your notes.", SPECS)
    assert parsed == pt.Final("I created a.txt with your notes.")


@pytest.mark.parametrize(
    "text",
    [
        'Sure: {"tool": "create_file", "arguments": {"path": "a", "content": "x"}}',
        '```json\n{"tool": "create_file", "arguments": {"path": "a", "content": "x"}}\n```',
        '{"tool": "create_file", "arguments": {"path": "a", "content": "x"}} Done!',
        "Here is some code:\n```python\nos.remove('a')\n```",
        '{"tool": "create_file", "arguments": {"path": "a"',
        '["create_file"]',
        "",
    ],
)
def test_attempts_that_are_not_exactly_one_object_need_repair(text):
    assert isinstance(pt.parse(text, SPECS), pt.Invalid)


@pytest.mark.parametrize(
    ("payload", "needle"),
    [
        ({"tool": "create_file", "arguments": {"path": "a"}}, "content is required"),
        (
            {"tool": "create_file", "arguments": {"path": "a", "content": "x", "mode": 7}},
            "not a parameter",
        ),
        ({"tool": "create_file", "arguments": {"path": "", "content": "x"}}, "length"),
        ({"tool": "create_file", "arguments": {"path": "a", "content": 3}}, "must be string"),
        (
            {"tool": "create_file", "arguments": {"path": "a", "content": "", "overwrite": "y"}},
            "boolean",
        ),
        ({"tool": "edit_file", "arguments": {"path": "a", "expected_sha256": "zz"}}, "format"),
        ({"tool": "edit_file", "arguments": {"path": "a", "max": 9}}, "range"),
        ({"tool": "edit_file", "arguments": {"path": "a", "max": True}}, "integer"),
        ({"tool": "create_file", "arguments": [1]}, "JSON object"),
        ({"tool": "create_file", "arguments": {}, "why": "x"}, "exactly the keys"),
        ({"arguments": {}}, "exactly the keys"),
        ({"tool": "rm -rf /", "arguments": {}}, "listed tool names"),
    ],
)
def test_invalid_calls_are_refused_with_a_reason(payload, needle):
    parsed = pt.parse(json.dumps(payload), SPECS)
    assert isinstance(parsed, pt.Invalid) and needle in parsed.reason, parsed


def test_unknown_but_well_formed_tool_goes_to_the_policy_for_a_denial():
    parsed = pt.parse('{"tool": "run_shell", "arguments": {"cmd": "ls"}}', SPECS)
    assert isinstance(parsed, pt.Call) and parsed.call.name == "run_shell"


def test_system_prompt_lists_each_permitted_tool_and_its_schema():
    text = pt.system_prompt("BASE", [CREATE])
    assert text.startswith("BASE")
    assert '"tool": "<tool name>"' in text
    assert "- create_file: Create a file." in text
    assert '"required":["path","content"]' in text
    assert "edit_file" not in text


def test_render_turns_tool_roles_into_text_and_merges_turns():
    call = ToolCall(id="pj-1", name="create_file", arguments={"path": "a", "content": "x"})
    rendered = pt.render(
        [
            Message(role="user", content="make a"),
            Message(role="assistant", content="", tool_calls=[call]),
            Message(role="tool", tool_call_id="pj-1", name="create_file", content='{"ok":1}'),
            Message(role="user", content="thanks"),
            Message(role="assistant", content="Done."),
        ]
    )
    assert [m.role for m in rendered] == ["user", "assistant", "user", "assistant"]
    assert json.loads(rendered[1].text()) == {
        "tool": "create_file",
        "arguments": {"path": "a", "content": "x"},
    }
    assert rendered[2].text() == 'Result of create_file (call pj-1):\n{"ok":1}\n\nthanks'
    assert all(not m.tool_calls for m in rendered)


def test_repair_message_explains_nothing_ran():
    message = pt.repair_message("the JSON object could not be parsed")
    assert message.role == "user" and "Nothing was run" in message.text()


def test_a_bound_reply_is_a_call_or_an_answer():
    def parsed(**reply):
        return pt.parse(json.dumps(reply), SPECS, bound=True)

    call = parsed(tool="edit_file", arguments={"path": "a"}, answer="")
    assert isinstance(call, pt.Call) and call.call.arguments == {"path": "a"}
    assert parsed(tool="none", arguments={}, answer="It says hi.") == pt.Final("It says hi.")
    # what the schema can't promise is still checked, and repaired
    assert isinstance(parsed(tool="none", arguments={}, answer=" "), pt.Invalid)
    wrong = parsed(tool="edit_file", arguments={"path": 5}, answer="")
    assert isinstance(wrong, pt.Invalid) and "path" in wrong.reason
    # without the schema the same text is no call: "answer" is not part of it
    text = json.dumps({"tool": "edit_file", "arguments": {"path": "a"}, "answer": ""})
    assert isinstance(pt.parse(text, SPECS), pt.Invalid)


# --- what small local models do (Sprint 18, test 8) ---------------------------------

WRITE = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "minLength": 1},
        "content": {"type": "string"},
        "overwrite": {"type": "boolean"},
        "mode": {"type": "integer"},
        "ratio": {"type": "number"},
        "tags": {"type": "array"},
    },
    "required": ["path", "content"],
    "additionalProperties": False,
}


@pytest.mark.parametrize(
    ("sent", "meant"),
    [
        ({"overwrite": "false"}, {"overwrite": False}),
        ({"overwrite": " True "}, {"overwrite": True}),
        ({"overwrite": ""}, {}),
        ({"overwrite": None}, {}),
        ({"mode": "644"}, {"mode": 644}),
        ({"mode": 644.0}, {"mode": 644}),
        ({"ratio": "0.5"}, {"ratio": 0.5}),
        ({"tags": '["a"]'}, {"tags": ["a"]}),
        ({"content": ""}, {"content": ""}),  # an empty file is a real wish
    ],
)
def test_a_value_that_can_only_mean_one_thing_is_understood(sent, meant):
    assert pt.fit(sent, WRITE) == meant


@pytest.mark.parametrize(
    "unclear",
    [
        {"overwrite": "maybe"},
        {"overwrite": 1},
        {"mode": "6x"},
        {"tags": "a"},
        {"path": None},
        {"content": 1.1},
    ],
)
def test_a_value_that_could_mean_anything_stays_and_is_refused(unclear):
    assert pt.fit(unclear, WRITE) == unclear
    whole = {"path": "a", "content": "b", **unclear}
    assert pt.schema_error(WRITE, pt.fit(whole, WRITE), "arguments")


def test_a_call_written_as_the_answer_is_a_call_only_when_it_is_nothing_else():
    specs = {"create_file": ToolSpec(name="create_file", parameters=WRITE)}
    good = (
        '{"name": "create_file", "parameters": {"path": "a", "content": "b", "overwrite": "false"}}'
    )
    call = pt.spoken_call(good, specs)
    assert call is not None and call.name == "create_file"
    assert call.arguments == {"path": "a", "content": "b", "overwrite": False}
    inner = '{"name": "create_file", "arguments": {"path": "a", "content": "b"}}'
    wrapped = f'{{"type": "function", "function": {inner}}}'
    assert pt.spoken_call(wrapped, specs) is not None
    for text in (
        f"Here is what I would do: {good}",
        f"```json\n{good}\n```",
        good.replace("create_file", "format_disk"),
        good.replace('"path": "a", ', ""),
        '{"name": "create_file"}',
        '{"name": "create_file", "parameters": {"path": "a", "content": "b"}, "note": "example"}',
        '{"path": "a", "content": "b"}',
        "[1, 2]",
        "",
    ):
        assert pt.spoken_call(text, specs) is None, text


FILE = {"path": "a.txt", "content": "Hello"}


@pytest.mark.parametrize(
    "arguments",
    [
        # DeepSeek-R1 14B on the owner's second computer, 2026-12-24
        {"tool": "create_file", **FILE},
        {"name": "create_file", **FILE},
        {"tool": "create_file", **FILE, "answer": ""},
        {"tool": "create_file", "arguments": FILE},
        {"arguments": FILE},
    ],
)
def test_a_second_copy_of_the_call_says_nothing_new(arguments):
    sent = json.dumps({"tool": "create_file", "arguments": arguments, "answer": ""})
    parsed = pt.parse(sent, SPECS, bound=True)
    assert isinstance(parsed, pt.Call), parsed
    assert parsed.call.name == "create_file" and parsed.call.arguments == FILE
    spoken = json.dumps({"name": "create_file", "arguments": arguments})
    call = pt.spoken_call(spoken, SPECS)
    assert call is not None and call.arguments == FILE


@pytest.mark.parametrize(
    "arguments",
    [
        {"tool": "edit_file", **FILE},  # which of the two was meant?
        {"tool": "edit_file", "arguments": FILE},
        {"tool": "none", **FILE},
        {**FILE, "answer": "I made it"},
        {**FILE, "force": True},
        {"path": "a.txt", "arguments": FILE},
    ],
)
def test_a_copy_that_says_something_else_is_refused(arguments):
    parsed = pt.parse(json.dumps({"tool": "create_file", "arguments": arguments}), SPECS)
    assert isinstance(parsed, pt.Invalid), parsed
    assert "which takes: path, content, overwrite" in parsed.reason or "required" in parsed.reason


def test_a_tools_own_parameters_are_never_taken_for_a_copy():
    schema = {
        "type": "object",
        "properties": {"tool": {"type": "string"}, "arguments": {"type": "object"}},
        "additionalProperties": False,
    }
    whole = {"tool": "run", "arguments": {"a": 1}}
    assert pt.own_arguments("run", whole, schema) == whole
    assert pt.own_arguments("run", {"arguments": {"a": 1}}, schema) == {"arguments": {"a": 1}}
    # a tool that takes any key gets what the model sent
    assert pt.own_arguments("run", {"tool": "run"}, {"type": "object"}) == {"tool": "run"}
