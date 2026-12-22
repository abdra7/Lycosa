"""Knowledge in CLI sessions (owner report 2026-12-20: "RAG always rejects the
request"). A session that names a collection searches it with each prompt, in
chat mode and in the agent's tool modes; a session that names none is never
grounded because a prompt happens to say "search"; a wrong collection name is
a clear error."""

import json
import uuid

import httpx
import respx

from app.agent_runtime import runtime
from app.services.orchestrator import GROUNDED_REFUSAL
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node
from tests.llm_helpers import make_account, openai_completion
from tests.test_knowledge_ingest import create_collection, upload

OPENAI_CHAT = "https://api.openai.com/v1/chat/completions"
VENOM = b"Lycosa venom is mild and causes only minor swelling in humans."
AGENT = "http://box:8010"
WS = "/home/me/lab"
TOOLS = {"workspaces": [WS], "tools": [], "commands": {"available": False}}


async def _setup(client, db_session, users):
    headers = bearer(await login(client, ADMIN_EMAIL))
    collection = await create_collection(client, headers["Authorization"][7:], name="venom-facts")
    await upload(client, headers["Authorization"][7:], collection["id"], "venom.txt", VENOM)
    account = await make_account(
        db_session, "openai", owner=users["admin"].id, key="sk-test-0123456789"
    )
    workspace = await client.post("/api/v1/cli/workspaces", headers=headers, json={"name": "Lab"})
    return headers, account, workspace.json()["id"]


async def _session(client, headers, workspace_id, settings):
    created = await client.post(
        f"/api/v1/cli/workspaces/{workspace_id}/sessions",
        headers=headers,
        json={"name": "RAG", "settings": settings},
    )
    assert created.status_code == 201, created.text
    return created.json()


def _sent(route) -> str:
    return json.dumps(json.loads(route.calls.last.request.content)["messages"])


async def test_a_named_collection_is_searched_with_each_prompt(client, db_session, users, qdrant):
    headers, account, workspace_id = await _setup(client, db_session, users)
    session = await _session(
        client,
        headers,
        workspace_id,
        {
            "llm_account_id": str(account.id),
            "model": "gpt-x",
            "knowledge_collection": "venom-facts",
        },
    )
    with respx.mock(assert_all_mocked=False) as mock:
        route = mock.post(OPENAI_CHAT).mock(
            return_value=httpx.Response(200, json=openai_completion("It is mild."))
        )
        task = await client.post(
            f"/api/v1/cli/sessions/{session['id']}/tasks",
            headers=headers,
            json={"prompt": "Is a wolf spider bite dangerous?"},
        )
    assert task.json()["status"] == "succeeded", task.text
    assert task.json()["result"]["output"] == "It is mild."
    sent = _sent(route)
    assert "Lycosa venom is mild" in sent and "venom-facts/venom.txt" in sent
    assert "Is a wolf spider bite dangerous?" in sent


async def _ask(client, headers, session, prompt, answer="ok"):
    """One chat-mode prompt; returns the task and what the model was sent."""
    with respx.mock(assert_all_mocked=False) as mock:
        route = mock.post(OPENAI_CHAT).mock(
            return_value=httpx.Response(200, json=openai_completion(answer))
        )
        task = await client.post(
            f"/api/v1/cli/sessions/{session['id']}/tasks", headers=headers, json={"prompt": prompt}
        )
    assert task.json()["status"] == "succeeded", task.text
    assert route.called, task.text  # never answered with a canned refusal
    return task.json(), _sent(route)


async def test_a_session_with_knowledge_is_still_a_conversation(client, db_session, users, qdrant):
    """Live test 2026-12-22: "answer ONLY from the context, else reply with
    exactly this sentence" turned every follow-up into a refusal."""
    headers, account, workspace_id = await _setup(client, db_session, users)
    settings = {
        "llm_account_id": str(account.id),
        "model": "gpt-x",
        "knowledge_collection": "venom-facts",
    }
    session = await _session(client, headers, workspace_id, settings)
    _, first = await _ask(client, headers, session, "What does venom.txt say?", "It is mild.")
    assert "Lycosa venom is mild" in first and "venom-facts/venom.txt" in first
    task, second = await _ask(client, headers, session, "Thanks! Say that in Arabic.", "إنه خفيف.")
    assert task["result"]["output"] == "إنه خفيف."
    assert "It is mild." in second  # the conversation so far
    for sent in (first, second):
        assert GROUNDED_REFUSAL not in sent and "ONLY" not in sent

    await create_collection(client, headers["Authorization"][7:], name="empty")
    session = await _session(
        client, headers, workspace_id, {**settings, "knowledge_collection": "empty"}
    )
    _, sent = await _ask(client, headers, session, "Hello there")
    assert "Passages" not in sent


