"""Token counts that a local program doesn't give (ADR-066): estimated from the
text, marked everywhere, never a cost, and never for a cloud account."""

import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime
from app.api.v1.cli import _tokens
from app.llm import gateway, routing, usage
from app.llm import token_estimate as estimate
from app.llm.accounts import Actor
from app.llm.types import (
    FinishReason,
    LLMRequest,
    LLMResponse,
    Message,
    StreamEventType,
    TokenTotals,
    ToolCall,
    ToolSpec,
    Usage,
)
from app.models import LLMUsage, Task, TaskStatus
from app.models.agent_session import AgentSession
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node
from tests.llm_helpers import make_account, openai_completion

OLLAMA = "http://localhost:11434/api/chat"
JAN = "http://localhost:1337/v1/chat/completions"
OPENAI = "https://api.openai.com/v1/chat/completions"

# the fewest and the most tokens that Llama 3, Qwen 2.5, Gemma 3 and DeepSeek V3
# make of each text, counted with their own tokenizers on 2026-12-24
REAL = {
    "English": (
        "The controller sends each task to a computer that can run it. When a model answers, "
        "the page shows how many tokens it used and where it ran.",
        (31, 31),
    ),
    "Arabic": (
        "يرسل المتحكم كل مهمة إلى جهاز يستطيع تشغيلها. وعندما يجيب النموذج، تعرض الصفحة عدد "
        "الرموز التي استخدمها ومكان تشغيله.",
        (36, 47),
    ),
    "Chinese": (
        "控制器把每个任务发送到能够运行它的电脑。模型回答后，页面会显示它用了多少个令牌以及在哪里运行。",
        (26, 33),
    ),
    "German": (
        "Der Controller schickt jede Aufgabe an einen Computer, der sie ausführen kann. Die Seite "
        "zeigt danach, wie viele Tokens das Modell gebraucht hat.",
        (30, 36),
    ),
    "Python": (
        "def total(prices: list[float], rate: float = 0.15) -> float:\n"
        "    subtotal = sum(prices)\n    return round(subtotal * (1 + rate), 2)\n",
        (41, 48),
    ),
    "JSON": (
        '{"name": "create_file", "arguments": {"path": "index.html", "content": "<h1>Shop</h1>", '
        '"overwrite": false}}',
        (32, 36),
    ),
}


@pytest.mark.parametrize("name", REAL)
def test_an_estimate_is_near_what_real_tokenizers_count(name):
    text, (fewest, most) = REAL[name]
    assert fewest * 0.8 <= estimate.estimate_tokens(text) <= most * 1.2


def test_no_text_has_no_tokens_and_any_text_has_some():
    assert estimate.estimate_tokens("") == 0
    assert estimate.estimate_tokens("ok") == 1
    assert estimate.estimate_tokens("🙂🙂🙂") >= 3
    assert estimate.estimate_tokens(" \n ") == 1


def filled(prompt=20, answer=8, **reported):
    return estimate.fill(Usage(**reported), lambda: prompt, lambda: answer)


