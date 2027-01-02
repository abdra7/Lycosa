"""What a chat's model remembers (ADR-092): clearing it, the limit that clears it, and one
model and mode for all agents of a workflow."""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest

from app.agent_runtime import runtime
from app.api.v1 import waiting
from app.llm.types import Usage
from app.models import AgentSession, CliSession
from tests.test_attachments import chat_of
from tests.test_bot_groups import (  # noqa: F401 — pytest fixtures
    CLI,
    WRITE,
    WS,
    computer,
    lab,
    models,
    reply,
    until,
)
from tests.test_waiting import page_of, send_all, slow  # noqa: F401 — pytest fixtures


class Flow:
    """A workflow of this user."""

    def __init__(self, lab):  # noqa: F811
        self.lab, self.ids = lab, {}

    async def begin(self):
        made = await self.lab.call("POST", f"{CLI}/workspaces", 201, name="Shop", kind="workflow")
        self.url = f"{CLI}/workspaces/{made['id']}"
        return self

    async def add(self, name, mode="chat", cloud=False, model="m", **fields):
        agent = {"mode": mode}
        if mode != "chat":
            agent |= {"node_id": str(self.lab.node.id), "workspace": WS, "cloud_consent": cloud}
        account = self.lab.cloud if cloud else self.lab.home
        settings = {"llm_account_id": str(account), "model": model, "agent": agent}
        made = await self.lab.call(
            "POST",
            f"{self.url}/sessions",
            201,
            **{"name": name, "purpose": "Write.", "settings": settings, **fields},
        )
        self.ids[name] = made["id"]
        return made

    async def agents(self):
        return {a["name"]: a for a in await self.lab.call("GET", f"{self.url}/sessions")}

    async def ask(self, name, prompt):
        agent = (await self.agents())[name]
        path = f"{CLI}/sessions/{agent['id']}"
        if agent["settings"]["agent"]["mode"] == "chat":
            return await self.lab.call("POST", f"{path}/tasks", 201, prompt=prompt)
        made = await self.lab.call("POST", f"{path}/agent/messages", 202, prompt=prompt)
        await runtime.wait(uuid.UUID(made["agent"]["session_id"]))
        return made

    async def names(self, ids):
        known = {v: k for k, v in self.ids.items()}
        return [known[i] for i in ids]


@pytest.fixture
async def flow(lab):  # noqa: F811
    return await Flow(lab).begin()


@pytest.mark.parametrize("mode", ["chat", "agent"])
async def test_after_a_clear_the_model_knows_nothing_and_the_user_sees_all(
    lab,  # noqa: F811
    models,  # noqa: F811
    db_session,
    mode,
):
    await lab.bot("One", mode=mode)
    chat = await chat_of(lab, "One")
    path, code = ("tasks", 201) if mode == "chat" else ("agent/messages", 202)

    async def ask(prompt):
        made = await lab.call("POST", f"{chat}/{path}", code, prompt=prompt)
        if mode == "agent":
            await runtime.wait(uuid.UUID(made["agent"]["session_id"]))

    await ask("My word is BLUE")
    await ask("Which word?")
    held = (await page_of(lab, "One", chat))["context"]
    assert held["used"] > 0 and held["model"] == "m"
    assert "BLUE" in models.seen("One")
    before = await page_of(lab, "One", chat)
    cleared = await lab.call("POST", f"{chat}/clear")
    assert [(c["by"], c["limit"]) for c in cleared["clears"]] == [("user", None)]
    assert cleared["context"] is None
    await ask("And now?")
    assert "BLUE" not in models.seen("One") and "Which word" not in models.seen("One")
    assert "And now?" in models.seen("One")
    after = await page_of(lab, "One", chat)
    assert after["settings"] == before["settings"] and len(after["tasks"]) >= len(before["tasks"])
    if mode == "agent":  # its timeline is whole
        events = await lab.call(
            "GET", f"/api/v1/agent/sessions/{after['agent']['session_id']}/events"
        )
        assert [e["payload"]["text"] for e in events if e["kind"] == "user"] == [
            "My word is BLUE",
            "Which word?",
            "And now?",
        ]
    # the mode changes, and what was cleared stays cleared
    other = "agent" if mode == "chat" else "chat"
    settings = {**after["settings"], "agent": {**after["settings"]["agent"], "mode": other}}
    if other == "agent":
        settings["agent"] |= {"node_id": str(lab.node.id), "workspace": WS}
    await lab.call("PATCH", f"/api/v1/bots/{lab.bots['One']}", settings=settings)
    if other == "chat":
        await lab.call("POST", f"{chat}/tasks", 201, prompt="Last")
    else:
        made = await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Last")
        await runtime.wait(uuid.UUID(made["agent"]["session_id"]))
    assert "BLUE" not in models.seen("One") and "And now?" in models.seen("One")


