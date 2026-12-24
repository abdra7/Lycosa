"""An agent with its own copy of the project (ADR-061), on the controller's
side: when the copy is made, saved, merged and removed. The computer's agent
is played by `Computer`; its real Git work is tested in agent/tests."""

import json
import uuid
from datetime import UTC, datetime

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime, worktrees
from app.models import AuditLog
from app.models.node import NodeStatus
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_agent_sessions import (
    AGENT,
    NODE_TOKEN,
    TOOLS,
    WS,
    ScriptedModel,
    agent_settings,
    on_node,
    reply,
    setup,  # noqa: F401 — pytest fixture
    tool_result,
)

COPY = "/home/me/.lycosa-agent/worktrees/0123456789ab"
WORK = {
    "path": COPY,
    "branch": "lycosa/shop/backend-000000",
    "into": "main",
    "files": [{"path": "a.py", "change": "modified", "added": 2, "removed": 1, "diff": "+x"}],
    "file_count": 1,
    "conflicts": [],
    "uncommitted": 0,
}


class Computer:
    """Answers as the agent of the computer with the project, and checks what it
    is sent as that agent does."""

    def __init__(self, mock):
        self.asked, self.tools, self.answers = [], [], {}
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        mock.post(f"{AGENT}/tools/worktree").mock(side_effect=self.worktree)
        mock.post(f"{AGENT}/tools/execute").mock(side_effect=self.execute)
        self.rolled_back = mock.post(f"{AGENT}/tools/rollback").mock(
            return_value=httpx.Response(200, json={"restored": [], "removed": [], "conflicts": []})
        )

    def did(self, action):
        return [b for b in self.asked if b["action"] == action]

    def refuse(self, action, message, status=409):
        detail = {"code": "x", "message": message}
        self.answers[action] = httpx.Response(status, json={"detail": detail})

    def worktree(self, request):
        body = json.loads(request.content)
        self.asked.append(body)
        action = body["action"]
        assert body["workspace"] == WS and "cwd" not in body
        if action == "merge" or body.get("discard"):
            what = {k: body[k] for k in ("agent", "message", "discard") if k in body}
            approval = body["approval"]
            assert approval["expires_at"] > datetime.now(UTC).timestamp()
            assert approval["signature"] == runtime.sign_approval(
                NODE_TOKEN,
                call_id=body["call_id"],
                tool=f"worktree_{action}",
                arguments=what,
                workspace=WS,
                expires_at=approval["expires_at"],
            )
        else:
            assert "approval" not in body
        usual = {
            "open": {
                "path": COPY,
                "branch": body.get("branch"),
                "created": len(self.did("open")) == 1,
                "took": [],
                "conflicts": [],
            },
            "save": {"saved": True},
            "status": WORK,
            "merge": {"merged": True, "into": "main", "files": 2, "commit": "c" * 40},
            "remove": {"removed": True, "kept_branch": None},
        }[action]
        answer = self.answers.get(action, usual)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    def execute(self, request):
        body = json.loads(request.content)
        self.tools.append(body)
        return httpx.Response(200, json=tool_result(body["call_id"], body["tool"]))


@pytest.fixture
async def flow(client, setup):  # noqa: F811
    """A workflow of the operator, and the computer its agents work on."""
    body = {"name": "Shop v2!", "kind": "workflow"}
    made = await client.post("/api/v1/cli/workspaces", headers=setup.headers, json=body)
    setup.workspace = made.json()["id"]
    with respx.mock(assert_all_called=False) as mock:
        setup.computer = Computer(mock)
        yield setup


async def add(client, s, name="Backend", expect=201, copy=True, mode="autonomous", **fields):
    settings = agent_settings(s, mode, agent={"worktree": copy})
    r = await client.post(
        f"/api/v1/cli/workspaces/{s.workspace}/sessions",
        headers=s.headers,
        json={"name": name, "settings": settings, **fields},
    )
    assert r.status_code == expect, r.text
    return r.json()


async def prompt(client, s, agent, text="make the tables", expect=202):
    r = await client.post(
        f"/api/v1/cli/sessions/{agent['id']}/agent/messages",
        headers=s.headers,
        json={"prompt": text},
    )
    assert r.status_code == expect, r.text
    if expect == 202:
        await runtime.wait(uuid.UUID(agent["agent"]["session_id"]))
    return r.json()


async def events(client, s, agent):
    url = f"/api/v1/agent/sessions/{agent['agent']['session_id']}/events"
    return (await client.get(url, headers=s.headers)).json()


async def now(client, s, agent):
    r = await client.get(f"/api/v1/cli/workspaces/{s.workspace}/sessions", headers=s.headers)
    return next(x for x in r.json() if x["id"] == agent["id"])


