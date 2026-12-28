"""An agent on a computer's own local model (Sprint 18, phase 3d): the model runs
on one computer, the tools on another. The computers' agents are mocked."""

import json
import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime
from app.llm import local_model
from app.models import AgentSession, LLMUsage
from tests.conftest import make_node
from tests.test_agent_cli import CREATE, kinds
from tests.test_agent_sessions import (
    AGENT,
    TOOLS,
    WS,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
    tool_result,
)
from tests.test_node_models import details, program

MODELS = "http://gpu:8010"  # the computer that runs the model; AGENT runs the tools
MODEL = "llama3.2:1b"


def ollama_says(
    text: str = "", calls: list[dict] | None = None, *, prompt: int = 1000
) -> httpx.Response:
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [{"function": c} for c in calls]
    return httpx.Response(
        200,
        json={
            "model": MODEL,
            "message": message,
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": prompt,
            "eval_count": 10,
        },
    )


def openai_says(text: str = "", calls: list[dict] | None = None) -> httpx.Response:
    message: dict = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])},
            }
            for c in calls
        ]
    choice = {"index": 0, "message": message, "finish_reason": "stop"}
    usage = {"prompt_tokens": 1000, "completion_tokens": 10, "total_tokens": 1010}
    return httpx.Response(200, json={"choices": [choice], "usage": usage})


def refused(code: str, status: int = 503) -> httpx.Response:
    error = {"error": {"code": code, "message": "in the agent's words"}}
    return httpx.Response(status, json=error, headers={"X-Lycosa-Refused": code})


async def computer(db_session, *programs: dict, able: bool = True, **kwargs):
    """Another computer, which has these model programs."""
    node = await make_node(db_session, "gpu", role="ai_compute", **kwargs)
    capabilities = {"local_chat": True} if able else {}
    node.hardware_profile = {
        "runtimes": list(programs),
        "extra": {"agent_capabilities": capabilities},
    }
    await db_session.commit()
    return node


def ollama(*capabilities: str, **more) -> dict:
    return {**program("ollama", "Ollama", details(MODEL, *capabilities, **more)), "api": "ollama"}


async def agent_on(client, s, mock, node, *, mode="autonomous", consent=False, **settings):
    mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
    settings = {
        "provider": "ollama",
        "model": MODEL,
        "model_runtime": "ollama",
        "agent": {
            "mode": mode,
            "node_id": str(s.node.id),
            "workspace": WS,
            "cloud_consent": consent,
        },
        **settings,
    }
    response = await client.post(
        f"/api/v1/cli/workspaces/{s.workspace}/sessions",
        headers=s.headers,
        json={"name": "Lab", "node_id": node and str(node.id), "settings": settings},
    )
    if response.status_code != 201:
        return response
    body = response.json()
    s.cli[body["agent"]["session_id"]] = body["id"]
    return body["agent"]["session_id"]


def tools_run(mock):
    return mock.post(f"{AGENT}/tools/execute").mock(
        side_effect=lambda request: httpx.Response(
            200, json=tool_result(json.loads(request.content)["call_id"], "create_file")
        )
    )


# --- the model on one computer, the tools on another ------------------------------


async def test_the_model_runs_there_and_the_tools_run_here(client, setup, db_session):  # noqa: F811
    node = await computer(db_session, ollama("completion", "tools"))
    call = {"name": "create_file", "arguments": {"path": "x.txt", "content": "hi"}}
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        chat = mock.post(f"{MODELS}/local/ollama/api/chat").mock(
            side_effect=[ollama_says(calls=[call]), ollama_says("Created x.txt.")]
        )
        execute, there = tools_run(mock), mock.post(f"{MODELS}/tools/execute")
        await say(client, setup, sid, "make x.txt")
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle", session
    assert kinds(events)[-2:] == ["assistant", "finish"] and "tool_mode" not in kinds(events)
    assert json.loads(execute.calls.last.request.content)["arguments"] == call["arguments"]
    assert not there.called  # a model on another computer never means its tools

    request = chat.calls[0].request
    assert request.headers["X-Agent-Token"] == node.agent_token
    assert request.headers["X-Lycosa-Local-Only"] == "1" and "Authorization" not in request.headers
    sent = json.loads(request.content)
    assert sent["model"] == MODEL
    assert {t["function"]["name"] for t in sent["tools"]} >= {"read_file", "create_file"}
    # its real counts, kept like those of any account, and no cost
    rows = (await db_session.scalars(select(LLMUsage))).all()
    assert [(r.provider, r.account_id, r.total_tokens) for r in rows] == [
        ("ollama", None, 1010)
    ] * 2
    assert all(r.estimated_cost is None for r in rows)
    saved = await db_session.scalar(select(AgentSession))
    await db_session.refresh(saved)
    assert saved.state["usage"]["total"] == 2020


