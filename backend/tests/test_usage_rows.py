"""Every request to a model leaves one row, or the Usage page is wrong (ADR-079).
Three kinds left none until 0.10.1 (F-53): a plain answer of a model on the user's
own computer, a request that was stopped, and one of an agent that failed."""

import asyncio
import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime
from app.models import LLMUsage
from tests.conftest import make_node
from tests.llm_helpers import make_account, openai_completion
from tests.test_agent_sessions import AGENT, new_session, say, setup, state  # noqa: F401
from tests.test_agent_workflows import OPENAI_CHAT, make_board, until
from tests.test_llm_routing_chat_api import tokens  # noqa: F401
from tests.test_stop_answer import Slow, asked, stop_url

OLLAMA_CHAT = "http://llm.lan:11434/api/chat"


@pytest.fixture
def rows(sessionmaker_):
    async def read() -> list[LLMUsage]:
        async with sessionmaker_() as db:
            return list(await db.scalars(select(LLMUsage).order_by(LLMUsage.created_at)))

    return read


async def local_session(client, db_session, users):
    node = await make_node(db_session, "box", role="ai_compute", models=["tiny"])
    board = await make_board(client, db_session, users)
    settings = {"provider": "ollama", "model": "tiny"}
    return board, await board.add("a", settings=settings, node_id=str(node.id))


async def test_a_plain_answer_of_a_local_model_is_counted(client, db_session, users, rows):
    board, session = await local_session(client, db_session, users)
    counts = {"prompt_tokens": 30, "completion_tokens": 12}
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.post("http://box:8010/execute").mock(
            return_value=httpx.Response(
                200, json={"status": "succeeded", "output": "Hello.", "usage": counts}
            )
        )
        answer = await (await asked(client, board, session))
    assert answer.json()["status"] == "succeeded", answer.text
    [row] = await rows()
    assert (row.provider, row.model, row.status) == ("ollama", "tiny", "succeeded")
    assert (row.prompt_tokens, row.completion_tokens, row.total_tokens) == (30, 12, 42)
    assert row.user_id is not None and row.account_id is None and not row.tokens_estimated
    assert row.estimated_cost is None and row.list_cost is None


async def test_its_missing_counts_are_estimates(client, db_session, users, rows):
    board, session = await local_session(client, db_session, users)
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.post("http://box:8010/execute").mock(
            return_value=httpx.Response(200, json={"status": "succeeded", "output": "Hello."})
        )
        await (await asked(client, board, session))
    [row] = await rows()
    assert row.tokens_estimated and row.total_tokens > 0


async def test_a_local_model_that_fails_is_counted_as_failed(client, db_session, users, rows):
    board, session = await local_session(client, db_session, users)
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.post("http://box:8010/execute").mock(
            return_value=httpx.Response(200, json={"status": "failed", "error": "out of memory"})
        )
        await (await asked(client, board, session))
    [row] = await rows()
    assert (row.provider, row.status, row.total_tokens) == ("ollama", "failed", None)


async def test_a_stopped_plain_answer_is_counted_without_tokens(client, db_session, users, rows):
    board = await make_board(client, db_session, users)
    session, model = await board.add("a"), Slow()
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=model)
        waiting = await asked(client, board, session)
        await until(lambda: model.calls)
        await client.post(stop_url(session), headers=board.headers)
        await asyncio.wait_for(waiting, 5)
    [row] = await rows()
    assert (row.provider, row.status, row.total_tokens) == ("openai", "stopped", None)
    assert row.user_id is not None and row.account_id is not None


async def test_a_stopped_local_answer_is_counted_without_tokens(client, db_session, users, rows):
    board, session = await local_session(client, db_session, users)
    model = Slow()
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:

        async def execute(request):
            model.calls.append(request)
            await model.go_on.wait()

        mock.post("http://box:8010/execute").mock(side_effect=execute)
        waiting = await asked(client, board, session)
        await until(lambda: model.calls)
        await client.post(stop_url(session), headers=board.headers)
        await asyncio.wait_for(waiting, 5)
    [row] = await rows()
    assert (row.provider, row.model, row.status) == ("ollama", "tiny", "stopped")


async def test_a_stopped_step_of_an_agent_is_counted(client, setup, rows):  # noqa: F811
    asked_model, go_on = asyncio.Event(), asyncio.Event()

    async def think(request):
        asked_model.set()
        await go_on.wait()

    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        mock.post(OLLAMA_CHAT).mock(side_effect=think)
        sent = await client.post(
            f"/api/v1/cli/sessions/{setup.cli[sid]}/agent/messages",
            headers=setup.headers,
            json={"prompt": "summarize everything"},
        )
        assert sent.status_code == 202
        await asyncio.wait_for(asked_model.wait(), 5)
        stopped = await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        await runtime.wait(uuid.UUID(sid))
    assert stopped.status_code == 200, stopped.text
    session, _ = await state(client, setup, sid)
    assert session["status"] == "stopped"
    [row] = await rows()
    assert (row.provider, row.purpose, row.status) == ("ollama", "agent", "stopped")
    assert row.account_id == setup.account.id and row.total_tokens is None


async def test_a_failed_step_of_an_agent_is_counted(client, setup, rows):  # noqa: F811
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        mock.post(OLLAMA_CHAT).mock(return_value=httpx.Response(404, json={"error": "no model"}))
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert session["status"] == "failed", session
    [row] = await rows()
    assert (row.provider, row.purpose, row.status) == ("ollama", "agent", "failed")
    assert row.error_code


@respx.mock
async def test_what_the_provider_says_beside_the_counts_is_kept(
    client,
    tokens,  # noqa: F811
    users,
    db_session,
    rows,
):
    account = await make_account(db_session, "openai", owner=users["operator"].id)
    answer = openai_completion()
    answer["usage"] = {
        "prompt_tokens": 1_000_000,
        "completion_tokens": 100_000,
        "total_tokens": 1_100_000,
        "prompt_tokens_details": {"cached_tokens": 600_000},
        "completion_tokens_details": {"reasoning_tokens": 70_000},
    }
    respx.post(OPENAI_CHAT).mock(return_value=httpx.Response(200, json=answer))
    body = {"account_id": str(account.id), "model": "gpt-6-luna", "prompt": "x"}
    sent = await client.post("/api/v1/llm/test", headers=tokens["operator"], json=body)
    [row] = await rows()
    assert (row.cached_tokens, row.reasoning_tokens) == (600_000, 70_000)
    # over 272,000 tokens: 0.4 x $0.20 + 0.6 x $0.02 + 0.1 x $0.75
    assert float(row.list_cost) == pytest.approx(0.167)
    # and it is no bill: nothing that limits an agent or shows a cost sees it
    assert row.estimated_cost is None and sent.json()["estimated_cost"] is None