async def test_a_turn_works_in_the_copy_and_saves_it(client, flow, monkeypatch):
    model = ScriptedModel(
        monkeypatch,
        reply("", [("c1", "create_file", {"path": "a.py", "content": "x"})]),
        reply("", [("c2", "delete_file", {"path": "b.py"})]),
        reply("Done."),
    )
    planner = await add(client, flow, "Planner", mode="chat")
    agent = await add(client, flow, depends_on=[planner["id"]])
    assert agent["agent"]["worktree"] is None  # nothing is made before it is needed
    await prompt(client, flow, agent)
    opened = flow.computer.did("open")[0]
    assert opened["agent"] == agent["id"] and opened["builds_on"] == [planner["id"]]
    short = uuid.UUID(agent["id"]).hex[:6]
    assert opened["branch"] == f"lycosa/shop-v2/backend-{short}"
    # the tools work in the copy
    assert [t["workspace"] for t in flow.computer.tools] == [COPY]
    assert f"branch {opened['branch']}" in model.requests[0].system
    waiting = await now(client, flow, agent)
    assert waiting["agent"]["status"] == "awaiting_approval"
    assert waiting["agent"]["worktree"] == {"path": COPY, "branch": opened["branch"]}
    assert waiting["settings"]["agent"]["workspace"] == WS
    asked = next(e for e in await events(client, flow, agent) if e["kind"] == "approval_requested")
    session = agent["agent"]["session_id"]
    await client.post(
        f"/api/v1/agent/sessions/{session}/approvals/{asked['payload']['approval_id']}",
        headers=flow.headers,
        json={"decision": "approve"},
    )
    await runtime.wait(uuid.UUID(session))
    signed = flow.computer.tools[1]
    assert signed["approval"]["signature"] == runtime.sign_approval(
        NODE_TOKEN,
        call_id=on_node(session, "c2"),
        tool="delete_file",
        arguments={"path": "b.py"},
        workspace=COPY,
        expires_at=signed["approval"]["expires_at"],
    )
    assert [b["message"] for b in flow.computer.did("save")] == ["Backend: make the tables"]
    # undo works there too
    r = await client.post(
        f"/api/v1/agent/sessions/{session}/rollback",
        headers=flow.headers,
        json={"checkpoint_id": "a" * 32},
    )
    assert r.status_code == 200, r.text
    sent = json.loads(flow.computer.rolled_back.calls.last.request.content)
    assert sent["workspace"] == COPY


async def test_without_the_setting_nothing_changes(client, flow, monkeypatch):
    model = ScriptedModel(
        monkeypatch, reply("", [("c1", "create_file", {"path": "a", "content": ""})]), reply("ok")
    )
    agent = await add(client, flow, copy=False)
    await prompt(client, flow, agent)
    assert flow.computer.asked == [] and flow.computer.tools[0]["workspace"] == WS
    assert "own copy" not in model.requests[0].system


async def test_the_model_is_told_about_conflicts(client, flow, monkeypatch):
    model = ScriptedModel(monkeypatch, reply("Solved."))
    agent = await add(client, flow)
    flow.computer.answers["open"] = {
        "path": COPY,
        "branch": "lycosa/shop/backend",
        "created": False,
        "took": ["lycosa/shop/ui"],
        "conflicts": ["src/app.py"],
    }
    await prompt(client, flow, agent, "go on")
    told = model.requests[0].messages[-1].content
    assert told.startswith("go on") and "src/app.py" in told and "<<<<<<<" in told
    log = await events(client, flow, agent)
    assert [e["payload"].get("text") for e in log if e["kind"] == "user"] == ["go on"]
    note = next(e["payload"] for e in log if e["kind"] == "worktree")
    assert note["conflicts"] == ["src/app.py"] and note["took"] == ["lycosa/shop/ui"]


async def test_why_there_can_be_no_copy(client, flow, monkeypatch):
    model = ScriptedModel(monkeypatch, reply("no"))
    agent = await add(client, flow)
    flow.computer.refuse("open", "This folder is not a Git project.")
    refused = await prompt(client, flow, agent, expect=409)
    assert refused["error"]["message"] == "This folder is not a Git project."
    # an agent program from before this feature
    flow.computer.answers["open"] = httpx.Response(404, json={"detail": "Not Found"})
    refused = await prompt(client, flow, agent, expect=409)
    assert "Update Lycosa there" in refused["error"]["message"]
    assert model.requests == [] and (await now(client, flow, agent))["agent"]["status"] == "idle"


async def test_a_turn_that_could_not_be_saved_still_ends_well(client, flow, monkeypatch):
    ScriptedModel(monkeypatch, reply("Done."))
    agent = await add(client, flow)
    flow.computer.refuse("save", "Add node_modules to .gitignore")
    await prompt(client, flow, agent)
    assert (await now(client, flow, agent))["agent"]["status"] == "idle"
    note = [e["payload"] for e in await events(client, flow, agent) if e["kind"] == "worktree"][-1]
    assert note == {"action": "not_saved", "error": "Add node_modules to .gitignore"}


