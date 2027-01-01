"""What the model thought, and what an answer cost, beside each answer (ADR-088)."""

import uuid

import pytest

from app.agent_runtime import runtime
from app.llm import spent
from app.llm.types import Usage
from tests.test_attachments import chat_of
from tests.test_bot_groups import computer, lab, models, reply  # noqa: F401 — fixtures


def thinking(answer, text, **usage):
    return answer.model_copy(update={"reasoning": text, "usage": Usage(**usage)})


async def test_a_plain_answer_keeps_both(lab, models):  # noqa: F811
    await lab.bot("Chat")
    chat = await chat_of(lab, "Chat")
    models.replies["Chat"] = [
        thinking(reply("4"), " 2 and 2 ", prompt_tokens=10, completion_tokens=3)
    ]
    result = (await lab.call("POST", f"{chat}/tasks", 201, prompt="2+2"))["result"]
    assert result["thinking"]["text"] == "2 and 2" and result["thinking"]["seconds"] >= 0
    assert result["spent"] == {
        "model": "m",
        "prompt_tokens": 10,
        "completion_tokens": 3,
        "estimated": False,
        "kind": "local",  # its own computer: no bill, and no $0.00
        "cost": None,
    }
    # a model gets none of it again
    await lab.call("POST", f"{chat}/tasks", 201, prompt="And 3+3?")
    assert "2 and 2" not in models.seen("Chat")


async def test_an_agent_shows_each_thought_and_the_sum_of_its_steps(lab, models):  # noqa: F811
    await lab.bot("Files", mode="agent")
    chat = await chat_of(lab, "Files")
    read = reply("I look.", [("c1", "read_file", {"path": "a.txt"})])
    models.replies["Files"] = [
        thinking(read, "First the file.", prompt_tokens=10_000, completion_tokens=10),
        thinking(reply("It is empty."), None, prompt_tokens=15_000, completion_tokens=5),
    ]
    session = await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Read a.txt")
    agent = uuid.UUID(session["agent"]["session_id"])
    await runtime.wait(agent)
    events = await lab.call("GET", f"/api/v1/agent/sessions/{agent}/events")
    kinds = [e["kind"] for e in events]
    assert kinds == ["user", "thinking", "assistant", "tool_call", "tool_result"] + [
        "assistant",
        "finish",
    ]
    assert events[1]["payload"]["text"] == "First the file."
    assert "spent" not in events[2]["payload"]  # the turn goes on
    used = events[-2]["payload"]["spent"]
    assert (used["prompt_tokens"], used["completion_tokens"], used["kind"]) == (25_000, 15, "local")
    assert "First the file." not in models.seen("Files")
    # the next turn counts for itself
    models.replies["Files"] = [
        thinking(reply("Yes."), None, prompt_tokens=7_000, completion_tokens=1)
    ]
    await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Sure?")
    await runtime.wait(agent)
    events = await lab.call("GET", f"/api/v1/agent/sessions/{agent}/events")
    assert events[-2]["payload"]["spent"]["prompt_tokens"] == 7_000


async def test_a_very_long_thought_is_shortened_and_says_so(lab, models):  # noqa: F811
    await lab.bot("Chat")
    models.replies["Chat"] = [thinking(reply("ok"), "a" * 50_000)]
    chat = await chat_of(lab, "Chat")
    result = (await lab.call("POST", f"{chat}/tasks", 201, prompt="Hi"))["result"]
    assert result["thinking"]["text"].endswith("… (shortened)")
    assert len(result["thinking"]["text"]) < 41_000


MILLION = Usage(prompt_tokens=1_000_000, completion_tokens=0, total_tokens=1_000_000)


@pytest.mark.parametrize(
    ("provider", "model", "usage", "cost", "source", "kind", "known"),
    [
        ("openrouter", "a/b", MILLION, 0.5, "provider", "reported", True),
        ("openai", "a-model-nobody-knows", MILLION, None, None, "unknown", False),
        ("claude_subscription", "sonnet", MILLION, None, None, "plan", False),
        ("ollama", "qwen3:8b", MILLION, None, None, "local", False),
        ("ollama", "gpt-oss:120b-cloud", MILLION, None, None, "unknown", False),
        ("openai", "a-model-nobody-knows", None, None, None, "unknown", False),
    ],
)
def test_where_a_cost_comes_from(provider, model, usage, cost, source, kind, known):
    said = spent.of_answer(provider, model, usage, cost, source)
    assert said["kind"] == kind and (said["cost"] is not None) is known
    assert said["cost"] != 0


def test_one_step_that_is_not_known_makes_the_sum_unknown():
    known = spent.of_answer("openrouter", "a/b", MILLION, 0.5, "provider")
    both = spent.together(known, known)
    assert (both["cost"], both["prompt_tokens"], both["kind"]) == (1.0, 2_000_000, "reported")
    nobody = spent.of_answer("openrouter", "a/b", Usage(), None, None)
    sum_ = spent.together(known, nobody)
    assert (sum_["cost"], sum_["prompt_tokens"], sum_["kind"]) == (None, None, "unknown")
    assert spent.together(None, known) == known


def test_thinking_that_is_only_in_the_total_is_counted():
    usage = Usage(prompt_tokens=100, completion_tokens=10, total_tokens=160)
    assert spent.of_answer("gemini", "x", usage, None, None)["completion_tokens"] == 60
