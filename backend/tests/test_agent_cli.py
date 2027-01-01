"""The agent inside CLI sessions (Sprint 17 §13): the Claude plan and other
models without native tools act through prompt-JSON, with the same policy,
approvals and audit; settings rules; and the CLI/agent busy checks.

The node's agent is mocked with respx. One test runs the real Claude
subscription adapter against a mocked /claude/complete; the others script
the gateway."""

import json
import uuid
from types import SimpleNamespace

import httpx
import respx
from sqlalchemy import func, select

from app.agent_runtime import runtime
from app.llm.errors import InvalidRequestError, UnsupportedCapabilityError
from app.llm.routing import Target
from app.models import AgentEvent, AgentSession, CliSession, LLMProviderAccount
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.llm_helpers import make_account
from tests.test_agent_sessions import (
    AGENT,
    TOOLS,
    ScriptedModel,
    agent_settings,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
    tool_result,
)

CREATE = '{"tool": "create_file", "arguments": {"path": "x.txt", "content": "hi"}}'


def ndjson(*events: dict) -> bytes:
    return "".join(json.dumps(e) + "\n" for e in events).encode()


def claude_text(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        content=ndjson(
            {"type": "start", "model": "claude-sonnet-5-5"},
            {"type": "text", "text": text},
            {"type": "usage", "input_tokens": 10, "output_tokens": 5},
            {"type": "finish", "reason": "stop", "model": "claude-sonnet-5-5"},
        ),
    )


