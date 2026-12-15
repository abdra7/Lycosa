"""Agent loop (ADR-047) inside CLI sessions (Sprint 17 §13): modes, approvals,
execution on the node, stop, rollback and ownership. The model is scripted
and the node's agent is mocked with respx; nothing leaves the test process."""

import hashlib
import hmac
import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime
from app.llm.types import FinishReason, LLMResponse, ToolCall
from app.models import AuditLog
from app.models.agent_session import AgentApproval
from tests.conftest import ADMIN_EMAIL, OPERATOR_EMAIL, bearer, login, make_node
from tests.llm_helpers import make_account

AGENT = "http://box:8010"
NODE_TOKEN = "test-agent-token-0123456789abcdef"
WS = "/home/me/lab"
TOOLS = {
    "workspaces": [WS],
    "tools": [
        {
            "id": "read_file",
            "risk": "read",
            "description": "read",
            "parameters": {"type": "object"},
        },
        {
            "id": "list_directory",
            "risk": "read",
            "description": "list",
            "parameters": {"type": "object"},
        },
        {
            "id": "create_file",
            "risk": "write",
            "description": "create",
            "parameters": {"type": "object"},
        },
        {
            "id": "delete_file",
            "risk": "destructive",
            "description": "delete",
            "parameters": {"type": "object"},
        },
    ],
    "commands": {"available": False},
}


def reply(text="", calls=()):
    return LLMResponse(
        content=text,
        tool_calls=[ToolCall(id=i, name=n, arguments=a) for i, n, a in calls],
        finish_reason=FinishReason.TOOL_CALLS if calls else FinishReason.STOP,
        provider="ollama",
        model="qwen",
    )


class ScriptedModel:
    def __init__(self, monkeypatch, *replies):
        self.replies = list(replies)
        self.requests = []
        monkeypatch.setattr(runtime.gateway, "generate", self.generate)

    async def generate(self, db, ctx, request, targets):
        self.requests.append(request)
        if not self.replies:
            return SimpleNamespace(response=reply("done"))
        return SimpleNamespace(response=self.replies.pop(0))


@pytest.fixture
async def setup(client, users, db_session):
    node = await make_node(db_session, "box")
    account = await make_account(
        db_session,
        "ollama",
        owner=users["operator"].id,
        base_url="http://llm.lan:11434",
        key=None,
        is_local=True,
    )
    await db_session.commit()
    headers = bearer(await login(client, OPERATOR_EMAIL))
    workspace = await client.post("/api/v1/cli/workspaces", headers=headers, json={"name": "Lab"})
    assert workspace.status_code == 201, workspace.text
    return SimpleNamespace(
        node=node, account=account, headers=headers, workspace=workspace.json()["id"], cli={}
    )


def tool_result(call_id, tool, status="succeeded", **extra):
    return {
        "call_id": call_id,
        "tool": tool,
        "status": status,
        "result": {"ok": True},
        "affected_paths": [{"path": "x.txt", "change": "created"}],
        "checkpoint_id": "a" * 32,
        **extra,
    }


def agent_settings(s, mode="agent", account_id=None, cloud_consent=False, **overrides):
    settings = {
        "llm_account_id": str(account_id or s.account.id),
        "model": "qwen",
        "agent": {
            "mode": mode,
            "node_id": str(s.node.id),
            "workspace": WS,
            "cloud_consent": cloud_consent,
        },
    }
    agent = overrides.pop("agent", {})
    settings.update(overrides)
    settings["agent"].update(agent)
    return settings


async def new_session(client, s, mock, mode="agent", **overrides):
    """A CLI session in a tool mode. .json()["id"] is its agent session."""
    mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
    response = await client.post(
        f"/api/v1/cli/workspaces/{s.workspace}/sessions",
        headers=s.headers,
        json={"name": "Lab", "settings": agent_settings(s, mode, **overrides)},
    )
    body = response.json()
    if response.status_code == 201 and body.get("agent"):
        s.cli[body["agent"]["session_id"]] = body["id"]
        body = {**body, "id": body["agent"]["session_id"], "cli": body["id"]}
    return SimpleNamespace(status_code=response.status_code, text=response.text, json=lambda: body)


async def say(client, s, session_id, text="do it"):
    response = await client.post(
        f"/api/v1/cli/sessions/{s.cli[session_id]}/agent/messages",
        headers=s.headers,
        json={"prompt": text},
    )
    assert response.status_code == 202, response.text
    await runtime.wait(uuid.UUID(session_id))


async def state(client, s, session_id):
    session = (await client.get(f"/api/v1/agent/sessions/{session_id}", headers=s.headers)).json()
    events = (
        await client.get(f"/api/v1/agent/sessions/{session_id}/events", headers=s.headers)
    ).json()
    return session, events


