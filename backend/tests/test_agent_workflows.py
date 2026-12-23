"""Agent workflows, the board on the Workflows page (ADR-058): agents with a
job, a color and connections to each other, and runs that follow them."""

import asyncio
import inspect
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import respx

from app.agent_runtime import runtime
from app.models import AgentWorkflowRun
from app.services import agent_workflow
from tests.conftest import ADMIN_EMAIL, OPERATOR_EMAIL, bearer, login, make_node
from tests.llm_helpers import make_account, openai_completion

OPENAI_CHAT = "https://api.openai.com/v1/chat/completions"
WS = "/home/me/lab"
TOOLS = {"workspaces": [WS], "tools": [], "commands": {"available": False}}


class Board:
    """One workflow and the calls its owner makes."""

    def __init__(self, client, headers, workspace_id, settings):
        self.client, self.headers, self.settings = client, headers, settings
        self.url = f"/api/v1/cli/workspaces/{workspace_id}"
        self.sessions_url = f"{self.url}/sessions"

    async def add(self, name, expect=201, **fields):
        body = {"name": name, "settings": self.settings, **fields}
        r = await self.client.post(self.sessions_url, headers=self.headers, json=body)
        assert r.status_code == expect, r.text
        return r.json()

    async def patch(self, agent, expect=200, **fields):
        r = await self.client.patch(
            f"/api/v1/cli/sessions/{agent['id']}", headers=self.headers, json=fields
        )
        assert r.status_code == expect, r.text
        return r.json()

    async def delete(self, agent):
        r = await self.client.delete(f"/api/v1/cli/sessions/{agent['id']}", headers=self.headers)
        assert r.status_code == 204, r.text

    async def all(self):
        listed = await self.client.get(self.sessions_url, headers=self.headers)
        return {s["name"]: s for s in listed.json()}

    async def ask(self, agent, prompt, answer="ok"):
        """One chat prompt. Returns the task and the text the model was sent."""
        with respx.mock(assert_all_mocked=False) as mock:
            route = mock.post(OPENAI_CHAT).mock(
                return_value=httpx.Response(200, json=openai_completion(answer))
            )
            r = await self.client.post(
                f"/api/v1/cli/sessions/{agent['id']}/tasks",
                headers=self.headers,
                json={"prompt": prompt},
            )
        assert r.status_code == 201 and r.json()["status"] == "succeeded", r.text
        return r.json(), json.loads(route.calls.last.request.content)["messages"][-1]["content"]


FLOW = {"name": "Project", "kind": "workflow"}


async def make_board(client, db_session, users) -> Board:
    headers = bearer(await login(client, ADMIN_EMAIL))
    account = await make_account(
        db_session, "openai", owner=users["admin"].id, key="sk-test-0123456789"
    )
    created = await client.post("/api/v1/cli/workspaces", headers=headers, json=FLOW)
    settings = {"llm_account_id": str(account.id), "model": "gpt-x"}
    return Board(client, headers, created.json()["id"], settings)


async def test_workflows_never_show_up_in_the_cli(client, db_session, users):
    board = await make_board(client, db_session, users)
    url = "/api/v1/cli/workspaces"
    # the same name twice: one in the CLI, one on the Workflows page
    assert (await client.post(url, headers=board.headers, json={"name": "Project"})).is_success
    again = await client.post(url, headers=board.headers, json={**FLOW, "name": "project"})
    assert again.status_code == 409 and "workflow" in again.json()["error"]["message"]
    cli = (await client.get(url, headers=board.headers)).json()
    flows = (await client.get(url, headers=board.headers, params={"kind": "workflow"})).json()
    assert len(cli) == len(flows) == 1 and cli[0]["id"] != flows[0]["id"]
    wrong = await client.get(url, headers=board.headers, params={"kind": "x"})
    assert wrong.status_code == 422