@pytest.mark.parametrize("spoken", [False, True])
async def test_a_small_model_that_is_careless_with_a_call_still_gets_it_done(
    client,
    setup,  # noqa: F811
    db_session,
    monkeypatch,
    spoken,
):
    """llama3.2:1b sends "false" for false, or writes the call as its answer. The
    user is asked about exactly what will run."""
    schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
            "overwrite": {"type": "boolean"},
        },
        "required": ["path", "content"],
    }
    tools = [{**t, "parameters": schema} if t["id"] == "create_file" else t for t in TOOLS["tools"]]
    monkeypatch.setitem(TOOLS, "tools", tools)
    node = await computer(db_session, ollama("completion", "tools"))
    sent = {"path": "hello.txt", "content": "Hello from PC 2", "overwrite": "false"}
    first = (
        ollama_says(json.dumps({"name": "create_file", "parameters": sent}))
        if spoken
        else ollama_says(calls=[{"name": "create_file", "arguments": sent}])
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node, mode="agent")
        mock.post(f"{MODELS}/local/ollama/api/chat").mock(side_effect=[first, ollama_says("Done.")])
        execute = tools_run(mock)
        await say(client, setup, sid, "make hello.txt")
        _, events = await state(client, setup, sid)
        (asked,) = [e["payload"] for e in events if e["kind"] == "approval_requested"]
        meant = {**sent, "overwrite": False}
        # "false" is true in Python: it was taken for an overwrite
        assert asked["risk"] == "write" and asked["arguments"] == meant
        await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{asked['approval_id']}",
            headers=setup.headers,
            json={"decision": "approve"},
        )
        await runtime.wait(uuid.UUID(sid))
    assert json.loads(execute.calls.last.request.content)["arguments"] == meant
    session, _ = await state(client, setup, sid)
    assert session["status"] == "idle", session


async def test_a_model_whose_template_hides_the_tools_gets_them_as_text(
    client,
    setup,  # noqa: F811
    db_session,
    monkeypatch,
):
    """Found with DeepSeek-R1 on the owner's PC 2 (2026-12-24): Ollama took the
    tools, the model's chat template left them out (392 tokens instead of about
    1,700), and the model asked which tool to use."""
    long = [
        {**t, "description": "Works inside the workspace folder. " * 20} for t in TOOLS["tools"]
    ]
    monkeypatch.setitem(TOOLS, "tools", long)
    node = await computer(db_session, ollama("completion", "tools"))
    call = json.dumps({"tool": "create_file", "arguments": {"path": "x.txt"}, "answer": ""})
    done = json.dumps({"tool": "none", "arguments": {}, "answer": "Created x.txt."})
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        chat = mock.post(f"{MODELS}/local/ollama/api/chat").mock(
            side_effect=[
                ollama_says("Which tool should I use?", prompt=280),
                ollama_says(call, prompt=1300),
                ollama_says(done, prompt=1400),
            ]
        )
        execute = tools_run(mock)
        await say(client, setup, sid, "make x.txt")
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and execute.called, session
    sent = [json.loads(c.request.content) for c in chat.calls]
    assert "tools" in sent[0] and "tools" not in sent[1]
    assert "Available tools" in sent[1]["messages"][0]["content"] and sent[1]["format"]
    # what it said without knowing its tools is no answer
    assert [e["payload"]["text"] for e in events if e["kind"] == "assistant"] == ["Created x.txt."]
    assert "tool_mode" in kinds(events)