# --- creating sessions ------------------------------------------------------------


async def test_workspace_must_be_one_the_owner_allowed(client, setup):
    with respx.mock(assert_all_called=False) as mock:
        response = await new_session(client, setup, mock, workspace="/etc")
    assert response.status_code == 422


async def test_tools_off_on_the_node_is_explained(client, setup):
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(404))
        response = await client.post(
            f"/api/v1/cli/workspaces/{setup.workspace}/sessions",
            headers=setup.headers,
            json={"name": "Lab", "settings": agent_settings(setup)},
        )
    assert response.status_code == 409 and "LYCOSA_WORKSPACE_ROOTS" in response.text


async def test_cloud_models_need_explicit_consent(client, users, db_session, setup):
    cloud = await make_account(db_session, "openai", owner=users["operator"].id)
    await db_session.commit()
    with respx.mock(assert_all_called=False) as mock:
        denied = await new_session(client, setup, mock, account_id=cloud.id)
        allowed = await new_session(client, setup, mock, account_id=cloud.id, cloud_consent=True)
    assert denied.status_code == 422 and "cloud" in denied.text
    assert allowed.status_code == 201


# --- running ----------------------------------------------------------------------


async def test_autonomous_writes_run_and_results_go_back_to_the_model(
    client, setup, monkeypatch, db_session
):
    model = ScriptedModel(
        monkeypatch,
        reply("Creating it.", [("c1", "create_file", {"path": "x.txt", "content": "hi"})]),
        reply("Created x.txt."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c1", "create_file"))
        )
        await say(client, setup, sid, "make x.txt")
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle", session
    assert [e["kind"] for e in events] == [
        "user",
        "assistant",
        "tool_call",
        "tool_result",
        "assistant",
        "finish",
    ]
    sent = json.loads(execute.calls.last.request.content)
    assert sent == {
        "call_id": "c1",
        "tool": "create_file",
        "arguments": {"path": "x.txt", "content": "hi"},
        "workspace": WS,
    }
    assert execute.calls.last.request.headers["X-Agent-Token"] == NODE_TOKEN
    # the model saw the real tool result on its second turn
    second = model.requests[1]
    tool_msg = second.messages[-1]
    assert tool_msg.role == "tool" and tool_msg.tool_call_id == "c1"
    assert json.loads(tool_msg.content)["status"] == "succeeded"
    assert {t.name for t in model.requests[0].tools} == {
        "read_file",
        "list_directory",
        "create_file",
        "delete_file",
    }
    assert (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "agent.tool.execute")))
        .scalars()
        .first()
    )


async def test_agent_mode_waits_for_approval_then_runs(client, setup, monkeypatch):
    ScriptedModel(
        monkeypatch,
        reply("", [("c1", "create_file", {"path": "a.txt", "content": "1"})]),
        reply("Done."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="agent")).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c1", "create_file"))
        )
        await say(client, setup, sid)
        session, events = await state(client, setup, sid)
        assert session["status"] == "awaiting_approval"
        assert not execute.called  # nothing ran before the user said yes
        request = next(e for e in events if e["kind"] == "approval_requested")["payload"]
        assert request["tool"] == "create_file" and request["arguments"]["path"] == "a.txt"
        decided = await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{request['approval_id']}",
            headers=setup.headers,
            json={"decision": "approve"},
        )
        assert decided.status_code == 200, decided.text
        await runtime.wait(uuid.UUID(sid))
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and execute.call_count == 1
    assert "approval" not in json.loads(
        execute.calls.last.request.content
    )  # write, not destructive


async def test_rejected_action_never_runs_and_the_model_is_told(client, setup, monkeypatch):
    model = ScriptedModel(
        monkeypatch,
        reply("", [("c1", "create_file", {"path": "a.txt", "content": "1"})]),
        reply("Understood, I will not create it."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="agent")).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute")
        await say(client, setup, sid)
        _, events = await state(client, setup, sid)
        approval_id = next(e for e in events if e["kind"] == "approval_requested")["payload"][
            "approval_id"
        ]
        await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{approval_id}",
            headers=setup.headers,
            json={"decision": "reject"},
        )
        await runtime.wait(uuid.UUID(sid))
    session, _ = await state(client, setup, sid)
    assert session["status"] == "idle" and not execute.called
    told = model.requests[1].messages[-1]
    assert told.role == "tool" and "rejected" in told.content


