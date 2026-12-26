"""Stop for a plain answer that is still being written (Sprint 21, F-08). A
prompt without tools runs as a task; until now only an agent could be stopped."""

import asyncio
import json
import uuid

import httpx
import respx
from sqlalchemy import select

from app.models import Task, TaskExecution
from app.services import agent_workflow, orchestrator
from tests.conftest import OPERATOR_EMAIL, bearer, login, make_node
from tests.llm_helpers import openai_completion
from tests.test_agent_workflows import (
    OPENAI_CHAT,
    flow,
    latest,
    make_board,
    run_flow,
    states,
    until,
)


class Slow:
    """A provider that answers when it is told to. `ended`: the call was dropped."""

    def __init__(self):
        self.calls, self.ended, self.go_on = [], False, asyncio.Event()

    async def __call__(self, request):
        self.calls.append(json.loads(request.content)["messages"][-1]["content"])
        try:
            await self.go_on.wait()
        except asyncio.CancelledError:
            self.ended = True
            raise
        return httpx.Response(200, json=openai_completion(f"answer {len(self.calls)}"))


def stop_url(session):
    return f"/api/v1/cli/sessions/{session['id']}/tasks/stop"


async def asked(client, board, session, prompt="count to 1000"):
    """The request that waits for the answer, as the app sends it."""
    return asyncio.create_task(
        client.post(
            f"/api/v1/cli/sessions/{session['id']}/tasks",
            headers=board.headers,
            json={"prompt": prompt},
        )
    )


async def test_stop_ends_the_answer_and_the_model_call(client, db_session, users):
    board = await make_board(client, db_session, users)
    session, model = await board.add("a"), Slow()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=model)
        waiting = await asked(client, board, session)
        await until(lambda: model.calls)
        r = await client.post(stop_url(session), headers=board.headers)
        assert r.status_code == 200, r.text
        task = r.json()["tasks"][-1]
        assert (task["status"], task["error"]) == ("failed", "Stopped.")
        assert task["result"] == {"stopped": True} and task["finished_at"]
        # the request that waited ends too, with the same task and no error
        answer = await asyncio.wait_for(waiting, 5)
        assert answer.status_code == 201, answer.text
        assert answer.json()["id"] == task["id"] and answer.json()["result"] == {"stopped": True}
        assert model.ended

        # the next prompt works, and the model hears nothing of the stopped one
        model.go_on.set()
        nxt = await (await asked(client, board, session, "hello"))
        assert nxt.json()["status"] == "succeeded", nxt.text
    assert model.calls[1] == "hello"
    assert not orchestrator._live_tasks


async def test_stop_with_nothing_to_stop_changes_nothing(client, db_session, users):
    board = await make_board(client, db_session, users)
    session = await board.add("a")
    before, _ = await board.ask(session, "hi")
    r = await client.post(stop_url(session), headers=board.headers)
    assert r.status_code == 200 and r.json()["tasks"] == [before], r.text


async def test_only_the_owner_stops_an_answer(client, db_session, users):
    board = await make_board(client, db_session, users)
    session, model = await board.add("a"), Slow()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=model)
        waiting = await asked(client, board, session)
        await until(lambda: model.calls)
        other = bearer(await login(client, OPERATOR_EMAIL))
        assert (await client.post(stop_url(session), headers=other)).status_code == 404
        assert (await client.post(stop_url(session))).status_code == 401
        model.go_on.set()
        assert (await waiting).json()["status"] == "succeeded"


async def test_an_answer_that_comes_after_the_stop_is_not_taken(client, db_session, users):
    """Another worker writes the answer, so its call can't be cancelled here."""
    board = await make_board(client, db_session, users)
    session, model = await board.add("a"), Slow()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=model)
        waiting = await asked(client, board, session)
        await until(lambda: model.calls)
        for task_id in orchestrator._live_tasks:
            orchestrator._live_tasks[task_id] = None
        r = await client.post(stop_url(session), headers=board.headers)
        assert r.json()["tasks"][-1]["result"] == {"stopped": True}, r.text
        model.go_on.set()
        late = (await asyncio.wait_for(waiting, 5)).json()
    assert late["status"] == "failed" and late["result"] == {"stopped": True}, late
    [now] = (await board.all())["a"]["tasks"]
    assert (now["status"], now["error"], now["result"]) == ("failed", "Stopped.", {"stopped": True})


async def test_stop_drops_the_call_to_a_computer(client, db_session, users, sessionmaker_):
    node = await make_node(db_session, "box", role="ai_compute", models=["tiny"])
    board = await make_board(client, db_session, users)
    settings = {"provider": "ollama", "model": "tiny"}
    session = await board.add("a", settings=settings, node_id=str(node.id))
    calls, dropped = [], []

    async def execute(request):
        calls.append(request)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            dropped.append(request)
            raise

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.post("http://box:8010/execute").mock(side_effect=execute)
        waiting = await asked(client, board, session)
        await until(lambda: calls or waiting.done())
        assert calls, waiting.result().text
        await client.post(stop_url(session), headers=board.headers)
        answer = await asyncio.wait_for(waiting, 5)
    assert answer.json()["result"] == {"stopped": True} and dropped
    async with sessionmaker_() as db:
        task = await db.get(Task, uuid.UUID(answer.json()["id"]))
        [tried] = await db.scalars(select(TaskExecution).where(TaskExecution.task_id == task.id))
    assert (tried.status.value, tried.error) == ("failed", "Stopped.") and tried.finished_at


async def test_a_stopped_agent_of_a_run_ends_its_part(client, db_session, users):
    """As with an agent that uses tools: the ones after it are skipped."""
    board, made = await flow(client, db_session, users, a=[], b=["a"])
    model = Slow()
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=model)
        run = await run_flow(board, finish=False)
        await until(lambda: model.calls)
        await client.post(stop_url(made["a"]), headers=board.headers)
        await asyncio.wait_for(agent_workflow.wait(uuid.UUID(run["id"])), 5)
    assert states(await latest(board)) == {"a": "failed", "b": "skipped"}