async def test_a_model_that_saw_its_tools_and_only_answers_is_left_alone(
    client,
    setup,  # noqa: F811
    db_session,
    monkeypatch,
):
    long = [
        {**t, "description": "Works inside the workspace folder. " * 20} for t in TOOLS["tools"]
    ]
    monkeypatch.setitem(TOOLS, "tools", long)
    node = await computer(db_session, ollama("completion", "tools"))
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        chat = mock.post(f"{MODELS}/local/ollama/api/chat").mock(
            return_value=ollama_says("Hello!", prompt=900)
        )
        await say(client, setup, sid, "hi")
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle" and chat.call_count == 1
    assert "tool_mode" not in kinds(events)


async def test_any_program_works_not_only_ollama(client, setup, db_session):  # noqa: F811
    """Ollama through its OpenAI address is a program of kind ollama that is
    called the other way."""
    same = {**program("custom-localhost-11434", "Ollama (localhost:11434)", details(MODEL))}
    node = await computer(db_session, {**same, "kind": "ollama", "api": "openai"})
    call = {"name": "create_file", "arguments": {"path": "x.txt", "content": "hi"}}
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node, model_runtime="custom-localhost-11434")
        chat = mock.post(f"{MODELS}/local/custom-localhost-11434/chat/completions").mock(
            side_effect=[openai_says(calls=[call]), openai_says("Done.")]
        )
        execute = tools_run(mock)
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert session["status"] == "idle", session
    assert chat.call_count == 2 and execute.call_count == 1


async def test_a_blank_model_is_the_computers_default(client, setup, db_session):  # noqa: F811
    node = await computer(
        db_session,
        {
            **program(
                "lmstudio", "LM Studio", details("a", "completion"), details("b", "completion")
            )
        },
    )
    node.default_model = {"runtime": "lmstudio", "name": "b"}
    await db_session.commit()
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node, model=None, model_runtime=None)
        chat = mock.post(f"{MODELS}/local/lmstudio/chat/completions").mock(
            return_value=openai_says('{"final": "ok"}')
        )
        await say(client, setup, sid)
    assert json.loads(chat.calls[0].request.content)["model"] == "b"


# --- models without tools ------------------------------------------------------------


async def test_a_model_without_tools_answers_with_json(client, setup, db_session):  # noqa: F811
    node = await computer(db_session, ollama("completion"))
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        chat = mock.post(f"{MODELS}/local/ollama/api/chat").mock(
            side_effect=[ollama_says(CREATE), ollama_says("Created.")]
        )
        execute = tools_run(mock)
        await say(client, setup, sid)
    _, events = await state(client, setup, sid)
    assert "tool_mode" in kinds(events) and execute.called
    assert all("tools" not in json.loads(c.request.content) for c in chat.calls)


async def test_a_program_that_refuses_tools_is_asked_for_json(client, setup, db_session):  # noqa: F811
    """It didn't say whether the model takes tools, so they were tried once."""
    node = await computer(db_session, program("llamacpp", "llama.cpp", details("m")))
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node, model="m", model_runtime="llamacpp")
        chat = mock.post(f"{MODELS}/local/llamacpp/chat/completions").mock(
            side_effect=[
                httpx.Response(500, json={"error": {"message": "tools param requires --jinja"}}),
                openai_says(CREATE),
                openai_says("Created."),
            ]
        )
        execute = tools_run(mock)
        await say(client, setup, sid)
    session, events = await state(client, setup, sid)
    assert session["status"] == "idle", session
    assert "tool_mode" in kinds(events) and execute.called
    assert ["tools" in json.loads(c.request.content) for c in chat.calls] == [True, False, False]


# --- when it can't -------------------------------------------------------------------