async def test_destructive_call_carries_a_signature_for_exactly_that_call(
    client, setup, monkeypatch
):
    ScriptedModel(
        monkeypatch, reply("", [("d1", "delete_file", {"path": "old.txt"})]), reply("Deleted.")
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("d1", "delete_file"))
        )
        await say(client, setup, sid)
        session, events = await state(client, setup, sid)
        assert session["status"] == "awaiting_approval"  # deletes always ask, even autonomous
        approval_id = next(e for e in events if e["kind"] == "approval_requested")["payload"][
            "approval_id"
        ]
        await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{approval_id}",
            headers=setup.headers,
            json={"decision": "approve"},
        )
        await runtime.wait(uuid.UUID(sid))
    body = json.loads(execute.calls.last.request.content)
    args_hash = hashlib.sha256(
        json.dumps({"path": "old.txt"}, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    message = f"lycosa-approval:v1|d1|delete_file|{args_hash}|{WS}|{body['approval']['expires_at']}"
    expected = hmac.new(NODE_TOKEN.encode(), message.encode(), hashlib.sha256).hexdigest()
    assert body["approval"]["signature"] == expected  # the agent's own verification format


async def test_plan_mode_never_exposes_or_runs_writes(client, setup, monkeypatch):
    model = ScriptedModel(
        monkeypatch,
        reply("", [("c1", "create_file", {"path": "a.txt", "content": "1"})]),
        reply("Here is the plan."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute")
        await say(client, setup, sid)
    _, events = await state(client, setup, sid)
    assert {t.name for t in model.requests[0].tools} == {"read_file", "list_directory"}
    assert any(e["kind"] == "tool_denied" for e in events) and not execute.called


async def test_chat_mode_has_no_agent_and_never_contacts_the_node(client, setup):
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(client, setup, mock, mode="chat")
        tools_route = mock.get(f"{AGENT}/tools")
        assert created.status_code == 201 and created.json()["agent"] is None
        refused = await client.post(
            f"/api/v1/cli/sessions/{created.json()['id']}/agent/messages",
            headers=setup.headers,
            json={"prompt": "hi"},
        )
    assert refused.status_code == 409 and "chat mode" in refused.text
    assert not tools_route.called


async def test_stop_while_waiting_cancels_the_approval(client, setup, monkeypatch):
    ScriptedModel(monkeypatch, reply("", [("c1", "create_file", {"path": "a", "content": ""})]))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="agent")).json()["id"]
        await say(client, setup, sid)
        _, events = await state(client, setup, sid)
        approval_id = next(e for e in events if e["kind"] == "approval_requested")["payload"][
            "approval_id"
        ]
        stopped = await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        assert stopped.json()["status"] == "stopped"
        late = await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{approval_id}",
            headers=setup.headers,
            json={"decision": "approve"},
        )
    assert late.status_code == 409


async def test_step_budget_ends_a_runaway_loop(client, setup, monkeypatch):
    monkeypatch.setattr(runtime, "MAX_ITERATIONS", 3)
    ScriptedModel(
        monkeypatch, *[reply("", [(f"r{i}", "read_file", {"path": "x"})]) for i in range(10)]
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("r", "read_file"))
        )
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert session["status"] == "failed" and "3 steps" in session["last_error"]


async def test_sessions_are_private_to_their_owner(client, setup):
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
    admin = bearer(await login(client, ADMIN_EMAIL))
    assert (await client.get(f"/api/v1/agent/sessions/{sid}", headers=admin)).status_code == 404
    for path in ("events", "stop"):
        method = "GET" if path == "events" else "POST"
        url = f"/api/v1/agent/sessions/{sid}/{path}"
        assert (await client.request(method, url, headers=admin)).status_code == 404
    sneak = await client.post(
        f"/api/v1/cli/sessions/{setup.cli[sid]}/agent/messages",
        headers=admin,
        json={"prompt": "hi"},
    )
    assert sneak.status_code == 404


async def test_rollback_goes_to_the_node(client, setup):
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        undo = mock.post(f"{AGENT}/tools/rollback").mock(
            return_value=httpx.Response(
                200, json={"restored": ["x.txt"], "removed": [], "conflicts": []}
            )
        )
        response = await client.post(
            f"/api/v1/agent/sessions/{sid}/rollback",
            headers=setup.headers,
            json={"checkpoint_id": "b" * 32},
        )
    assert response.status_code == 200 and response.json()["restored"] == ["x.txt"]
    assert json.loads(undo.calls.last.request.content) == {
        "workspace": WS,
        "checkpoint_id": "b" * 32,
    }


async def test_approval_records_bind_the_exact_arguments(client, setup, monkeypatch, db_session):
    ScriptedModel(monkeypatch, reply("", [("c1", "create_file", {"path": "a", "content": "1"})]))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="agent")).json()["id"]
        await say(client, setup, sid)
    record = (await db_session.execute(select(AgentApproval))).scalars().one()
    assert record.args_sha256 == runtime.args_sha256({"path": "a", "content": "1"})
    assert record.status == "pending"
