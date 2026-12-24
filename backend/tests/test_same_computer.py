"""Agents use files and commands only on the controller's own computer (ADR-067).
The rule is about tools, never about models, and it never stands in the way of
stopping or undoing what an agent did before."""

import socket
import uuid

import httpx
import pytest
import respx

from app.agent_runtime import runtime, worktrees
from app.core.config import get_settings
from app.models.agent_session import AgentSession
from app.services import same_computer
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node
from tests.test_agent_cli import kinds
from tests.test_agent_local_model import MODEL, ollama, ollama_says
from tests.test_agent_sessions import (  # noqa: F401
    AGENT,
    ScriptedModel,
    new_session,
    reply,
    say,
    setup,
    state,
    tool_result,
)

WHY = "Lycosa can't work on box's files yet, because the connection to it isn't encrypted."


@pytest.fixture
def _another_computer():
    """From now on "box" is another computer of the network."""
    get_settings().same_computer_hosts = ""


def lan_address() -> str | None:
    """This machine's own address on its network, if it has one."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return None
        found = probe.getsockname()[0]
    return None if found.startswith(("127.", "0.")) else found


# --- which address is this computer -----------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8010",
        "http://127.8.9.1:8010",
        "http://localhost:8010",
        "http://[::1]:8010",
        "http://[::ffff:127.0.0.1]:8010",
    ],
)
def test_a_loopback_address_is_this_computer(url, _another_computer):
    assert same_computer.is_same_computer(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://192.0.2.7:8010",  # never this machine's (RFC 5737)
        "https://192.0.2.7:8010",  # encrypted, but nobody proved who they are
        "http://[2001:db8::7]:8010",
        "http://[::ffff:192.0.2.7]:8010",
        "http://0.0.0.0:8010",
        "http://box:8010",
        "http://localhost.example:8010",  # a name can lead anywhere
        "http://127.0.0.1.example:8010",
        None,
        "",
    ],
)
def test_any_other_address_is_another_computer(url, _another_computer):
    assert not same_computer.is_same_computer(url)


def test_the_machines_own_network_address_is_this_computer(_another_computer):
    own = lan_address()
    if own is None:
        pytest.skip("this machine isn't on a network")
    assert same_computer.is_same_computer(f"http://{own}:8010")


def test_an_administrator_can_name_the_host_of_a_container(_another_computer):
    get_settings().same_computer_hosts = "host.docker.internal, 192.0.2.7"
    assert same_computer.is_same_computer("http://host.docker.internal:8010")
    assert same_computer.is_same_computer("http://192.0.2.7:8010")
    assert not same_computer.is_same_computer("http://192.0.2.8:8010")


# --- tools ------------------------------------------------------------------------


async def test_no_session_can_be_made_on_another_computer(
    client,
    setup,  # noqa: F811
    _another_computer,
):
    with respx.mock(assert_all_called=False) as mock:
        refused = await new_session(client, setup, mock)
        assert refused.status_code == 409 and WHY in refused.text
        folders = await client.get(
            f"/api/v1/agent/nodes/{setup.node.id}/workspaces", headers=setup.headers
        )
        assert folders.status_code == 409 and "You can still use its model" in folders.text
        assert not mock.calls  # not one request left for that computer


async def test_an_old_session_is_told_why_and_can_still_be_stopped_and_undone(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    call = ("c1", "create_file", {"path": "x.txt", "content": "hi"})
    ScriptedModel(monkeypatch, reply("", [call]), reply("", [call]), reply("Done."))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c1", "create_file"))
        )
        undo = mock.post(f"{AGENT}/tools/rollback").mock(
            return_value=httpx.Response(200, json={"restored": [], "removed": ["x.txt"]})
        )
        await say(client, setup, sid)  # asks before it writes
        (waiting,) = [
            e for e in (await state(client, setup, sid))[1] if e["kind"] == "approval_requested"
        ]

        get_settings().same_computer_hosts = ""  # the update that brings this rule
        yes = await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{waiting['payload']['approval_id']}",
            headers=setup.headers,
            json={"decision": "approve"},
        )
        await runtime.wait(uuid.UUID(sid))
        assert not execute.called, yes.text  # a yes from before doesn't cross the network
        assert WHY in str((await state(client, setup, sid))[1])

        stopped = await client.post(f"/api/v1/agent/sessions/{sid}/stop", headers=setup.headers)
        assert stopped.is_success, stopped.text
        back = await client.post(
            f"/api/v1/agent/sessions/{sid}/rollback",
            headers=setup.headers,
            json={"checkpoint_id": "a" * 32},
        )
        assert back.status_code == 200, back.text
        assert undo.called

        again = await client.post(
            f"/api/v1/cli/sessions/{setup.cli[sid]}/agent/messages",
            headers=setup.headers,
            json={"prompt": "go on"},
        )
    assert again.status_code == 409 and WHY in again.text
    assert not execute.called


async def test_its_background_commands_can_be_seen_and_stopped(db_session, setup):  # noqa: F811
    from app.llm.accounts import Actor

    get_settings().same_computer_hosts = ""
    session = AgentSession(
        node_id=setup.node.id,
        workspace="/home/me/lab",
        state={"background": [{"task_id": "t1", "command": "npm run dev"}]},
        title="x",
        mode="agent",
        status="idle",
        owner_user_id=setup.account.owner_user_id,
        model="qwen",
    )
    db_session.add(session)
    await db_session.commit()
    actor = Actor(role="operator", user_id=session.owner_user_id)
    with respx.mock() as mock:
        mock.post(f"{AGENT}/tools/background").mock(
            return_value=httpx.Response(
                200, json={"tasks": [{"task_id": "t1", "status": "running"}]}
            )
        )
        stop = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json={"result": {"status": "stopped"}})
        )
        assert (await runtime.background_commands(db_session, session))[0]["status"] == "running"
        await runtime.stop_background(db_session, session, actor, "t1")
    assert b'"stop_command"' in stop.calls.last.request.content


async def test_a_copy_there_can_be_removed_but_not_merged(db_session, setup):  # noqa: F811
    get_settings().same_computer_hosts = ""
    agent = AgentSession(
        node_id=setup.node.id,
        workspace="/home/me/lab",
        state={"worktree": {"path": "/x", "branch": "b"}},
        title="x",
        mode="agent",
        status="idle",
        owner_user_id=setup.account.owner_user_id,
        model="qwen",
    )
    db_session.add(agent)
    await db_session.commit()
    with respx.mock() as mock:
        route = mock.post(f"{AGENT}/tools/worktree").mock(
            return_value=httpx.Response(200, json={"kept_branch": "b"})
        )
        with pytest.raises(runtime.RuntimeError_, match="isn't encrypted"):
            await worktrees.merge(db_session, agent)
        with pytest.raises(runtime.RuntimeError_, match="isn't encrypted"):
            await worktrees.prepare(db_session, agent, "b", [])
        assert not route.called
        assert await worktrees.remove(db_session, agent) == "b"


# --- models -----------------------------------------------------------------------


async def test_its_model_still_works_with_the_tools_here(
    client,
    setup,  # noqa: F811
    db_session,
):
    """Test 8 of Sprint 18: the model on PC 2, the files on PC 1."""
    from tests.test_agent_local_model import MODELS, agent_on, computer

    node = await computer(db_session, ollama("completion", "tools"))
    assert same_computer.tools_refusal(node.name, node.agent_url) is not None
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        chat = mock.post(f"{MODELS}/local/ollama/api/chat").mock(
            return_value=ollama_says("Nothing to do.")
        )
        await say(client, setup, sid, "hello")
    assert chat.called and MODEL.encode() in chat.calls.last.request.content
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and "finish" in kinds(events)


@respx.mock(assert_all_mocked=False)
async def test_a_plain_task_and_the_node_page_say_what_works(
    respx_mock, client, db_session, users, _another_computer
):
    headers = bearer(await login(client, ADMIN_EMAIL))
    node = await make_node(db_session, "box", role="hybrid")
    here = await make_node(db_session, "here", agent_url="http://127.0.0.1:8010")
    respx_mock.post(f"{AGENT}/execute").mock(
        return_value=httpx.Response(200, json={"status": "succeeded", "output": "hello"})
    )
    task = await client.post(
        "/api/v1/tasks", headers=headers, json={"prompt": "hi", "node_id": str(node.id)}
    )
    assert task.json()["status"] == "succeeded", task.text
    said = {n["name"]: n for n in (await client.get("/api/v1/nodes", headers=headers)).json()}
    assert said["box"]["tools_refused"].startswith(WHY)
    assert said["here"]["tools_refused"] is None and here is not None
