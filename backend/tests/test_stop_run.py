"""Stop on the Workflows page while an agent of the run is just being started
(Sprint 21, F-03)."""

import asyncio
import uuid

import httpx
import respx

from app.agent_runtime import runtime
from app.services import agent_workflow
from tests.conftest import make_node
from tests.test_agent_workflows import OPENAI_CHAT, TOOLS, WS, latest, make_board, run_flow, states


async def test_an_agent_that_is_being_started_does_not_outlive_the_stop(
    client, db_session, users, monkeypatch
):
    """A start takes a moment: a look at the computer, perhaps a copy of the
    project. Stop found an agent that wasn't at work and left it alone, and then
    it worked."""
    from app.api.v1 import agent_workflows

    monkeypatch.setattr(agent_workflows, "POLL_SECONDS", 0.01)
    started, starting, go_on = [], asyncio.Event(), asyncio.Event()
    start = agent_workflows.start_agent_prompt
    monkeypatch.setattr(runtime, "spawn", lambda session_id, *_: started.append(session_id))
    node = await make_node(db_session, "box")
    board = await make_board(client, db_session, users)
    agent = {"mode": "autonomous", "node_id": str(node.id), "workspace": WS, "cloud_consent": True}
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.get("http://box:8010/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        mock.post(OPENAI_CHAT)
        await board.add("a", purpose="work", settings={**board.settings, "agent": agent})

        async def slow(*args, **_):
            starting.set()
            await go_on.wait()
            return await start(*args)

        monkeypatch.setattr(agent_workflows, "start_agent_prompt", slow)
        run = await run_flow(board, finish=False)
        await asyncio.wait_for(starting.wait(), 5)
        stopped = await client.post(f"/api/v1/cli/runs/{run['id']}/stop", headers=board.headers)
        go_on.set()
        assert stopped.status_code == 200 and states(stopped.json()) == {"a": "stopped"}
        await agent_workflow.wait(uuid.UUID(run["id"]))
        await asyncio.sleep(0.2)
    now = (await board.all())["a"]["agent"]
    assert not started and now["status"] not in ("running", "awaiting_approval"), now
    assert (await latest(board))["status"] == "stopped"


async def test_a_stop_before_the_start_was_saved_starts_nothing(
    client, db_session, users, monkeypatch
):
    asked = []

    async def refused(*_, **__):
        await asyncio.sleep(0.05)  # an agent that was started too early gets to its model
        return False

    monkeypatch.setattr(agent_workflow, "_save", refused)
    board = await make_board(client, db_session, users)
    await board.add("a", purpose="do a")
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=lambda r: asked.append(r) or httpx.Response(500))
        await run_flow(board)
    assert not asked and (await board.all())["a"]["tasks"] == []