def test_a_reported_count_is_kept_and_only_the_other_is_estimated():
    whole = filled(prompt_tokens=5, completion_tokens=3)
    assert whole.counts() == {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
    for part in ({"prompt_tokens": 5}, {"completion_tokens": 3}):
        half = filled(**part)
        assert half.estimated and part.items() <= half.counts().items()
        assert half.total_tokens == half.prompt_tokens + half.completion_tokens
    assert filled().counts() == {
        "prompt_tokens": 20,
        "completion_tokens": 8,
        "total_tokens": 28,
        "estimated": True,
    }


def test_a_total_gives_the_missing_part_exactly():
    exact = filled(prompt_tokens=5, total_tokens=9)
    assert (exact.completion_tokens, exact.estimated) == (4, False)
    only = filled(total_tokens=9)
    assert (only.prompt_tokens, only.completion_tokens, only.total_tokens) == (None, None, 9)
    assert not only.estimated


def test_zero_from_a_server_that_counts_nothing_is_no_count():
    assert filled(prompt_tokens=0, completion_tokens=0, total_tokens=0).total_tokens == 28
    # an answer can be empty; then 0 is right
    assert filled(answer=0, prompt_tokens=5, completion_tokens=0).counts() == {
        "prompt_tokens": 5,
        "completion_tokens": 0,
        "total_tokens": 5,
    }


def test_tools_calls_and_thinking_count_and_a_picture_cannot_be_guessed():
    ask = LLMRequest(model="m", messages=[Message(role="user", content="hello there")])
    tool = ToolSpec(name="create_file", description="Write a file in the project")
    assert estimate.of_request(ask.model_copy(update={"tools": [tool]})) > estimate.of_request(ask)
    call = ToolCall(id="1", name="create_file", arguments={"path": "a.txt", "content": "hi"})
    assert estimate.of_answer("done", calls=[call]) > estimate.of_answer("done")
    assert estimate.of_answer("I think so", "done") > estimate.of_answer(None, "done")

    picture = {"type": "image", "media_type": "image/png", "data": "aGk="}
    seen = LLMRequest(model="m", messages=[Message(role="user", content=[picture])])
    answer = LLMResponse(content="a cat", finish_reason=FinishReason.STOP, provider="p", model="m")
    counts = estimate.for_response(seen, answer)
    assert counts.prompt_tokens is None and counts.total_tokens is None
    assert counts.completion_tokens and counts.estimated


# --- the gateway ------------------------------------------------------------------


@pytest.fixture
def ctx(users):
    return gateway.CallContext(actor=Actor(role="operator", user_id=users["operator"].id))


def ask(**extra) -> LLMRequest:
    return LLMRequest(model="m", messages=[Message(role="user", content="say hello")], **extra)


def without_counts(answer="hello to you"):
    reply = openai_completion(answer)
    del reply["usage"]
    return reply


async def kept(db_session) -> LLMUsage:
    db_session.expire_all()
    return (await db_session.scalars(select(LLMUsage))).one()


@respx.mock
async def test_a_local_answer_without_counts_is_estimated_and_never_costs(
    db_session, ctx, monkeypatch
):
    monkeypatch.setattr(
        usage, "pricing_table", lambda: {"currency": "USD", "models": {"jan:m": (5.0, 5.0)}}
    )
    jan = await make_account(db_session, "jan", is_local=True)
    respx.post(JAN).mock(return_value=httpx.Response(200, json=without_counts()))
    result = await gateway.generate(db_session, ctx, ask(), [routing.Target(jan, "m")])
    assert result.response.usage.estimated and result.response.usage.total_tokens > 0
    assert result.estimated_cost is None and result.cost_source is None
    row = await kept(db_session)
    assert row.tokens_estimated and row.total_tokens == result.response.usage.total_tokens
    assert row.estimated_cost is None


@respx.mock
async def test_real_counts_of_a_local_answer_stay_as_they_are(db_session, ctx):
    jan = await make_account(db_session, "jan", is_local=True)
    respx.post(JAN).mock(return_value=httpx.Response(200, json=openai_completion()))
    result = await gateway.generate(db_session, ctx, ask(), [routing.Target(jan, "m")])
    assert result.response.usage.counts() == {
        "prompt_tokens": 3,
        "completion_tokens": 2,
        "total_tokens": 5,
    }
    assert (await kept(db_session)).tokens_estimated is False


@respx.mock
async def test_a_cloud_answer_without_counts_stays_without(db_session, ctx):
    cloud = await make_account(db_session, "openai")
    respx.post(OPENAI).mock(return_value=httpx.Response(200, json=without_counts()))
    result = await gateway.generate(db_session, ctx, ask(), [routing.Target(cloud, "m")])
    assert result.response.usage.counts() == {}
    row = await kept(db_session)
    assert row.total_tokens is None and row.tokens_estimated is False


def sse(*chunks: str) -> httpx.Response:
    body = "".join(f"data: {c}\n\n" for c in (*chunks, "[DONE]"))
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


HELLO = '{"choices":[{"index":0,"delta":{"content":"hello to you"},"finish_reason":null}]}'
STOP = '{"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}'


@respx.mock
async def test_a_streamed_local_answer_ends_with_its_estimate(db_session, ctx):
    jan = await make_account(db_session, "jan", is_local=True)
    respx.post(JAN).mock(return_value=sse(HELLO, STOP))
    events = [e async for e in gateway.stream(db_session, ctx, ask(), [routing.Target(jan, "m")])]
    assert [e.type for e in events] == [
        StreamEventType.START,
        StreamEventType.TEXT,
        StreamEventType.USAGE,
        StreamEventType.FINISH,
    ]
    assert events[2].usage.estimated and events[2].usage.total_tokens > 0
    row = await kept(db_session)
    assert row.tokens_estimated and row.total_tokens == events[2].usage.total_tokens


@respx.mock
async def test_ollama_streams_one_count_and_the_other_is_estimated(db_session, ctx):
    """Older versions left the prompt's count out when they had it in memory."""
    local = await make_account(db_session, "ollama", key=None, is_local=True)
    lines = (
        '{"message":{"content":"hello"},"done":false}\n'
        '{"message":{"content":""},"done":true,"done_reason":"stop","eval_count":2}\n'
    )
    respx.post(OLLAMA).mock(return_value=httpx.Response(200, text=lines))
    targets = [routing.Target(local, "m")]
    events = [e async for e in gateway.stream(db_session, ctx, ask(), targets)]
    (counts,) = [e.usage for e in events if e.type == StreamEventType.USAGE]
    assert counts.completion_tokens == 2 and counts.prompt_tokens > 0 and counts.estimated


# --- tasks on a computer's own program --------------------------------------------


@respx.mock(assert_all_mocked=False)
async def test_a_model_that_answers_elsewhere_is_not_estimated(
    respx_mock, client, db_session, users
):
    headers = bearer(await login(client, ADMIN_EMAIL))
    node = await make_node(db_session, "box", role="hybrid")
    model = {"name": "big:cloud", "remote": True}
    node.hardware_profile = {
        **(node.hardware_profile or {}),
        "runtimes": [{"name": "ollama", "models": ["big:cloud"], "details": [model]}],
    }
    await db_session.commit()
    respx_mock.post("http://box:8010/execute").mock(
        return_value=httpx.Response(200, json={"status": "succeeded", "output": "hello"})
    )
    task = await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"prompt": "hi", "provider": "ollama", "node_id": str(node.id), "model": "big:cloud"},
    )
    assert task.json()["status"] == "succeeded", task.text
    assert "usage" not in task.json()["result"]