async def test_a_task_outside_a_session_stays_strictly_grounded(client, db_session, users, qdrant):
    headers, account, _ = await _setup(client, db_session, users)
    body = {
        "prompt": "Is the venom dangerous?",
        "llm_account_id": str(account.id),
        "model": "gpt-x",
        "knowledge_collection": "venom-facts",
    }
    with respx.mock(assert_all_mocked=False) as mock:
        route = mock.post(OPENAI_CHAT).mock(
            return_value=httpx.Response(200, json=openai_completion("ok"))
        )
        await client.post("/api/v1/tasks", headers=headers, json=body)
    assert GROUNDED_REFUSAL in _sent(route)


async def test_a_session_without_knowledge_is_never_grounded_by_a_search_word(
    client, db_session, users, qdrant
):
    headers, account, workspace_id = await _setup(client, db_session, users)
    session = await _session(
        client, headers, workspace_id, {"llm_account_id": str(account.id), "model": "gpt-x"}
    )
    with respx.mock(assert_all_mocked=False) as mock:
        route = mock.post(OPENAI_CHAT).mock(
            return_value=httpx.Response(200, json=openai_completion("Use grep."))
        )
        task = await client.post(
            f"/api/v1/cli/sessions/{session['id']}/tasks",
            headers=headers,
            json={"prompt": "How do I search a folder for a word?"},
        )
    assert task.json()["result"]["output"] == "Use grep."  # not the grounded refusal
    assert "retrieved context" not in _sent(route).lower()


async def test_a_wrong_collection_name_says_so(client, db_session, users, qdrant):
    headers, account, workspace_id = await _setup(client, db_session, users)
    session = await _session(
        client,
        headers,
        workspace_id,
        {"llm_account_id": str(account.id), "model": "gpt-x", "knowledge_collection": "nope"},
    )
    task = await client.post(
        f"/api/v1/cli/sessions/{session['id']}/tasks", headers=headers, json={"prompt": "hi"}
    )
    assert task.json()["status"] == "failed"
    assert task.json()["error"] == (
        "No knowledge collection is named “nope”. Check the name under Knowledge."
    )


async def test_a_task_with_only_a_collection_searches_it_with_the_prompt(
    client, db_session, users, qdrant
):
    headers, account, _ = await _setup(client, db_session, users)
    with respx.mock(assert_all_mocked=False) as mock:
        route = mock.post(OPENAI_CHAT).mock(
            return_value=httpx.Response(200, json=openai_completion("ok"))
        )
        await client.post(
            "/api/v1/tasks",
            headers=headers,
            json={
                "prompt": "Is a wolf spider bite dangerous?",
                "llm_account_id": str(account.id),
                "model": "gpt-x",
                "knowledge_collection": "venom-facts",
            },
        )
    assert "Lycosa venom is mild" in _sent(route)


async def _agent(client, headers, workspace_id, node, account, collection):
    settings = {
        "llm_account_id": str(account.id),
        "model": "gpt-x",
        "knowledge_collection": collection,
        "agent": {"mode": "plan", "node_id": str(node.id), "workspace": WS, "cloud_consent": True},
    }
    return await _session(client, headers, workspace_id, settings)


async def test_the_agent_starts_with_the_collections_excerpts(client, db_session, users, qdrant):
    headers, account, workspace_id = await _setup(client, db_session, users)
    node = await make_node(db_session, "box")
    with respx.mock(assert_all_mocked=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        session = await _agent(client, headers, workspace_id, node, account, "venom-facts")
        route = mock.post(OPENAI_CHAT).mock(
            return_value=httpx.Response(200, json=openai_completion("Mild, per venom.txt."))
        )
        sent = await client.post(
            f"/api/v1/cli/sessions/{session['id']}/agent/messages",
            headers=headers,
            json={"prompt": "Is a wolf spider bite dangerous?"},
        )
        assert sent.status_code == 202, sent.text
        agent_id = session["agent"]["session_id"]
        await runtime.wait(uuid.UUID(agent_id))
    assert "Lycosa venom is mild" in _sent(route)
    events = (await client.get(f"/api/v1/agent/sessions/{agent_id}/events", headers=headers)).json()
    kinds = [e["kind"] for e in events]
    assert kinds[:2] == ["user", "knowledge"]
    assert events[0]["payload"]["text"] == "Is a wolf spider bite dangerous?"  # prompt only
    sources = events[1]["payload"]["sources"]
    assert (
        sources and sources[0]["file"] == "venom.txt" and sources[0]["collection"] == "venom-facts"
    )


async def test_the_agent_refuses_a_wrong_collection_before_calling_the_model(
    client, db_session, users, qdrant
):
    headers, account, workspace_id = await _setup(client, db_session, users)
    node = await make_node(db_session, "box")
    with respx.mock(assert_all_mocked=False, assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        session = await _agent(client, headers, workspace_id, node, account, "nope")
        route = mock.post(OPENAI_CHAT)
        sent = await client.post(
            f"/api/v1/cli/sessions/{session['id']}/agent/messages",
            headers=headers,
            json={"prompt": "hi"},
        )
    assert sent.status_code == 409
    assert "No knowledge collection is named “nope”" in sent.json()["error"]["message"]
    assert not route.called