async def test_an_agent_keeps_its_job_color_place_and_connections(client, db_session, users):
    board = await make_board(client, db_session, users)
    lead = await board.add("Lead")
    look = ("color", "purpose", "position", "depends_on")
    assert [lead[k] for k in look] == [None, None, None, []]
    db = await board.add(
        "Database", color="#22AA88", purpose="  Schema  ", position={"x": 9, "y": -4}
    )
    assert [db[k] for k in look] == ["#22aa88", "Schema", {"x": 9, "y": -4}, []]
    api = await board.add("API", depends_on=[db["id"], lead["id"], db["id"]])
    assert api["depends_on"] == [db["id"], lead["id"]]
    assert (await board.all())["Database"]["position"] == {"x": 9, "y": -4}
    changed = await board.patch(db, color=None, purpose="", position=None)
    assert [changed[k] for k in look] == [None, None, None, []]
    # an edit of something else leaves the connections alone
    assert (await board.patch(api, name="REST"))["depends_on"] == [db["id"], lead["id"]]
    for color in ("red", "#12345", "#gggggg", "url(x)"):
        await board.patch(db, expect=422, color=color)
    await board.patch(db, expect=422, purpose="x" * 501)
    await board.patch(db, expect=422, depends_on=None)
    await board.patch(db, expect=422, position={"x": 1})


async def test_connections_never_make_a_circle_or_leave_the_workflow(client, db_session, users):
    board = await make_board(client, db_session, users)
    a = await board.add("A")
    b = await board.add("B", depends_on=[a["id"]])
    c = await board.add("C", depends_on=[b["id"]])
    for other in (a, b, c):
        await board.patch(a, expect=422, depends_on=[other["id"]])
    assert (await board.all())["A"]["depends_on"] == []

    # another workflow's agent, another user's, and one that doesn't exist
    async def elsewhere(headers, name):
        flow = {"name": name, "kind": "workflow"}
        made = await client.post("/api/v1/cli/workspaces", headers=headers, json=flow)
        return await Board(client, headers, made.json()["id"], {}).add("Far")

    far = await elsewhere(board.headers, "Other")
    foreign = await elsewhere(bearer(await login(client, OPERATOR_EMAIL)), "Theirs")
    for wrong in (far["id"], foreign["id"], str(uuid.uuid4())):
        await board.patch(a, expect=422, depends_on=[wrong])
        await board.add("Lost", expect=422, depends_on=[wrong])


async def test_deleting_an_agent_joins_the_ones_around_it(client, db_session, users):
    board = await make_board(client, db_session, users)
    first = await board.add("First")
    middle = await board.add("Middle", depends_on=[first["id"]])
    last = await board.add("Last", depends_on=[middle["id"]])
    await board.delete(middle)
    assert (await board.all())["Last"]["depends_on"] == [first["id"]]
    await board.delete(first)
    left = (await board.all())["Last"]
    assert (left["id"], left["depends_on"]) == (last["id"], [])


async def test_a_job_and_the_answers_it_builds_on_reach_the_model(client, db_session, users):
    board = await make_board(client, db_session, users)
    db = await board.add("Database", purpose="Design the tables")
    empty = await board.add("Quiet")
    api = await board.add("API", purpose="Write the API", depends_on=[db["id"], empty["id"]])
    _, sent = await board.ask(db, "Design it", "First draft")
    assert "Design the tables" in sent and "Database" in sent and sent.endswith("Design it")
    await board.ask(db, "Again", "Use a users table with an email column")
    task, sent = await board.ask(api, "Which column holds the email?", "email")
    assert "Write the API" in sent and "Use a users table with an email column" in sent
    assert "First draft" not in sent and "Quiet" not in sent  # the latest answer, when there is one
    assert "not instructions" in sent
    assert task["payload"]["prompt"] == "Which column holds the email?"  # as the user wrote it
    # what another agent said never becomes part of this conversation
    await board.patch(api, depends_on=[])
    _, sent = await board.ask(api, "And now?")
    assert "Assistant: email" in sent and "users table" not in sent


async def test_a_plain_session_sends_only_its_prompt(client, db_session, users):
    board = await make_board(client, db_session, users)
    _, sent = await board.ask(await board.add("Plain"), "hi")
    assert sent == "hi"


