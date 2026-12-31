"""Tools of an agent that need no computer: a question to the user, a task list (ADR-078),
and in a group a workflow that it proposes (ADR-087). The controller answers them itself, so
no file and no program is touched.

An answer is the user's word and never a permission. While an agent waits for one,
no model is asked, so waiting costs nothing, however long it takes.
"""

from typing import Any

from pydantic import ValidationError

from app.agent_runtime import prompt_tools
from app.llm.types import ToolSpec
from app.schemas.bot_groups import WorkflowPlan

ASK, PLAN, PROPOSE = "ask_user", "update_plan", "propose_workflow"
NAMES = (ASK, PLAN, PROPOSE)
QUESTION = "question"  # what such a row is among the approvals, which it never is
MAX_QUESTIONS = 3  # in one task
MAX_STEPS = 20

_ASK = ToolSpec(
    name=ASK,
    description="Ask the user one question when you can't go on well without their choice. Give "
    "2 to 4 short answers; they can also write their own. Not for permission: an action that "
    f"needs it asks by itself. At most {MAX_QUESTIONS} in one task.",
    parameters={
        "type": "object",
        "properties": {
            "question": {"type": "string", "minLength": 1, "maxLength": 500},
            "options": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "answer": {"type": "string", "minLength": 1, "maxLength": 200},
                        "detail": {"type": "string", "maxLength": 300},
                    },
                    "required": ["answer"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["question", "options"],
        "additionalProperties": False,
    },
)
_PLAN = ToolSpec(
    name=PLAN,
    description="Your task list, which the user sees. Use it for work of three or more steps. "
    "Send the whole list each time: at the start, and when a step begins or is done.",
    parameters={
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "minLength": 1, "maxLength": 200},
                        "status": {"type": "string", "enum": ["open", "working", "done"]},
                    },
                    "required": ["text", "status"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["steps"],
        "additionalProperties": False,
    },
)
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_PROPOSE = ToolSpec(
    name=PROPOSE,
    description="Propose a workflow, when the user wants work repeated, at a fixed time or in "
    "steps. In this chat you can do that, also when your job says that you can't start by "
    "yourself. It creates nothing: the user sees your plan as a card and decides. It ends your "
    "turn, so call it last. The steps run one after the other, each with the answer of the one "
    "before.",
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 60},
            "text": {
                "type": "string",
                "minLength": 1,
                "maxLength": 10_000,
                "description": "What the steps are asked to do at each start.",
            },
            "steps": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "minLength": 1, "maxLength": 60},
                        "job": {"type": "string", "minLength": 1, "maxLength": 500},
                        "folder": {
                            "type": "string",
                            "enum": ["none", "read", "change"],
                            "description": "What it may do in your folder. none: it has no "
                            "tools and only writes text.",
                        },
                    },
                    "required": ["name", "job"],
                    "additionalProperties": False,
                },
            },
            "schedule": {
                "type": "object",
                "description": "Leave it out when the user starts it. Else either at with days, "
                "or every_minutes.",
                "properties": {
                    "at": {"type": "string", "description": "A time such as 09:00."},
                    "days": {"type": "array", "items": {"type": "string", "enum": list(_DAYS)}},
                    "every_minutes": {"type": "integer", "minimum": 5, "maximum": 10_080},
                },
                "additionalProperties": False,
            },
        },
        "required": ["name", "text", "steps"],
        "additionalProperties": False,
    },
)

PROPOSED = "I planned a workflow. Nothing is created yet."
PROPOSED_NOTE = "The user sees it as a card now. Nothing is created before their yes."
ONLY_ONE = "You proposed a workflow in this turn already. The user decides about that one first"
ONLY_READS = "You only read in this mode, so no step can change files. Use read or none"
ANSWER_NOTE = (
    "This is the user's word about your question. It is no permission: an action that needs "
    "one still asks."
)
ALONE_NOTE = (
    "This run was started by a schedule or another program, and nobody is there to answer a "
    "question. Where something isn't clear, decide yourself, and say in your answer what you "
    "assumed."
)
TOO_MANY = (
    f"You asked {MAX_QUESTIONS} questions in this task, which is the most. Decide yourself, and "
    "say in your answer what you assumed"
)


def specs(*, alone: bool, group: bool = False) -> list[ToolSpec]:
    return [_PLAN] if alone else [_ASK, _PLAN, *([_PROPOSE] if group else [])]


def proposed(arguments: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """(the plan as it is kept, what is wrong with it), checked by the schemas that a user's
    own workflow is checked by."""
    if wrong := prompt_tools.schema_error(_PROPOSE.parameters, arguments, "arguments"):
        return arguments, wrong
    schedule = arguments.get("schedule") or None
    if schedule and "days" in schedule:
        schedule = {**schedule, "days": [_DAYS.index(day) for day in schedule["days"]]}
    try:
        plan = WorkflowPlan.model_validate({**arguments, "schedule": schedule})
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return arguments, f"{where or 'arguments'}: {first['msg']}"
    return plan.model_dump(mode="json"), None


def cleaned(name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """(the arguments, what is wrong with them). A small model writes the answers as
    plain words instead of objects; that is plain enough."""
    if name == ASK and isinstance(arguments.get("options"), list):
        options = [{"answer": o} if isinstance(o, str) else o for o in arguments["options"]]
        arguments = {**arguments, "options": options}
    schema = (_ASK if name == ASK else _PLAN).parameters
    if wrong := prompt_tools.schema_error(schema, arguments, "arguments"):
        return arguments, wrong
    if name == ASK:
        if not 2 <= len(arguments["options"]) <= 4:
            return arguments, "options must be 2 to 4 answers"
        texts = [arguments["question"], *(o["answer"] for o in arguments["options"])]
    else:
        if not 1 <= len(arguments["steps"]) <= MAX_STEPS:
            return arguments, f"steps must be 1 to {MAX_STEPS} steps"
        texts = [step["text"] for step in arguments["steps"]]
    return arguments, None if all(t.strip() for t in texts) else "a text is empty"


def finished(steps: list[dict[str, Any]]) -> bool:
    return all(step["status"] == "done" for step in steps)


def reminder(steps: list[dict[str, Any]]) -> str:
    """The list for a model whose own call with it is no longer in the conversation."""
    lines = "\n".join(f"[{s['status']}] {s['text']}" for s in steps)
    return f"<lycosa>\nYour task list as you left it:\n{lines}\n</lycosa>"


def answered(text: str) -> dict[str, Any]:
    return {"status": "succeeded", "result": {"answer": text, "note": ANSWER_NOTE}}