async def claude_account(client, s, db_session):
    s.node.hardware_profile = {
        **(s.node.hardware_profile or {}),
        "extra": {"agent_capabilities": {"claude_subscription": True}},
    }
    await db_session.commit()
    response = await client.post(
        "/api/v1/llm/accounts",
        headers=s.headers,
        json={"provider": "claude_subscription", "label": "My Claude", "node_id": str(s.node.id)},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def plan_account(db_session, s):
    """A Claude plan account for scripted-gateway tests (no node call)."""
    return await make_account(
        db_session, "claude_subscription", owner=s.account.owner_user_id, key=None
    )


async def plan_session(client, s, mock, db_session, mode="autonomous"):
    account = await plan_account(db_session, s)
    created = await new_session(
        client, s, mock, mode=mode, account_id=account.id, cloud_consent=True, model="default"
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def kinds(events):
    return [e["kind"] for e in events]


# --- the Claude plan through prompt-JSON (real adapter) -----------------------------


async def test_claude_plan_acts_through_prompt_json(client, setup, db_session):  # noqa: F811
    account_id = await claude_account(client, setup, db_session)
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(
            client,
            setup,
            mock,
            mode="autonomous",
            account_id=account_id,
            cloud_consent=True,
            model="default",
        )
        assert created.status_code == 201, created.text
        sid = created.json()["id"]
        complete = mock.post(f"{AGENT}/claude/complete").mock(
            side_effect=[claude_text(CREATE), claude_text("Created x.txt.")]
        )
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            side_effect=lambda request: httpx.Response(
                200,
                json=tool_result(json.loads(request.content)["call_id"], "create_file"),
            )
        )
        await say(client, setup, sid, "make x.txt")
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle", session
    assert kinds(events) == [
        "user",
        "tool_mode",
        "tool_call",
        "tool_result",
        "assistant",
        "finish",
    ]
    sent = json.loads(execute.calls.last.request.content)
    assert sent["tool"] == "create_file" and sent["call_id"].startswith("pj-")
    assert sent["arguments"] == {"path": "x.txt", "content": "hi"}
    first = json.loads(complete.calls[0].request.content)
    assert "tools" not in first  # Claude Code's own tools stay off
    system = first["messages"][0]
    assert system["role"] == "system" and "Available tools" in system["content"]
    assert "- create_file:" in system["content"] and "delete_file" in system["content"]
    second = json.loads(complete.calls[1].request.content)["messages"]
    assert second[-2] == {"role": "assistant", "content": json.dumps(json.loads(CREATE))}
    assert second[-1]["role"] == "user"
    assert second[-1]["content"].startswith("Result of create_file (call pj-")


async def test_claude_plan_still_asks_before_changes_in_agent_mode(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    ScriptedModel(monkeypatch, reply(CREATE), reply("Done."))
    with respx.mock(assert_all_called=False) as mock:
        sid = await plan_session(client, setup, mock, db_session, mode="agent")
        execute = mock.post(f"{AGENT}/tools/execute")
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert session["status"] == "awaiting_approval" and not execute.called
    request = next(e for e in events if e["kind"] == "approval_requested")["payload"]
    assert request["tool"] == "create_file" and request["arguments"]["path"] == "x.txt"


# --- repairs, refusals and the downgrade ------------------------------------------


async def test_a_malformed_reply_is_repaired_and_never_run(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    model = ScriptedModel(
        monkeypatch,
        reply(f"Sure! ```json\n{CREATE}\n```"),
        reply(CREATE),
        reply("Created."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = await plan_session(client, setup, mock, db_session)
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c", "create_file"))
        )
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and execute.call_count == 1
    assert "tool_repair" in kinds(events)
    repair = model.requests[1].messages
    assert repair[-2].role == "assistant" and "```json" in repair[-2].text()
    assert repair[-1].role == "user" and "Nothing was run" in repair[-1].text()
    assert all(not r.tools for r in model.requests)  # no native tool specs on this route


async def test_too_many_repairs_runs_nothing_and_a_second_time_drops_to_chat(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    bad = [reply(f"I will run it now: {CREATE}") for _ in range(6)]
    ScriptedModel(monkeypatch, *bad)
    with respx.mock(assert_all_called=False) as mock:
        sid = await plan_session(client, setup, mock, db_session)
        execute = mock.post(f"{AGENT}/tools/execute")
        await say(client, setup, sid)
        session, events = await state(client, setup, sid)
        assert session["status"] == "failed" and "after 2 repairs" in session["last_error"]
        assert session["mode"] == "autonomous"
        assert kinds(events).count("tool_repair") == 2
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert not execute.called
    assert session["status"] == "failed" and "Chat mode" in session["last_error"]
    assert session["mode"] == "chat" and "downgraded" in kinds(events)
    cli = await db_session.get(CliSession, uuid.UUID(setup.cli[sid]))
    await db_session.refresh(cli)
    assert cli.settings["agent"]["mode"] == "chat"  # the CLI card shows Chat again


async def test_unknown_tool_is_denied_and_the_model_is_told(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    model = ScriptedModel(
        monkeypatch,
        reply('{"tool": "run_shell", "arguments": {"cmd": "rm -rf ~"}}'),
        reply("I cannot run commands."),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = await plan_session(client, setup, mock, db_session)
        execute = mock.post(f"{AGENT}/tools/execute")
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and not execute.called
    assert "tool_denied" in kinds(events)
    told = model.requests[1].messages[-1]
    assert told.role == "user" and "not available" in told.text()


async def test_native_refusal_switches_the_session_to_prompt_json(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    seen = []

    async def generate(db, ctx, request, targets):
        seen.append(request)
        if request.tools:
            raise UnsupportedCapabilityError("no tools for this model", provider="ollama")
        text = CREATE if len(seen) == 2 else "Created."
        return SimpleNamespace(response=reply(text))

    monkeypatch.setattr(runtime.gateway, "generate", generate)
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c", "create_file"))
        )
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and execute.call_count == 1
    assert seen[0].tools and not seen[1].tools and "Available tools" in seen[1].system
    assert "tool_mode" in kinds(events)


async def test_plan_accounts_get_a_smaller_step_budget(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    read = '{"tool": "read_file", "arguments": {"path": "x"}}'
    ScriptedModel(monkeypatch, *[reply(read) for _ in range(30)])
    with respx.mock(assert_all_called=False) as mock:
        sid = await plan_session(client, setup, mock, db_session)
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("r", "read_file"))
        )
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert session["status"] == "failed" and "12 steps" in session["last_error"]
    assert execute.call_count == 12


# --- routes ----------------------------------------------------------------------


async def test_a_route_resolves_to_its_account_each_turn(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(monkeypatch, reply("Hi."))
    purposes = []

    async def resolve(db, actor, purpose, *, requires_privacy=False):
        purposes.append(purpose)
        return [Target(setup.account, "qwen-coder")]

    monkeypatch.setattr(runtime.routing, "resolve", resolve)
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(
            client, setup, mock, llm_account_id=None, route="auto", cloud_consent=True
        )
        assert created.status_code == 201, created.text
        await say(client, setup, created.json()["id"])
    assert purposes == ["coding"] and model.requests[0].model == "qwen-coder"


async def test_a_cloud_route_needs_consent_but_a_private_one_does_not(client, setup):  # noqa: F811
    with respx.mock(assert_all_called=False) as mock:
        cloud = await new_session(client, setup, mock, llm_account_id=None, route="coding")
        private = await new_session(client, setup, mock, llm_account_id=None, route="private")
    assert cloud.status_code == 422 and "cloud" in cloud.text
    assert private.status_code == 201, private.text


async def test_a_cloud_target_without_consent_never_gets_workspace_content(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    """Defence in depth: a route that now resolves to a cloud account fails
    the turn before any inference, even though its settings were accepted."""
    model = ScriptedModel(monkeypatch, reply("Hi."))
    cloud = await make_account(db_session, "openai", owner=setup.account.owner_user_id)

    async def resolve(db, actor, purpose, *, requires_privacy=False):
        return [Target(cloud, "gpt")]

    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(client, setup, mock, llm_account_id=None, route="private")
        monkeypatch.setattr(runtime.routing, "resolve", resolve)
        await say(client, setup, created.json()["id"])
    session, _ = await state(client, setup, created.json()["id"])
    assert session["status"] == "failed" and "cloud" in session["last_error"]
    assert model.requests == []


# --- CLI settings and busy rules --------------------------------------------------


async def test_a_tool_mode_without_a_model_says_what_to_choose(client, setup):  # noqa: F811
    with respx.mock(assert_all_called=False) as mock:
        for provider in ("ollama", "anthropic"):  # no computer is chosen to run it
            created = await new_session(client, setup, mock, llm_account_id=None, provider=provider)
            assert created.status_code == 422
            assert "a computer that runs the model itself" in created.text


async def test_a_tool_mode_needs_a_computer_and_folder(client, setup):  # noqa: F811
    response = await client.post(
        f"/api/v1/cli/workspaces/{setup.workspace}/sessions",
        headers=setup.headers,
        json={
            "name": "Lab",
            "settings": {"llm_account_id": str(setup.account.id), "agent": {"mode": "plan"}},
        },
    )
    assert response.status_code == 422 and "workspace folder" in response.text


async def test_tasks_are_refused_in_a_tool_mode(client, setup):  # noqa: F811
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(client, setup, mock, mode="plan")
    response = await client.post(
        f"/api/v1/cli/sessions/{created.json()['cli']}/tasks",
        headers=setup.headers,
        json={"prompt": "hi"},
    )
    assert response.status_code == 409 and "prompts go to its agent" in response.text


async def test_settings_cannot_change_while_the_agent_waits(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    ScriptedModel(monkeypatch, reply("", [("c1", "create_file", {"path": "a", "content": ""})]))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="agent")).json()["id"]
        await say(client, setup, sid)
        path = f"/api/v1/cli/sessions/{setup.cli[sid]}"
        patched = await client.patch(
            path, headers=setup.headers, json={"settings": agent_settings(setup, "plan")}
        )
        again = await client.post(
            path + "/agent/messages", headers=setup.headers, json={"prompt": "more"}
        )
        deleted = await client.delete(path, headers=setup.headers)
    assert patched.status_code == 409 and "agent is working" in patched.text
    assert again.status_code == 409 and deleted.status_code == 409


async def test_switching_modes_keeps_one_agent_and_its_transcript(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    ScriptedModel(monkeypatch, reply("Hello."), reply("Planned."))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="agent")).json()["id"]
        await say(client, setup, sid, "first")
        path = f"/api/v1/cli/sessions/{setup.cli[sid]}"
        chat = await client.patch(
            path, headers=setup.headers, json={"settings": agent_settings(setup, "chat")}
        )
        plan = await client.patch(
            path, headers=setup.headers, json={"settings": agent_settings(setup, "plan")}
        )
        await say(client, setup, sid, "second")
    assert chat.json()["agent"]["mode"] == "chat"
    assert plan.json()["agent"] == {
        "session_id": sid,
        "mode": "plan",
        "status": "idle",
        "asks": None,
        "last_error": None,
        "events": 4,
        # the scripted model gives no counts: one turn is missing from the sum
        "tokens": {
            "prompt": 0,
            "completion": 0,
            "total": 0,
            "estimated": False,
            "uncounted_turns": 1,
        },
        "worktree": None,
    }
    assert (await db_session.scalar(select(func.count()).select_from(AgentSession))) == 1
    _, events = await state(client, setup, sid)
    assert [e["payload"]["text"] for e in events if e["kind"] == "user"] == ["first", "second"]


async def test_changing_the_model_relearns_its_tool_mode(
    client,
    setup,  # noqa: F811
    db_session,
):
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        agent = await db_session.get(AgentSession, uuid.UUID(sid))
        agent.state = {**agent.state, "tool_strategy": "prompt_json", "protocol_failures": 1}
        await db_session.commit()
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        patched = await client.patch(
            f"/api/v1/cli/sessions/{setup.cli[sid]}",
            headers=setup.headers,
            json={"settings": agent_settings(setup, "plan", model="qwen-2")},
        )
    assert patched.status_code == 200, patched.text
    await db_session.refresh(agent)
    assert "tool_strategy" not in agent.state and "protocol_failures" not in agent.state
    assert agent.model == "qwen-2"


async def test_deleting_the_cli_session_deletes_its_agent(
    client,
    setup,  # noqa: F811
    monkeypatch,
    db_session,
):
    ScriptedModel(monkeypatch, reply("Hi."))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        await say(client, setup, sid)
    deleted = await client.delete(f"/api/v1/cli/sessions/{setup.cli[sid]}", headers=setup.headers)
    assert deleted.status_code == 204
    assert await db_session.scalar(select(func.count()).select_from(AgentSession)) == 0
    assert await db_session.scalar(select(func.count()).select_from(AgentEvent)) == 0


async def test_api_keys_cannot_use_tool_modes(client, setup, db_session):  # noqa: F811
    from app.core.security import generate_api_key
    from app.models import ApiKey, Role

    role = (await db_session.execute(select(Role).where(Role.name == "admin"))).scalar_one()
    full_key, prefix, key_hash = generate_api_key()
    db_session.add(ApiKey(key_prefix=prefix, key_hash=key_hash, name="svc", role_id=role.id))
    await db_session.commit()
    key = {"X-API-Key": full_key}
    workspace = (
        await client.post("/api/v1/cli/workspaces", headers=key, json={"name": "K"})
    ).json()
    response = await client.post(
        f"/api/v1/cli/workspaces/{workspace['id']}/sessions",
        headers=key,
        json={"name": "Lab", "settings": agent_settings(setup, "plan")},
    )
    assert response.status_code == 403


async def test_another_user_cannot_see_the_agent_through_the_cli(client, setup):  # noqa: F811
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(client, setup, mock, mode="plan")
    admin = bearer(await login(client, ADMIN_EMAIL))
    workspaces = (await client.get("/api/v1/cli/workspaces", headers=admin)).json()
    assert workspaces == []
    listed = await client.get(f"/api/v1/cli/workspaces/{setup.workspace}/sessions", headers=admin)
    assert listed.status_code == 404
    mine = await client.get(
        f"/api/v1/cli/workspaces/{setup.workspace}/sessions", headers=setup.headers
    )
    assert mine.json()[0]["agent"]["session_id"] == created.json()["id"]


# --- found in the owner's live test (2026-12-15) ----------------------------------


async def test_stop_while_the_model_is_thinking_stops_cleanly(client, setup, monkeypatch):  # noqa: F811
    """Stop used to race the running loop for the next event number and fail
    with a duplicate-key 500, leaving the session 'running'."""
    import asyncio

    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def generate(db, ctx, request, targets):
        calls.append(request)
        started.set()
        await release.wait()
        return SimpleNamespace(response=reply("too late"))

    monkeypatch.setattr(runtime.gateway, "generate", generate)
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        response = await client.post(
            f"/api/v1/cli/sessions/{setup.cli[sid]}/agent/messages",
            headers=setup.headers,
            json={"prompt": "summarize everything"},
        )
        assert response.status_code == 202
        await asyncio.wait_for(started.wait(), 5)
        stopped = await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        release.set()
        await runtime.wait(uuid.UUID(sid))
    assert stopped.status_code == 200, stopped.text
    session, events = await state(client, setup, sid)
    assert session["status"] == "stopped"
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(set(seqs))
    assert kinds(events)[-1] == "stopped" and "assistant" not in kinds(events)
    assert "error" not in kinds(events) and len(calls) == 1


async def test_agent_token_usage_is_counted_for_the_session(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    from app.llm.types import Usage

    def used(response, prompt, completion):
        return response.model_copy(
            update={"usage": Usage(prompt_tokens=prompt, completion_tokens=completion)}
        )

    ScriptedModel(
        monkeypatch,
        used(reply("", [("c1", "read_file", {"path": "a"})]), 1000, 20),
        used(reply("Read it."), 1150, 30),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c1", "read_file"))
        )
        await say(client, setup, sid)
    listed = await client.get(
        f"/api/v1/cli/workspaces/{setup.workspace}/sessions", headers=setup.headers
    )
    session = listed.json()[0]
    whole = {"prompt": 2150, "completion": 50, "total": 2200, "estimated": False}
    assert session["agent"]["tokens"] == session["tokens"] == {**whole, "uncounted_turns": 0}


async def test_stop_during_a_tool_call_still_records_its_result(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    """A tool already running on the node is never cut off: its result (and
    checkpoint) is recorded, then the turn stops before the next step."""
    import asyncio

    in_tool, release = asyncio.Event(), asyncio.Event()
    model = ScriptedModel(
        monkeypatch,
        reply("", [("c1", "create_file", {"path": "a.txt", "content": "1"})]),
        reply("should not be asked"),
    )

    async def execute(request):
        in_tool.set()
        await release.wait()
        return httpx.Response(200, json=tool_result("c1", "create_file"))

    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        mock.post(f"{AGENT}/tools/execute").mock(side_effect=execute)
        response = await client.post(
            f"/api/v1/cli/sessions/{setup.cli[sid]}/agent/messages",
            headers=setup.headers,
            json={"prompt": "make a.txt"},
        )
        assert response.status_code == 202
        await asyncio.wait_for(in_tool.wait(), 5)
        stopping = asyncio.ensure_future(
            client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        )
        await asyncio.sleep(0.3)
        assert not stopping.done()  # waits for the tool, does not cut it off
        release.set()
        stopped = await asyncio.wait_for(stopping, 10)
        await runtime.wait(uuid.UUID(sid))
    assert stopped.status_code == 200, stopped.text
    session, events = await state(client, setup, sid)
    assert session["status"] == "stopped"
    assert kinds(events)[-3:] == ["tool_call", "tool_result", "stopped"]
    assert len(model.requests) == 1


async def test_settings_naming_a_deleted_account_can_still_be_saved(client, setup, db_session):  # noqa: F811
    """PostgreSQL refused the missing account (foreign key), so saving any
    setting of such a session answered 500."""
    with respx.mock(assert_all_called=False) as mock:
        agent_id = await plan_session(client, setup, mock, db_session)
        sid = setup.cli[agent_id]
        cli = await db_session.get(CliSession, uuid.UUID(sid))
        settings = {**cli.settings, "agent": {"mode": "chat"}}
        account = await db_session.get(LLMProviderAccount, uuid.UUID(settings["llm_account_id"]))
        await db_session.delete(account)
        await db_session.commit()
        saved = await client.patch(
            f"/api/v1/cli/sessions/{sid}", headers=setup.headers, json={"settings": settings}
        )
    assert saved.status_code == 200, saved.text
    agent = await db_session.get(AgentSession, uuid.UUID(agent_id), populate_existing=True)
    assert agent.account_id is None


async def test_a_model_without_tools_is_bound_to_the_answer_schema(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    """Ollama can bind any model's answer to a JSON schema: no format to miss."""
    seen = []
    replies = [
        {"tool": "create_file", "arguments": {"path": "a.txt", "content": "hi"}, "answer": ""},
        {"tool": "none", "arguments": {}, "answer": "Created a.txt."},
    ]

    async def generate(db, ctx, request, targets):
        seen.append(request)
        if request.tools:
            raise UnsupportedCapabilityError("no tools for this model", provider="ollama")
        return SimpleNamespace(response=reply(json.dumps(replies[len(seen) - 2])))

    monkeypatch.setattr(runtime.gateway, "generate", generate)
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="autonomous")).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c", "create_file"))
        )
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle", session["last_error"]
    body = json.loads(execute.calls.last.request.content)
    assert body["tool"] == "create_file"
    assert body["arguments"] == {"path": "a.txt", "content": "hi"}
    schema = seen[1].response_format.json_schema
    assert "create_file" in schema["properties"]["tool"]["enum"]
    assert '"answer"' in seen[1].system
    said = [e["payload"]["text"] for e in events if e["kind"] == "assistant"]
    assert said == ["Created a.txt."]


async def test_a_model_that_refuses_the_schema_gets_the_plain_protocol(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    seen = []

    async def generate(db, ctx, request, targets):
        seen.append(request)
        if request.tools:
            raise UnsupportedCapabilityError("no tools for this model", provider="ollama")
        if request.response_format is not None:
            raise InvalidRequestError(provider="ollama")
        return SimpleNamespace(response=reply("Hello."))

    monkeypatch.setattr(runtime.gateway, "generate", generate)
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode="plan")).json()["id"]
        await say(client, setup, sid)
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert session["status"] == "idle"
    # native, bound, plain; the next turn knows: plain at once
    assert [bool(r.response_format) for r in seen] == [False, True, False, False]