async def test_the_settings_say_why_a_computers_model_cant_be_used(
    client,
    setup,  # noqa: F811
    db_session,
):
    node = await computer(db_session, ollama("completion"))
    old = await make_node(db_session, "old", models=[MODEL])
    off = await make_node(db_session, "off", status="offline")
    remote = await make_node(db_session, "far")
    remote.hardware_profile = {
        "runtimes": [ollama("completion", remote=True)],
        "extra": {"agent_capabilities": {"local_chat": True}},
    }
    await db_session.commit()
    with respx.mock(assert_all_called=False) as mock:

        async def why(target, **settings) -> tuple[int, str]:
            answer = await agent_on(client, setup, mock, target, **settings)
            return (201, "") if isinstance(answer, str) else (answer.status_code, answer.text)

        assert "doesn't have the model gone" in (await why(node, model="gone"))[1]
        assert "too old for agents" in (await why(old))[1]
        assert "is offline" in (await why(off))[1]
        code, text = await why(remote)
        assert code == 422 and "somebody else's servers" in text
        assert (await why(remote, consent=True))[0] == 201


async def test_an_agent_says_so_when_its_models_computer_goes_away(
    client,
    setup,  # noqa: F811
    db_session,
):
    node = await computer(db_session, ollama("completion", "tools"))
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        chat = mock.post(f"{MODELS}/local/ollama/api/chat").mock(side_effect=httpx.ReadError("x"))
        await say(client, setup, sid)
        session, _ = await state(client, setup, sid)
        assert session["status"] == "failed" and chat.call_count == 1  # never sent twice
        assert "gpu stopped answering while its model worked" in session["last_error"]

        node.status = "offline"
        await db_session.commit()
        answer = await client.post(
            f"/api/v1/cli/sessions/{setup.cli[sid]}/agent/messages",
            headers=setup.headers,
            json={"prompt": "again"},
        )
        assert answer.status_code == 409 and "is offline" in answer.text


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (refused("not_allowed", 403), "The owner of gpu doesn't let Lycosa use"),
        (refused("leaves_computer", 403), "somebody else's servers"),
        (refused("unknown_model"), "Ollama on gpu doesn't have"),
        (refused("runtime_not_answering"), "Ollama on gpu isn't answering"),
        (refused("timeout"), "didn't finish in"),
        (httpx.Response(401, json={"detail": "Invalid agent token"}), "refused the call"),
        (httpx.Response(500, json={"error": "out of memory"}), "may be out of memory"),
        (httpx.ReadTimeout("x"), "didn't finish in"),
    ],
)
async def test_each_failure_names_the_computer_and_the_next_step(
    client,
    setup,  # noqa: F811
    db_session,
    answer,
    said,
):
    node = await computer(db_session, ollama("completion", "tools"))
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        chat = mock.post(f"{MODELS}/local/ollama/api/chat")
        if isinstance(answer, httpx.Response):
            chat.mock(return_value=answer)
        else:
            chat.mock(side_effect=answer)
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert session["status"] == "failed" and said in session["last_error"], session["last_error"]
    assert "in the agent's words" not in session["last_error"]  # Lycosa's own text only
    assert chat.call_count == 1


async def test_the_token_is_never_shown(client, setup, db_session):  # noqa: F811
    node = await computer(db_session, ollama("completion"))
    found = await local_model.find(db_session, node.id, MODEL, None)
    assert node.agent_token not in repr(found)
    assert node.agent_token not in repr(local_model.connection(found))


async def test_changing_the_computer_learns_the_tool_mode_again(client, setup, db_session):  # noqa: F811
    node = await computer(db_session, ollama("completion"))
    with respx.mock(assert_all_called=False) as mock:
        sid = await agent_on(client, setup, mock, node)
        saved = await db_session.scalar(select(AgentSession))
        saved.state = {**saved.state, "tool_strategy": "prompt_json"}
        await db_session.commit()
        url = f"/api/v1/cli/sessions/{setup.cli[sid]}"
        mine = (
            await client.get(
                f"/api/v1/cli/workspaces/{setup.workspace}/sessions", headers=setup.headers
            )
        ).json()
        settings = next(x for x in mine if x["id"] == setup.cli[sid])["settings"]
        account = {**settings, "llm_account_id": str(setup.account.id), "model_runtime": None}
        body = {"node_id": None, "settings": account}
        changed = await client.patch(url, headers=setup.headers, json=body)
        assert changed.status_code == 200, changed.text
    await db_session.refresh(saved)
    assert saved.state["model_node"] is None and "tool_strategy" not in saved.state