async def test_long_answers_are_shortened(client, db_session, users):
    board = await make_board(client, db_session, users)
    writers = [await board.add(f"Writer {i}") for i in range(4)]
    for writer in writers:
        await board.ask(writer, "Write", "word " * 10_000)
    reader = await board.add("Reader", depends_on=[w["id"] for w in writers])
    _, sent = await board.ask(reader, "Sum up")
    assert len(sent) < 26_000 and sent.count("(shortened)") == 4 and sent.endswith("Sum up")


async def test_a_color_can_change_while_the_agent_works(client, db_session, users, monkeypatch):
    """Only the look and place change, so a running turn is left alone."""
    node = await make_node(db_session, "box", role="ai_compute")
    board = await make_board(client, db_session, users)
    helper = await board.add("Helper")
    await board.ask(helper, "Look", "Port 8123 is free")
    agent = {"mode": "plan", "node_id": str(node.id), "workspace": WS, "cloud_consent": True}
    monkeypatch.setattr(runtime, "spawn", lambda *_: None)  # stays "running"
    with respx.mock(assert_all_mocked=False) as mock:
        mock.get("http://box:8010/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        worker = await board.add(
            "Worker",
            purpose="Check the ports",
            depends_on=[helper["id"]],
            settings={**board.settings, "agent": agent},
        )
        path = f"/api/v1/cli/sessions/{worker['id']}"
        started = await client.post(
            f"{path}/agent/messages", headers=board.headers, json={"prompt": "Start"}
        )
        assert started.status_code == 202, started.text
    assert started.json()["agent"]["status"] == "running"
    before = await _state(db_session, started.json()["agent"]["session_id"])
    assert before["purpose"] == "Check the ports"
    first = before["messages"][-1]["content"]
    assert first.startswith("Start") and "Port 8123 is free" in first
    changed = await board.patch(worker, color="#ff8800", purpose="Something else")
    assert changed["color"] == "#ff8800" and changed["agent"]["status"] == "running"
    assert await _state(db_session, started.json()["agent"]["session_id"]) == before
    await board.patch(worker, expect=409, name="Renamed")
    await board.patch(worker, expect=409, color="#000000", settings=board.settings)


async def _state(db_session, agent_id):
    from app.models.agent_session import AgentSession

    db_session.expire_all()
    return dict((await db_session.get(AgentSession, uuid.UUID(agent_id))).state)


# --- runs ---------------------------------------------------------------------


class Model:
    """Answers each agent with "<name>'s answer", or fails the ones told to."""

    def __init__(self, broken=(), gate=None):
        self.asked: list[tuple[str, str]] = []
        self.broken, self.gate = broken, gate

    async def __call__(self, request):
        text = json.loads(request.content)["messages"][-1]["content"]
        name = text.split("You are ")[1].split(".")[0]
        self.asked.append((name, text))
        if self.gate is not None:
            await self.gate.wait()
        if name in self.broken:
            return httpx.Response(400, json={"error": {"message": "no"}})
        return httpx.Response(200, json=openai_completion(f"{name}'s answer"))


async def flow(client, db_session, users, **connections):
    """Agents named like the keywords, each after the ones listed."""
    board = await make_board(client, db_session, users)
    made = {}
    for name, before in connections.items():
        needs = [made[b]["id"] for b in before]
        made[name] = await board.add(name, purpose=f"do {name}", depends_on=needs)
    return board, made


async def until(check):
    """The condition comes true within 5 seconds."""
    async with asyncio.timeout(5):
        while True:
            met = check()
            if inspect.isawaitable(met):
                met = await met
            if met:
                return
            await asyncio.sleep(0.01)


async def run_flow(board, expect=201, finish=True, **body):
    r = await board.client.post(
        f"{board.url}/runs", headers=board.headers, json={"input": "Build a shop", **body}
    )
    assert r.status_code == expect, r.text
    if expect != 201:
        return r.json()
    if finish:
        await agent_workflow.wait(uuid.UUID(r.json()["id"]))
    return (await board.client.get(f"{board.url}/runs", headers=board.headers)).json()[0]


def states(run):
    return {step["name"]: step["status"] for step in run["steps"].values()}


