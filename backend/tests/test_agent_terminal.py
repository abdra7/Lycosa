"""The agent's terminal commands in a CLI session (ADR-049), like Claude Code:
read-only commands run, others ask (Yes / Yes and don't ask again / No with
feedback), deny rules block, Plan mode stays read-only, every command is signed
with the session's working directory, background commands can be listed and
stopped, and Stop cancels a running command on the node."""

import asyncio
import json
import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime
from app.agent_runtime.runtime import sign_approval
from app.models import AgentCommandRule
from tests.test_agent_sessions import (
    AGENT,
    NODE_TOKEN,
    TOOLS,
    WS,
    ScriptedModel,
    agent_settings,
    decide,
    new_session,
    on_node,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
)

COMMAND_TOOLS = {
    **TOOLS,
    "tools": [
        *TOOLS["tools"],
        {
            "id": "run_command",
            "risk": "command",
            "description": "Run a command in a shell",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout": {"type": "integer"},
                    "run_in_background": {"type": "boolean"},
                    "cwd": {"type": "string"},
                },
                "required": ["command"],
            },
        },
        {"id": "read_command_output", "risk": "control", "description": "read", "parameters": {}},
        {"id": "stop_command", "risk": "control", "description": "stop", "parameters": {}},
    ],
    "commands": {"available": True, "shell": "bash"},
}


NOTHING_ODD = httpx.Response(200, json={"outside": [], "starts": []})


def ran(command, call_id="c1", **arguments):
    return reply("", [(call_id, "run_command", {"command": command, **arguments})])


class Node:
    """The node's agent: records each execute call and answers like the shell.
    `look`: its answer about a command that seems to read only (F-21)."""

    def __init__(
        self, mock, cwd_after=None, output="ok\n", exit_code=0, result=None, look=NOTHING_ODD
    ):
        self.calls, self.looks = [], []
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=COMMAND_TOOLS))

        def looked(request):
            self.looks.append(json.loads(request.content))
            return look

        mock.post(f"{AGENT}/tools/look").mock(side_effect=looked)

        def execute(request):
            body = json.loads(request.content)
            self.calls.append(body)
            value = result or {
                "exit_code": exit_code,
                "output": output,
                "cwd": cwd_after or body["arguments"].get("cwd", "."),
                "cwd_reset": False,
                "timed_out": False,
                "cancelled": False,
            }
            return httpx.Response(
                200,
                json={
                    "call_id": body["call_id"],
                    "tool": body["tool"],
                    "status": "succeeded",
                    "result": value,
                },
            )

        mock.post(f"{AGENT}/tools/execute").mock(side_effect=execute)


async def session(client, s, mock, mode="agent"):
    created = await new_session(client, s, mock, mode=mode)
    assert created.status_code == 201, created.text
    mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=COMMAND_TOOLS))
    return created.json()["id"]


def kinds(events):
    return [e["kind"] for e in events]