async def test_it_is_cleared_only_while_it_rests(lab, models, slow):  # noqa: F811
    await lab.bot("One")
    chat = await chat_of(lab, "One")
    asked = asyncio.create_task(lab.call("POST", f"{chat}/tasks", 201, prompt="first"))
    await until(lambda: models.asked)
    await lab.call("POST", f"{chat}/clear", 409)
    slow.set()
    await asked
    await lab.call("POST", f"{chat}/clear")


async def test_all_agents_are_cleared_but_those_at_work(flow, lab, models, slow):  # noqa: F811
    slow.set()
    for name in ("Plain", "Busy"):
        await flow.add(name)
    await flow.add("Tools", "agent")
    for name in flow.ids:
        await flow.ask(name, f"{name} BLUE")
    before = await flow.agents()
    slow.clear()
    count = len(models.asked)
    asked = asyncio.create_task(flow.ask("Busy", "again"))
    await until(lambda: len(models.asked) > count)
    out = await lab.call("POST", f"{flow.url}/clear")
    assert await flow.names(out["cleared"]) == ["Plain", "Tools"]
    assert await flow.names(out["working"]) == ["Busy"]
    slow.set()
    await asked
    after = await flow.agents()
    for name in ("Plain", "Tools"):
        await flow.ask(name, "and now?")
        assert "BLUE" not in models.seen(name)
        same = ("settings", "node_id", "depends_on", "position", "purpose", "name")
        assert [after[name][k] for k in same] == [before[name][k] for k in same]
    assert after["Plain"]["memory"]["used"] == 0 and after["Plain"]["tokens"]["total"] > 0


@pytest.mark.parametrize("mode", ["chat", "agent"])
async def test_the_limit_clears_it_between_two_turns(flow, lab, models, mode):  # noqa: F811
    await flow.add("Writer", mode, cloud=True)  # a local model would be asked twice
    await lab.call("PATCH", flow.url, token_limit=100)
    usage = Usage(prompt_tokens=30, completion_tokens=10).with_total()
    models.replies["Writer"] = lambda _: reply("ok").model_copy(update={"usage": usage})
    for n in range(3):  # the turn that reaches it is finished first
        agent = (await flow.agents())["Writer"]
        assert agent["memory"]["limit"] == 100 and agent["clears"] == [], n
        await flow.ask("Writer", f"word {n}")
        assert "word 0" in models.seen("Writer")
    agent = (await flow.agents())["Writer"]
    assert [(c["by"], c["limit"]) for c in agent["clears"]] == [("limit", 100)]
    assert agent["memory"]["used"] == 0 and agent["memory"]["since"]
    await flow.ask("Writer", "after it")
    assert "word 0" not in models.seen("Writer")
    # its own limit, or none at all, goes before the workflow's
    session = f"{CLI}/sessions/{flow.ids['Writer']}"
    assert (await lab.call("PATCH", session, token_limit=0))["memory"]["limit"] is None
    assert (await lab.call("PATCH", session, token_limit=5_000))["memory"]["limit"] == 5_000
    again = await lab.call("PATCH", session, token_limit=None)
    assert again["memory"]["limit"] == 100 and again["token_limit"] is None
    # one that is lower than what it used already counts before the next turn
    await lab.call("PATCH", session, token_limit=1)
    await flow.ask("Writer", "the last")
    assert "after it" not in models.seen("Writer")