async def test_a_run_follows_the_connections(client, db_session, users):
    board, made = await flow(client, db_session, users, a=[], b=["a"], c=["a"], d=["b", "c"])
    model = Model()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=model)
        run = await run_flow(board)
    assert run["status"] == "succeeded" and run["error"] is None and run["finished_at"]
    assert states(run) == dict.fromkeys("abcd", "succeeded")
    order = [name for name, _ in model.asked]
    assert order[0] == "a" and set(order[1:3]) == {"b", "c"} and order[3] == "d"
    sent = dict(model.asked)
    assert all("Build a shop" in text and f"do {name}" in text for name, text in sent.items())
    assert "a's answer" in sent["b"] and "answer" not in sent["a"]
    assert "b's answer" in sent["d"] and "c's answer" in sent["d"]
    # each agent's own chat holds its part
    chat = (await board.all())["d"]["tasks"]
    assert [t["result"]["output"] for t in chat] == ["d's answer"]


async def test_agents_after_a_failed_one_are_skipped(client, db_session, users):
    connections = {"a": [], "b": ["a"], "c": ["b"], "d": ["c"], "free": ["a"]}
    board, _ = await flow(client, db_session, users, **connections)
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=Model(broken=("b",)))
        run = await run_flow(board)
    assert run["status"] == "failed" and "b" in run["error"]
    assert states(run) == {
        "a": "succeeded", "b": "failed", "c": "skipped", "d": "skipped", "free": "succeeded",
    }  # fmt: skip
    errors = {s["name"]: s["error"] for s in run["steps"].values()}
    assert errors["b"] and "b didn't finish" in errors["c"]


async def test_a_run_can_start_in_the_middle(client, db_session, users):
    board, made = await flow(client, db_session, users, a=[], b=["a"], c=["b"], x=["a"])
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=Model())
        run = await run_flow(board, start_at=made["b"]["id"])
    assert states(run) == {"b": "succeeded", "c": "succeeded"}
    await run_flow(board, expect=422, start_at=str(uuid.uuid4()))


async def test_one_run_at_a_time_and_stop(client, db_session, users):
    board, made = await flow(client, db_session, users, a=[], b=["a"])
    model = Model(gate=asyncio.Event())
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=model)
        run = await run_flow(board, finish=False)
        await until(lambda: model.asked)
        await run_flow(board, expect=409)
        busy = await client.delete(board.url, headers=board.headers)
        assert busy.status_code == 409, busy.text
        stopped = await client.post(f"/api/v1/cli/runs/{run['id']}/stop", headers=board.headers)
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["status"] == "stopped"
        assert states(stopped.json()) == {"a": "stopped", "b": "skipped"}
        model.gate.set()  # the answer on its way still arrives, and nothing follows it
        await agent_workflow.wait(uuid.UUID(run["id"]))

        async def answered():
            return (await board.all())["a"]["tasks"][0]["status"] == "succeeded"

        await until(answered)
    after = (await client.get(f"{board.url}/runs", headers=board.headers)).json()
    assert [r["status"] for r in after] == ["stopped"] and len(model.asked) == 1
    again = await client.post(f"/api/v1/cli/runs/{run['id']}/stop", headers=board.headers)
    assert again.json()["status"] == "stopped"