async def test_read_only_commands_run_signed_in_the_sessions_folder(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    model = ScriptedModel(monkeypatch, ran("cd src && ls -la"), ran("pwd", "c2"), reply("Done."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        node = Node(mock, cwd_after="src")
        await say(client, setup, sid, "look around")
    current, events = await state(client, setup, sid)
    assert current["status"] == "idle" and "approval_requested" not in kinds(events)
    first, second = node.calls
    assert first["arguments"] == {"command": "cd src && ls -la", "cwd": "."}
    assert second["arguments"]["cwd"] == "src"  # the folder persists between commands
    expected = sign_approval(
        NODE_TOKEN,
        call_id=on_node(sid, "c1"),
        tool="run_command",
        arguments=first["arguments"],
        workspace=WS,
        expires_at=first["approval"]["expires_at"],
    )
    assert first["approval"]["signature"] == expected
    schema = next(t for t in model.requests[0].tools if t.name == "run_command").parameters
    assert "cwd" not in schema["properties"]  # Lycosa sets it, not the model
    result = next(e for e in events if e["kind"] == "tool_result")["payload"]
    assert result["command"]["output"] == "ok\n" and result["command"]["exit_code"] == 0


async def test_other_commands_ask_and_dont_ask_again_saves_a_rule(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    ScriptedModel(
        monkeypatch,
        ran("npm run build && ls"),
        reply("Built."),
        ran("npm run test", "c2"),
        reply("Tested."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        node = Node(mock)
        await say(client, setup, sid, "build it")
        current, events = await state(client, setup, sid)
        assert current["status"] == "awaiting_approval" and node.calls == []
        asked = next(e for e in events if e["kind"] == "approval_requested")["payload"]
        assert asked["suggestions"] == ["npm run *"] and asked["cwd"] == "."
        assert asked["parts"] == ["npm run build", "ls"]
        decided = await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{asked['approval_id']}",
            headers=setup.headers,
            json={"decision": "approve", "remember": True},
        )
        assert decided.status_code == 200, decided.text
        await runtime.wait(uuid.UUID(sid))
        assert len(node.calls) == 1
        await say(client, setup, sid, "now test")  # matches the saved rule: no prompt
    current, events = await state(client, setup, sid)
    assert current["status"] == "idle" and len(node.calls) == 2
    assert kinds(events).count("approval_requested") == 1
    rules = (await db_session.scalars(select(AgentCommandRule))).all()
    assert [(r.kind, r.pattern, r.workspace) for r in rules] == [("allow", "npm run *", WS)]
    listed = await client.get(f"/api/v1/agent/sessions/{sid}/rules", headers=setup.headers)
    assert [r["pattern"] for r in listed.json()] == ["npm run *"]


async def test_no_with_feedback_tells_the_agent_what_to_do_instead(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    model = ScriptedModel(monkeypatch, ran("rm -rf build"), reply("OK, I will use clean."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        node = Node(mock)
        await say(client, setup, sid)
        _, events = await state(client, setup, sid)
        asked = next(e for e in events if e["kind"] == "approval_requested")["payload"]
        await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{asked['approval_id']}",
            headers=setup.headers,
            json={"decision": "reject", "feedback": "use npm run clean instead"},
        )
        await runtime.wait(uuid.UUID(sid))
    assert node.calls == []
    told = model.requests[1].messages[-1]
    assert told.role == "tool" and "use npm run clean instead" in told.text()


async def test_deny_rules_block_any_part(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(monkeypatch, ran("ls && git push origin main"), reply("Blocked."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        node = Node(mock)
        added = await client.post(
            f"/api/v1/agent/sessions/{sid}/rules",
            headers=setup.headers,
            json={"kind": "deny", "pattern": "git push *"},
        )
        assert added.status_code == 201
        await say(client, setup, sid)
    _, events = await state(client, setup, sid)
    assert node.calls == [] and "tool_denied" in kinds(events)
    assert "git push" in model.requests[1].messages[-1].text()


async def test_plan_mode_runs_only_read_only_commands(client, setup, monkeypatch):  # noqa: F811
    ScriptedModel(monkeypatch, ran("git status"), ran("npm test", "c2"), reply("Plan: …"))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock, mode="plan")
        node = Node(mock)
        await say(client, setup, sid)
    current, events = await state(client, setup, sid)
    assert current["status"] == "idle" and "approval_requested" not in kinds(events)
    assert [c["arguments"]["command"] for c in node.calls] == ["git status"]
    assert "tool_denied" in kinds(events)


ODD = {
    "a link that leads out": {"outside": ["link.txt"], "starts": []},
    "a repository that names a program": {"outside": [], "starts": ["core.fsmonitor"]},
}


@pytest.mark.parametrize("odd", ODD.values(), ids=ODD)
async def test_what_the_text_of_a_command_cant_show_is_asked(client, setup, monkeypatch, odd):  # noqa: F811
    command = "cd src && cat link.txt && git status"
    ScriptedModel(monkeypatch, ran(command), reply("Done."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        node = Node(mock, look=httpx.Response(200, json=odd))
        await say(client, setup, sid)
        current, events = await state(client, setup, sid)
        assert current["status"] == "awaiting_approval" and node.calls == []
        asked = next(e for e in events if e["kind"] == "approval_requested")["payload"]
        assert "link" in asked["reason"] or "core.fsmonitor" in asked["reason"]
        assert asked["suggestions"] == []  # a rule about the text would hide it again
        await decide(client, setup, sid, decision="approve")
    assert [c["arguments"]["command"] for c in node.calls] == [command]
    assert node.looks[0] == {
        "workspace": WS,
        "folders": [".", "src"],
        "paths": ["src", "link.txt"],
        "git": True,
    }


@pytest.mark.parametrize("odd", ODD.values(), ids=ODD)
async def test_plan_mode_refuses_it(client, setup, monkeypatch, odd):  # noqa: F811
    model = ScriptedModel(monkeypatch, ran("cat link.txt"), reply("Plan: …"))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock, mode="plan")
        node = Node(mock, look=httpx.Response(200, json=odd))
        await say(client, setup, sid)
    _, events = await state(client, setup, sid)
    assert node.calls == [] and "tool_denied" in kinds(events)
    assert "Plan mode only reads in its folder" in model.requests[1].messages[-1].text()


@pytest.mark.parametrize(
    ("answer", "asks"),
    [
        (httpx.Response(404), False),  # an agent from before this check
        (httpx.Response(500), True),
        (httpx.Response(200, json={"odd": 1}), True),
    ],
)
async def test_without_an_answer_about_its_files_it_asks(client, setup, monkeypatch, answer, asks):  # noqa: F811
    ScriptedModel(monkeypatch, ran("cat notes.txt"), reply("Done."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        node = Node(mock, look=answer)
        await say(client, setup, sid)
    current, _ = await state(client, setup, sid)
    assert (current["status"] == "awaiting_approval") is asks and (node.calls == []) is asks


async def test_background_commands_are_listed_and_stoppable(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    ScriptedModel(monkeypatch, ran("npm run dev", run_in_background=True), reply("Started."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
        added = await client.post(
            f"/api/v1/agent/sessions/{sid}/rules",
            headers=setup.headers,
            json={"kind": "allow", "pattern": "npm run *"},
        )
        assert added.status_code == 201
        node = Node(mock, result={"task_id": "bg-0123456789ab", "status": "running"})
        await say(client, setup, sid)
        mock.post(f"{AGENT}/tools/background").mock(
            return_value=httpx.Response(
                200,
                json={"tasks": [{"task_id": "bg-0123456789ab", "status": "running"}]},
            )
        )
        listed = await client.get(f"/api/v1/agent/sessions/{sid}/commands", headers=setup.headers)
        stopped = await client.post(
            f"/api/v1/agent/sessions/{sid}/commands/bg-0123456789ab/stop", headers=setup.headers
        )
        unknown = await client.post(
            f"/api/v1/agent/sessions/{sid}/commands/bg-ffffffffffff/stop", headers=setup.headers
        )
    assert listed.json() == [
        {"task_id": "bg-0123456789ab", "command": "npm run dev", "status": "running"}
    ]
    assert stopped.status_code == 200 and node.calls[-1]["tool"] == "stop_command"
    assert unknown.status_code == 404


async def test_stop_cancels_a_running_command_on_the_node(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    ScriptedModel(monkeypatch, ran("sleep 600"), reply("never"))
    running, release = asyncio.Event(), asyncio.Event()
    cancelled = []

    async def execute(request):
        running.set()
        await release.wait()
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "call_id": body["call_id"],
                "tool": "run_command",
                "status": "succeeded",
                "result": {"exit_code": -9, "output": "", "cancelled": True, "cwd": "."},
            },
        )

    def cancel(request):
        cancelled.append(json.loads(request.content)["call_id"])
        release.set()
        return httpx.Response(200, json={"cancelled": True})

    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock, mode="agent")
        await client.post(
            f"/api/v1/agent/sessions/{sid}/rules",
            headers=setup.headers,
            json={"kind": "allow", "pattern": "sleep *"},
        )
        mock.post(f"{AGENT}/tools/execute").mock(side_effect=execute)
        mock.post(f"{AGENT}/tools/cancel").mock(side_effect=cancel)
        response = await client.post(
            f"/api/v1/cli/sessions/{setup.cli[sid]}/agent/messages",
            headers=setup.headers,
            json={"prompt": "wait"},
        )
        assert response.status_code == 202
        await asyncio.wait_for(running.wait(), 5)
        stopped = await asyncio.wait_for(
            client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers), 15
        )
        await runtime.wait(uuid.UUID(sid))
    assert stopped.status_code == 200 and cancelled == [on_node(sid, "c1")]
    current, events = await state(client, setup, sid)
    assert current["status"] == "stopped"
    assert kinds(events)[-3:] == ["tool_call", "tool_result", "stopped"]


async def test_rules_need_the_star_after_the_command(client, setup):  # noqa: F811
    with respx.mock(assert_all_called=False) as mock:
        sid = await session(client, setup, mock)
    bad = await client.post(
        f"/api/v1/agent/sessions/{sid}/rules",
        headers=setup.headers,
        json={"kind": "allow", "pattern": "* rm"},
    )
    assert bad.status_code == 422
    added = await client.post(
        f"/api/v1/agent/sessions/{sid}/rules",
        headers=setup.headers,
        json={"kind": "allow", "pattern": "pytest *"},
    )
    rule = added.json()[0]["id"]
    gone = await client.delete(f"/api/v1/agent/sessions/{sid}/rules/{rule}", headers=setup.headers)
    assert gone.status_code == 204
    assert (
        await client.get(f"/api/v1/agent/sessions/{sid}/rules", headers=setup.headers)
    ).json() == []
    other = agent_settings(setup)
    assert other["agent"]["workspace"] == WS


@pytest.mark.parametrize("mode", ["plan", "agent", "autonomous"])
async def test_a_command_is_judged_by_the_shell_that_runs_it(
    client,
    setup,  # noqa: F811
    monkeypatch,
    mode,
):
    """F-57: on Windows without Git Bash the computer says "powershell", and that was lost
    before the first command. `\\;` is one character more for bash, and the end of a command
    for PowerShell: this one deleted a file without a question."""
    listing = {**COMMAND_TOOLS, "commands": {"available": True, "shell": "powershell"}}
    command = {"command": r"cat a.txt\;Remove-Item b.txt"}
    ScriptedModel(monkeypatch, reply("", [("c1", "run_command", command)]), reply("ok"))
    with respx.mock(assert_all_called=False) as mock:
        made = await new_session(client, setup, mock, mode=mode)
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=listing))
        mock.post(f"{AGENT}/tools/look").respond(200, json={"outside": [], "starts": []})
        ran = mock.post(f"{AGENT}/tools/execute").respond(200, json={"status": "succeeded"})
        await say(client, setup, made.json()["id"])
        session, events = await state(client, setup, made.json()["id"])
    assert not ran.called
    if mode == "plan":
        assert [e for e in events if e["kind"] == "tool_denied"]
    else:
        assert session["status"] == "awaiting_approval"
        asked = next(e["payload"] for e in events if e["kind"] == "approval_requested")
        assert asked["shell"] == "powershell"
