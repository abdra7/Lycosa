"""F-24: Lycosa has 15 connections to its database. A plain answer kept two of them
until the model was done and an agent one, so 8 answers or 15 agents at the same
time stopped everything: the pages, the heartbeats and other people's runs."""

import httpx
import pytest
import respx

from app.llm import catalog
from app.services.knowledge import ingestion
from tests.test_agent_sessions import (
    AGENT,
    TOOLS,
    agent_settings,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
)


@pytest.fixture
def in_use(monkeypatch, db_engine):
    """How many connections are taken while the model writes, call by call."""
    seen = []

    async def generate(self, conn, request):
        seen.append(db_engine.pool.checkedout())
        return reply("hello")

    monkeypatch.setattr(type(catalog.get("ollama")), "generate", generate)
    return seen


async def test_an_agent_takes_none_while_its_model_writes(client, setup, in_use):  # noqa: F811
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        await say(client, setup, sid)
    session, _ = await state(client, setup, sid)
    assert session["status"] == "idle", session
    assert in_use == [0]


async def test_a_plain_answer_takes_none(client, setup, in_use):  # noqa: F811
    settings = {**agent_settings(setup), "agent": {"mode": "chat"}}
    session = await client.post(
        f"/api/v1/cli/workspaces/{setup.workspace}/sessions",
        headers=setup.headers,
        json={"name": "Plain", "settings": settings},
    )
    for path, body in (
        (f"/api/v1/cli/sessions/{session.json()['id']}/tasks", {"prompt": "hi"}),
        (
            "/api/v1/tasks",
            {"prompt": "hi", "model": "qwen", "llm_account_id": settings["llm_account_id"]},
        ),
    ):
        answer = await client.post(path, headers=setup.headers, json=body)
        assert answer.status_code == 201, answer.text
    assert in_use == [0, 0]


async def test_an_upload_takes_none_while_the_file_is_read(client, setup, monkeypatch, db_engine):  # noqa: F811
    seen = []

    async def ingest(document, collection, filename, data):
        seen.append(db_engine.pool.checkedout())
        return 1

    monkeypatch.setattr(ingestion, "_extract_embed_store", ingest)
    made = await client.post(
        "/api/v1/knowledge/collections", headers=setup.headers, json={"name": "cafe"}
    )
    sent = await client.post(
        f"/api/v1/knowledge/collections/{made.json()['id']}/documents",
        headers=setup.headers,
        files={"file": ("a.txt", b"hello")},
    )
    assert sent.status_code == 201, sent.text
    assert seen == [0]
