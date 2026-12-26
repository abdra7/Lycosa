"""Search and edits of an agent, seen from the controller (Sprint 22, part A)."""

import json
import uuid

import httpx
import respx

from app.agent_runtime import runtime
from tests.test_agent_sessions import (
    AGENT,
    TOOLS,
    ScriptedModel,
    new_session,
    on_node,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
    tool_result,
)

EDITS = {
    "edits": [
        {"path": "a.txt", "old_text": "1", "new_text": "2"},
        {"path": "b.txt", "old_text": "x", "new_text": "y", "replace_all": True},
    ]
}
EDIT_FILES = {
    "id": "edit_files",
    "risk": "write",
    "description": "several",
    "parameters": {"type": "object", "properties": {"edits": {"type": "array"}}},
}


async def test_several_edits_are_one_question(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(monkeypatch, reply("", [("c1", "edit_files", EDITS)]), reply("done"))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        listing = {**TOOLS, "tools": [*TOOLS["tools"], EDIT_FILES]}
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=listing))
        run = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c1", "edit_files"))
        )
        await say(client, setup, sid)
        _, events = await state(client, setup, sid)
        asked = [e["payload"] for e in events if e["kind"] == "approval_requested"]
        assert len(asked) == 1 and asked[0]["arguments"] == EDITS and not run.called
        response = await client.post(
            f"/api/v1/agent/sessions/{sid}/approvals/{asked[0]['approval_id']}",
            headers=setup.headers,
            json={"decision": "approve"},
        )
        assert response.status_code in (200, 202), response.text
        await runtime.wait(uuid.UUID(sid))
    sent = json.loads(run.calls[0].request.content)
    assert run.call_count == 1 and sent["arguments"] == EDITS
    assert sent["call_id"] == on_node(sid, "c1")
    assert "edit_files" in {t.name for t in model.requests[0].tools}


async def test_a_model_is_offered_only_what_the_computers_agent_has(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    """An agent from before this version has no edit_files and no start_line."""
    model = ScriptedModel(monkeypatch, reply("hello"))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, sid)
    offered = {t.name: t.parameters for t in model.requests[0].tools}
    assert offered == {t["id"]: t["parameters"] for t in TOOLS["tools"]}


async def test_the_similar_place_is_for_the_model_not_for_the_timeline(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    model = ScriptedModel(
        monkeypatch, reply("", [("c1", "read_file", {"path": "a.txt"})]), reply("done")
    )
    failed = tool_result("c1", "read_file", status="failed", error="old_text was not found")
    failed["result"] = {"similar": {"first_line": 5, "last_line": 5, "text": "the text there"}}
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        mock.post(f"{AGENT}/tools/execute").mock(return_value=httpx.Response(200, json=failed))
        await say(client, setup, sid)
        _, events = await state(client, setup, sid)
    assert "the text there" in model.requests[1].messages[-1].text()
    assert "the text there" not in json.dumps(events)


async def test_an_agent_is_told_what_left_out_means(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(monkeypatch, reply("hello"))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, sid)
    assert "left_out" in str(model.requests[0])