# --- a whole session --------------------------------------------------------------


def turn(status=TaskStatus.SUCCEEDED, model="m", **counts) -> Task:
    result = {"output": "x", "model": model, **({"usage": counts} if counts else {})}
    return Task(id=uuid.uuid4(), status=status, result=result)


def test_a_sessions_total_says_what_is_missing_from_it():
    counted = turn(prompt_tokens=10, completion_tokens=5, total_tokens=15)
    guessed = turn(prompt_tokens=4, completion_tokens=2, total_tokens=6, estimated=True)
    assert _tokens([], None) is None
    assert _tokens([counted], None).model_dump() == {
        "prompt": 10,
        "completion": 5,
        "total": 15,
        "estimated": False,
        "uncounted_turns": 0,
    }
    # a failed turn, and one no model answered, are not missing counts
    others = [turn(TaskStatus.FAILED), turn(model=None), Task(status=TaskStatus.RUNNING)]
    whole = _tokens([counted, guessed, turn(), *others], None)
    assert (whole.total, whole.estimated, whole.uncounted_turns) == (21, True, 1)


def test_a_session_adds_its_plain_turns_and_its_agents():
    agent = AgentSession(state={"usage": {"prompt": 100, "completion": 20, "total": 120}})
    whole = _tokens([turn(prompt_tokens=1, completion_tokens=1, total_tokens=2)], agent)
    assert (whole.prompt, whole.completion, whole.total) == (101, 21, 122)


class _Result:
    estimated_cost = None

    def __init__(self, **counts):
        self.response = LLMResponse(
            finish_reason=FinishReason.STOP, provider="p", model="m", usage=Usage(**counts)
        )


def test_an_estimate_is_shown_but_never_stops_a_turn():
    session = AgentSession(state={})
    known = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    runtime._count_usage(session, _Result(**known))
    runtime._count_usage(session, _Result(**known, estimated=True))
    assert session.state["turn_tokens"] == 15
    totals = TokenTotals.model_validate(session.state["usage"])
    assert (totals.total, totals.estimated, totals.uncounted_turns) == (30, True, 0)
    # two calls of one turn without a count are one turn
    runtime._count_usage(session, _Result())
    runtime._count_usage(session, _Result())
    assert session.state["usage"]["uncounted_turns"] == 1
    assert session.state["usage"]["total"] == 30