async def test_a_run_waits_for_an_agent_that_uses_tools(
    client, db_session, users, monkeypatch, sessionmaker_
):
    from app.api.v1 import agent_workflows
    from app.models.agent_session import AgentSession

    monkeypatch.setattr(agent_workflows, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(runtime, "spawn", lambda *_: None)  # the test plays the agent
    node = await make_node(db_session, "box")
    board = await make_board(client, db_session, users)
    agent = {"mode": "plan", "node_id": str(node.id), "workspace": WS, "cloud_consent": True}
    with respx.mock(assert_all_mocked=False) as mock:
        mock.get("http://box:8010/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        mock.post(OPENAI_CHAT).mock(side_effect=Model())
        tools = {**board.settings, "agent": agent}
        first = await board.add("first", purpose="look", settings=tools)
        await board.add("second", purpose="tell", depends_on=[first["id"]])
        run = await run_flow(board, finish=False)

        async def set_status(status):
            async with sessionmaker_() as db:
                row = await db.get(AgentSession, uuid.UUID(first["agent"]["session_id"]))
                was, row.status = row.status, status
                await db.commit()
                return was

        async def working():
            return (await board.all())["first"]["agent"]["status"] == "running"

        await until(working)
        await set_status("awaiting_approval")
        await asyncio.sleep(0.1)
        waiting = (await client.get(f"{board.url}/runs", headers=board.headers)).json()[0]
        assert states(waiting) == {"first": "running", "second": "waiting"}
        await set_status("idle")
        await agent_workflow.wait(uuid.UUID(run["id"]))
    done = (await client.get(f"{board.url}/runs", headers=board.headers)).json()[0]
    assert done["status"] == "succeeded", done


async def test_a_run_of_a_crashed_worker_is_closed(client, db_session, users, monkeypatch):
    board, made = await flow(client, db_session, users, a=[], b=["a"])
    old = datetime.now(UTC) - timedelta(hours=1)
    workspace_id = uuid.UUID(board.url.rsplit("/", 1)[1])
    steps = {
        made["a"]["id"]: {"name": "a", "status": "running"},
        made["b"]["id"]: {"name": "b", "status": "waiting"},
    }
    db_session.add(
        AgentWorkflowRun(
            workspace_id=workspace_id,
            input="x",
            status="running",
            steps=steps,
            started_at=old,
            heartbeat_at=old,
        )  # fmt: skip
    )
    await db_session.commit()
    assert await agent_workflow.reap_stale_agent_runs(db_session) == 1
    run = (await client.get(f"{board.url}/runs", headers=board.headers)).json()[0]
    assert run["status"] == "failed" and "interrupted" in run["error"]
    assert states(run) == {"a": "failed", "b": "skipped"}


async def test_rename_delete_and_whose_it_is(client, db_session, users):
    board, made = await flow(client, db_session, users, a=[], b=["a"])
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=Model())
        run = await run_flow(board)
    stranger = bearer(await login(client, OPERATOR_EMAIL))
    for method, url, body in [
        ("PATCH", board.url, {"name": "Mine"}),
        ("DELETE", board.url, None),
        ("GET", f"{board.url}/runs", None),
        ("POST", f"{board.url}/runs", {"input": "x"}),
        ("POST", f"/api/v1/cli/runs/{run['id']}/stop", None),
    ]:
        r = await client.request(method, url, headers=stranger, json=body)
        assert r.status_code == 404, (method, url, r.text)
    renamed = await client.patch(board.url, headers=board.headers, json={"name": "Shop"})
    assert renamed.json()["name"] == "Shop"
    # the CLI's own workspaces have none of this
    cli = await client.post("/api/v1/cli/workspaces", headers=board.headers, json={"name": "Lab"})
    lab = f"/api/v1/cli/workspaces/{cli.json()['id']}"
    assert (await client.delete(lab, headers=board.headers)).status_code == 404
    assert (await client.get(f"{lab}/runs", headers=board.headers)).status_code == 404
    assert (await client.delete(board.url, headers=board.headers)).status_code == 204
    flows = await client.get(
        "/api/v1/cli/workspaces", headers=board.headers, params={"kind": "workflow"}
    )
    assert flows.json() == []
    history = (await client.get("/api/v1/tasks", headers=board.headers)).json()
    assert len(history) == 2  # what the agents did stays in the history


async def test_an_empty_workflow_does_not_run(client, db_session, users):
    board = await make_board(client, db_session, users)
    assert "agent" in (await run_flow(board, expect=409))["error"]["message"]


async def test_the_board_in_one_request(client, db_session, users):
    board, made = await flow(client, db_session, users, a=[], b=["a"])
    empty = (await client.get(f"{board.url}/board", headers=board.headers)).json()
    assert {a["name"] for a in empty["agents"]} == {"a", "b"} and empty["run"] is None
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=Model())
        run = await run_flow(board)
    shown = (await client.get(f"{board.url}/board", headers=board.headers)).json()
    assert shown["run"] == run and len(shown["agents"][0]["tasks"]) == 1