async def test_merge_and_what_it_says(client, flow, monkeypatch, db_session):
    ScriptedModel(monkeypatch, reply("Done."))
    agent = await add(client, flow)
    url = f"/api/v1/cli/sessions/{agent['id']}/copy"
    r = await client.get(url, headers=flow.headers)
    assert r.status_code == 404 and "no copy" in r.text
    await prompt(client, flow, agent)
    r = await client.get(url, headers=flow.headers)
    assert r.status_code == 200 and r.json() == WORK
    r = await client.post(f"{url}/merge", headers=flow.headers)
    assert r.json() == {"merged": True, "into": "main", "files": 2}
    assert flow.computer.did("merge")[0]["message"] == "Backend: make the tables"
    merged = [e["payload"] for e in await events(client, flow, agent) if e["kind"] == "worktree"]
    assert merged[-1] == {"action": "merged", "into": "main", "files": 2}
    actions = set(await db_session.scalars(select(AuditLog.action)))
    assert "agent.copy.merge" in actions
    flow.computer.refuse("merge", "Both your folder and this agent changed a.py.")
    r = await client.post(f"{url}/merge", headers=flow.headers)
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "Both your folder and this agent changed a.py."


async def test_throwing_the_work_away_starts_afresh(client, flow, monkeypatch):
    ScriptedModel(monkeypatch, reply("Done."), reply("Again."))
    agent = await add(client, flow)
    await prompt(client, flow, agent)
    r = await client.delete(f"/api/v1/cli/sessions/{agent['id']}/copy", headers=flow.headers)
    assert r.status_code == 204, r.text
    assert flow.computer.did("remove")[0]["discard"] is True
    assert (await now(client, flow, agent))["agent"]["worktree"] is None
    await prompt(client, flow, agent)
    assert len(flow.computer.did("open")) == 2


async def test_switching_it_off_or_moving_leaves_the_copy(client, flow, monkeypatch):
    ScriptedModel(monkeypatch, reply("a"), reply("b"))
    agent = await add(client, flow)
    await prompt(client, flow, agent)

    async def change(expect=200, mode="autonomous", **place):
        settings = agent_settings(flow, mode, agent=place)
        r = await client.patch(
            f"/api/v1/cli/sessions/{agent['id']}", headers=flow.headers, json={"settings": settings}
        )
        assert r.status_code == expect, r.text
        return r.json()

    # another mode is no reason to leave it, chat included
    assert (await change(mode="plan", worktree=True))["agent"]["worktree"]
    assert (await change(mode="chat", worktree=True))["agent"]["worktree"]
    assert flow.computer.did("remove") == []
    # its work can't be saved: the setting stays as it was, with the reason
    flow.computer.refuse("remove", "Add node_modules to .gitignore")
    assert "node_modules" in (await change(409, worktree=False))["error"]["message"]
    assert (await now(client, flow, agent))["settings"]["agent"]["worktree"] is True
    del flow.computer.answers["remove"]
    assert (await change(worktree=False))["agent"]["worktree"] is None
    assert flow.computer.did("remove")[-1]["discard"] is False


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("whole_workflow", [False, True])
async def test_deleting_an_agent_removes_its_copy_if_it_can(
    client, flow, monkeypatch, db_session, offline, whole_workflow
):
    ScriptedModel(monkeypatch, reply("Done."))
    agent = await add(client, flow)
    await prompt(client, flow, agent)
    if offline:
        flow.node.status = NodeStatus.OFFLINE
        await db_session.commit()
    what = f"workspaces/{flow.workspace}" if whole_workflow else f"sessions/{agent['id']}"
    r = await client.delete(f"/api/v1/cli/{what}", headers=flow.headers)
    assert r.status_code == 204, r.text
    assert [b["discard"] for b in flow.computer.did("remove")] == ([] if offline else [False])


async def test_a_copy_is_its_owners_only(client, flow, monkeypatch):
    ScriptedModel(monkeypatch, reply("Done."))
    agent = await add(client, flow)
    await prompt(client, flow, agent)
    other = bearer(await login(client, ADMIN_EMAIL))
    url = f"/api/v1/cli/sessions/{agent['id']}/copy"
    for method, path in (("GET", url), ("POST", f"{url}/merge"), ("DELETE", url)):
        r = await client.request(method, path, headers=other)
        assert r.status_code == 404, r.text
    assert flow.computer.did("merge") == flow.computer.did("remove") == []


async def test_an_agent_at_work_is_not_merged(client, flow, monkeypatch):
    ScriptedModel(monkeypatch, reply("", [("c1", "delete_file", {"path": "x"})]))
    agent = await add(client, flow)
    await prompt(client, flow, agent)  # it waits for an approval now
    url = f"/api/v1/cli/sessions/{agent['id']}/copy"
    assert (await client.get(url, headers=flow.headers)).status_code == 200
    assert (await client.post(f"{url}/merge", headers=flow.headers)).status_code == 409
    assert (await client.delete(url, headers=flow.headers)).status_code == 409


def test_branch_names():
    some = uuid.UUID(int=0xABCDEF << 104)
    assert worktrees.branch_name("My Shop!", "UI / UX", some) == "lycosa/my-shop/ui-ux-abcdef"
    assert worktrees.branch_name("متجر", "المخطط", some) == "lycosa/متجر/المخطط-abcdef"
    assert worktrees.branch_name("..", "_", some) == "lycosa/agent/agent-abcdef"