async def test_model_and_mode_go_to_every_agent(
    flow,
    lab,  # noqa: F811
    models,  # noqa: F811
    slow,  # noqa: F811
    db_session,
):
    slow.set()
    await flow.add("Source", "autonomous", cloud=True, model="big")
    await flow.add("Ran", "agent")
    await flow.add("Busy", "plan")
    await flow.add("Chat")
    await flow.ask("Ran", "BLUE")
    slow.clear()
    count = len(models.asked)
    asked = asyncio.create_task(flow.ask("Busy", "long work"))
    await until(lambda: len(models.asked) > count)
    url, source = f"{flow.url}/model", flow.ids["Source"]
    refused = await lab.call("POST", url, 422, agent_id=source)
    assert "cloud_consent" in refused["error"]["message"]
    out = await lab.call("POST", url, agent_id=source, cloud_consent=True)
    assert await flow.names(out["changed"]) == ["Ran"]
    assert await flow.names(out["queued"]) == ["Busy"]
    (missing,) = out["needs_setup"]
    assert missing["id"] == flow.ids["Chat"] and "computer or folder" in missing["why"]
    now = await flow.agents()
    assert now["Ran"]["settings"]["model"] == "big"
    assert now["Ran"]["settings"]["agent"] == {
        **now["Source"]["settings"]["agent"],
        "workspace": WS,
    }
    assert now["Chat"]["settings"]["model"] == "m" and now["Chat"]["next_model"] is None
    assert now["Busy"]["settings"]["agent"]["mode"] == "plan"
    assert now["Busy"]["next_model"] == {"model": "big", "mode": "autonomous"}
    await waiting.look()  # it works still
    assert (await flow.agents())["Busy"]["next_model"]
    slow.set()
    await asked
    await send_all()
    busy = (await flow.agents())["Busy"]
    assert busy["next_model"] is None and busy["settings"]["model"] == "big"
    assert busy["settings"]["agent"]["mode"] == busy["agent"]["mode"] == "autonomous"
    # what it said before is still known to its new model
    await flow.ask("Ran", "Which word?")
    assert "BLUE" in models.seen("Ran") and models.asked[-1][1].model == "big"


async def test_what_the_user_sets_himself_goes_before_a_waiting_model(
    flow,
    lab,  # noqa: F811
    db_session,
):
    agent = await flow.add("One")
    row = await db_session.get(CliSession, uuid.UUID(agent["id"]))
    row.next_model = {"settings": {"model": "x"}, "agent": {"mode": "chat"}, "node_id": None}
    await db_session.commit()
    mine = {**agent["settings"], "model": "mine"}
    changed = await lab.call("PATCH", f"{CLI}/sessions/{agent['id']}", settings=mine)
    assert changed["next_model"] is None
    await send_all()
    assert (await flow.agents())["One"]["settings"]["model"] == "mine"


async def test_a_stopped_agent_has_nothing_to_go_on_with_after_a_clear(lab, db_session):  # noqa: F811
    await lab.bot("One", mode="agent")
    chat = await chat_of(lab, "One")
    made = await lab.call("POST", f"{chat}/agent/messages", 202, prompt="x")
    number = uuid.UUID(made["agent"]["session_id"])
    await runtime.wait(number)
    agent = await db_session.get(AgentSession, number)
    agent.status, agent.last_error = "failed", "no money"
    agent.state = {**agent.state, "retry": datetime.now(UTC).isoformat(), "worktree": None}
    await db_session.commit()
    cleared = await lab.call("POST", f"{chat}/clear")
    assert cleared["agent"]["status"] == "idle" and cleared["agent"]["last_error"] is None