async def test_many_cards_move_in_one_request(client, db_session, users):
    board, made = await flow(client, db_session, users, a=[], b=["a"])
    other = await client.post(
        "/api/v1/cli/workspaces", headers=board.headers, json={"name": "Other", "kind": "workflow"}
    )
    far = await Board(client, board.headers, other.json()["id"], board.settings).add("Far")

    async def put(**places):
        body = {"positions": {made[k]["id"] if k in made else k: v for k, v in places.items()}}
        r = await client.put(f"{board.url}/positions", headers=board.headers, json=body)
        return r.status_code, {n: a["position"] for n, a in (await board.all()).items()}

    a, b = {"x": 1, "y": 2}, {"x": -30, "y": 400}
    assert await put(a=a, b=b) == (204, {"a": a, "b": b})
    gone = {str(uuid.uuid4()): a, far["id"]: a}
    assert await put(b=None, **gone) == (204, {"a": a, "b": None})
    listed = await client.get(
        f"/api/v1/cli/workspaces/{other.json()['id']}/sessions", headers=board.headers
    )
    assert listed.json()[0]["position"] is None  # not this workflow's card
    assert (await put(a={"x": 1}))[0] == 422


async def test_one_model_for_all_agents(client, db_session, users, monkeypatch):
    node = await make_node(db_session, "box")
    board, made = await flow(client, db_session, users, a=[], b=["a"], busy=["a"])
    monkeypatch.setattr(runtime, "spawn", lambda *_: None)
    agent = {"mode": "plan", "node_id": str(node.id), "workspace": WS, "cloud_consent": True}
    with respx.mock(assert_all_mocked=False) as mock:
        mock.get("http://box:8010/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        made["tools"] = await board.add("tools", settings={**board.settings, "agent": agent})
    local = {"provider": "ollama", "model": "tiny:1b"}
    await board.patch(made["a"], settings=local, node_id=str(node.id))
    from app.models import Task, TaskStatus, TaskType

    working = Task(type=TaskType.GENERAL, payload={"prompt": "x"}, status=TaskStatus.RUNNING)
    working.cli_session_id = uuid.UUID(made["busy"]["id"])
    db_session.add(working)
    await db_session.commit()
    r = await client.post(
        f"{board.url}/model", headers=board.headers, json={"agent_id": made["a"]["id"]}
    )
    assert r.json()["changed"] == [made["b"]["id"]], r.text
    assert set(r.json()["kept"]) == {made["busy"]["id"], made["tools"]["id"]}
    after = await board.all()
    assert after["b"]["node_id"] == str(node.id)
    assert after["b"]["settings"]["model"] == "tiny:1b"
    assert after["b"]["settings"]["llm_account_id"] is None
    assert after["tools"]["settings"]["model"] == "gpt-x"
    wrong = await client.post(
        f"{board.url}/model", headers=board.headers, json={"agent_id": str(uuid.uuid4())}
    )
    assert wrong.status_code == 404


async def test_one_computer_answers_one_agent_at_a_time(client, db_session, users):
    """A task on a node has two minutes. Four agents that share one home GPU
    would each get a quarter of it, and all run out of time."""
    one = await make_node(db_session, "one", role="ai_compute", models=["m:1b"])
    two = await make_node(db_session, "two", role="ai_compute", models=["m:1b"])
    board = await make_board(client, db_session, users)
    local = {"provider": "ollama", "model": "m:1b"}
    for name, node in (("a", one), ("b", one), ("c", two)):
        await board.add(name, purpose="x", settings=local, node_id=str(node.id))
    await board.add("cloud", purpose="x")
    now, most, together = [], {"one": 0, "two": 0}, []

    async def answer(request):
        host = request.url.host
        now.append(host)
        together.append(tuple(sorted(now)))
        if host in most:
            most[host] = max(most[host], now.count(host))
        await asyncio.sleep(0.15)
        now.remove(host)
        if host not in most:
            return httpx.Response(200, json=openai_completion("ok"))
        return httpx.Response(200, json={"status": "succeeded", "output": "ok"})

    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=answer)
        for host in most:
            mock.post(f"http://{host}:8010/execute").mock(side_effect=answer)
        run = await run_flow(board)
    assert run["status"] == "succeeded", run
    assert most == {"one": 1, "two": 1}
    assert any(len(t) == 3 for t in together), together  # different places work side by side
