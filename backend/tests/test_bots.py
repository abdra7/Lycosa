"""Bots (ADR-070): a bot is made once and talked to in many chats. Its chats are
CLI sessions, so these tests are about what only a bot has: its name and
instructions, on and off, its copy, and that it stays out of the other pages."""

import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.agent_runtime import runtime
from app.models import Bot, CliSession, CliWorkspace, LLMUsage, Task, TaskExecution
from app.models.agent_session import AgentApproval, AgentEvent, AgentSession
from tests.conftest import ADMIN_EMAIL, OPERATOR_EMAIL, bearer, login
from tests.llm_helpers import make_account, openai_completion
from tests.test_agent_sessions import (
    AGENT,
    TOOLS,
    WS,
    ScriptedModel,
    agent_settings,
    reply,
    setup,  # noqa: F401
    tool_result,
)

OPENAI_CHAT = "https://api.openai.com/v1/chat/completions"
BOTS = "/api/v1/bots"
CLI = "/api/v1/cli"


class Bots:
    """One user's bots and the calls the app makes for them."""

    def __init__(self, client, headers, settings):
        self.client, self.headers, self.settings = client, headers, settings

    async def call(self, method, path, expect=200, **body):
        kwargs = {"json": body} if body else {}
        r = await self.client.request(method, path, headers=self.headers, **kwargs)
        assert r.status_code == expect, r.text
        return r.json() if r.content else None

    async def make(self, name="Support", expect=201, **fields):
        body = {"name": name, "settings": self.settings, **fields}
        return await self.call("POST", BOTS, expect, **body)

    async def patch(self, bot, expect=200, **fields):
        return await self.call("PATCH", f"{BOTS}/{bot['id']}", expect, **fields)

    async def chat(self, bot, name="First question", expect=201, **fields):
        return await self.call(
            "POST", f"{CLI}/workspaces/{bot['id']}/sessions", expect, name=name, **fields
        )

    async def page(self, bot, chat=None, expect=200):
        query = f"?chat={chat['id']}" if chat else ""
        return await self.call("GET", f"{BOTS}/{bot['id']}{query}", expect)

    async def all(self):
        return {b["name"]: b for b in await self.call("GET", BOTS)}

    async def ask(self, chat, prompt, answer="ok"):
        """One chat prompt. Returns the task and the request the model got."""
        with respx.mock(assert_all_mocked=False) as mock:
            route = mock.post(OPENAI_CHAT).mock(
                return_value=httpx.Response(200, json=openai_completion(answer))
            )
            task = await self.call("POST", f"{CLI}/sessions/{chat['id']}/tasks", 201, prompt=prompt)
        assert task["status"] == "succeeded", task
        return task, json.loads(route.calls.last.request.content)


@pytest.fixture
async def bots(client, db_session, users) -> Bots:
    account = await make_account(
        db_session, "openai", owner=users["admin"].id, key="sk-test-0123456789"
    )
    headers = bearer(await login(client, ADMIN_EMAIL))
    return Bots(client, headers, {"llm_account_id": str(account.id), "model": "gpt-x"})


def text_of(request) -> str:
    return request["messages"][-1]["content"]


# --- making and changing ----------------------------------------------------------


async def test_a_bot_keeps_what_it_is_given(bots):
    plain = await bots.make("Plain")
    assert plain["description"] == plain["instructions"] == ""
    assert plain["stopped"] is False and plain["settings"]["agent"]["mode"] == "chat"
    long = "x" * 5000
    bot = await bots.make(
        "  Helper ",
        description="Answers questions",
        icon="chat",
        color="#22AA88",
        instructions=long,
    )
    assert (bot["name"], bot["color"], bot["icon"]) == ("Helper", "#22aa88", "chat")
    assert bot["instructions"] == long
    changed = await bots.patch(
        bot, name="Helper 2", description="", color=None, instructions=" Be short. "
    )
    assert (changed["name"], changed["description"]) == ("Helper 2", "")
    assert (changed["color"], changed["instructions"]) == (None, "Be short.")
    assert set(await bots.all()) == {"Plain", "Helper 2"}


async def test_what_a_bot_refuses(bots):
    bot = await bots.make()
    for wrong in (
        {"instructions": "x" * 5001},
        {"description": "x" * 301},
        {"color": "red"},
        {"icon": "<svg>"},
        {"name": " "},
        {"name": None},
        {"settings": None},
        {"stopped": True},  # Start and Stop have their own routes
        {"unknown": 1},
    ):
        await bots.patch(bot, 422, **wrong)
    # a copy of a project belongs to the agents of a workflow
    agent = {"mode": "chat", "worktree": True}
    await bots.patch(bot, 422, settings={**bots.settings, "agent": agent})
    assert (await bots.all())["Support"]["settings"] == bot["settings"]


async def test_names_are_unique_among_a_users_bots(bots):
    await bots.make("Lab")
    again = await bots.client.post(BOTS, headers=bots.headers, json={"name": "lab"})
    assert again.status_code == 409 and "bot" in again.json()["error"]["message"]
    other = await bots.make("Other")
    await bots.patch(other, 409, name="LAB")
    # a CLI workspace and a workflow may have the same name
    for kind in ("cli", "workflow"):
        await bots.call("POST", f"{CLI}/workspaces", 201, name="Lab", kind=kind)


async def test_bots_stay_out_of_the_cli_and_the_workflows(bots):
    bot = await bots.make()
    for kind in ("", "?kind=cli", "?kind=workflow"):
        assert await bots.call("GET", f"{CLI}/workspaces{kind}") == []
    await bots.call("GET", f"{CLI}/workspaces?kind=bot", 422)
    await bots.call("POST", f"{CLI}/workspaces", 422, name="X", kind="bot")
    # nor can the routes of a workflow touch one
    await bots.call("PATCH", f"{CLI}/workspaces/{bot['id']}", 404, name="X")
    await bots.call("DELETE", f"{CLI}/workspaces/{bot['id']}", 404)
    await bots.call("GET", f"{CLI}/workspaces/{bot['id']}/board", 404)


# --- what its model is told -------------------------------------------------------


async def test_the_model_knows_the_bots_name_and_instructions(bots):
    bot = await bots.make("Mira", instructions="Answer in one line.")
    chat = await bots.chat(bot, "About the tides")
    _, sent = await bots.ask(chat, "hi")
    assert "You are Mira." in text_of(sent) and "Answer in one line." in text_of(sent)
    assert "About the tides" not in text_of(sent)
    # a change counts in the open chat, from its next message on
    await bots.patch(bot, name="Nora", instructions="Answer in French.")
    _, sent = await bots.ask(chat, "again")
    assert "You are Nora." in text_of(sent) and "Answer in French." in text_of(sent)
    assert "Mira" not in text_of(sent) and "one line" not in text_of(sent)
    # without instructions it still knows who it is
    await bots.patch(bot, instructions="")
    _, sent = await bots.ask(chat, "who are you?")
    assert text_of(sent).startswith("You are Nora.\n\n")


async def test_a_chat_uses_the_bots_settings_and_not_its_own(bots):
    bot = await bots.make()
    chat = await bots.chat(bot, settings={"route": "cheap"})
    assert chat["settings"]["model"] == "gpt-x" and chat["settings"]["route"] is None
    # a chat can get another title, but not settings of its own
    path = f"{CLI}/sessions/{chat['id']}"
    assert (await bots.call("PATCH", path, name="Tides"))["name"] == "Tides"
    await bots.call("PATCH", path, 422, settings={"route": "cheap"})
    await bots.call("PATCH", path, 422, node_id=None)
    await bots.patch(bot, settings={**bots.settings, "model": "gpt-y"})
    _, sent = await bots.ask(chat, "hi")
    assert sent["model"] == "gpt-y"


async def test_a_cli_session_keeps_settings_of_its_own(bots):
    lab = await bots.call("POST", f"{CLI}/workspaces", 201, name="Lab")
    made = await bots.chat(lab, "test", settings=bots.settings)
    path = f"{CLI}/sessions/{made['id']}"
    changed = await bots.call("PATCH", path, settings={**bots.settings, "model": "gpt-z"})
    assert changed["settings"]["model"] == "gpt-z"
    _, sent = await bots.ask(made, "hi")
    assert sent["model"] == "gpt-z" and text_of(sent) == "hi"


# --- on and off -------------------------------------------------------------------


async def test_a_stopped_bot_refuses_messages(bots):
    bot = await bots.make()
    chat = await bots.chat(bot)
    assert (await bots.call("POST", f"{BOTS}/{bot['id']}/stop"))["stopped"] is True
    r = await bots.client.post(
        f"{CLI}/sessions/{chat['id']}/tasks", headers=bots.headers, json={"prompt": "hi"}
    )
    assert r.status_code == 409 and "stopped" in r.json()["error"]["message"]
    assert (await bots.page(bot, chat))["chat"]["tasks"] == []
    assert (await bots.call("POST", f"{BOTS}/{bot['id']}/start"))["stopped"] is False
    await bots.ask(chat, "hi")


# --- tools ------------------------------------------------------------------------


@pytest.fixture
def worker(client, setup):  # noqa: F811
    """A user whose computer runs an agent, and a bot that may use it."""
    return SimpleNamespace(setup=setup, bots=Bots(client, setup.headers, agent_settings(setup)))


async def tell(worker, chat, prompt="do it", expect=202):
    out = await worker.bots.call(
        "POST", f"{CLI}/sessions/{chat['id']}/agent/messages", expect, prompt=prompt
    )
    if expect == 202:
        await runtime.wait(uuid.UUID(out["agent"]["session_id"]))
    return out


async def test_a_bot_with_tools_asks_and_can_be_undone(worker, monkeypatch):
    model = ScriptedModel(
        monkeypatch,
        reply("", [("c1", "create_file", {"path": "x.txt", "content": "hi"})]),
        reply("Made it."),
        reply("Again."),
    )
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        run = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=tool_result("c1", "create_file"))
        )
        undo = mock.post(f"{AGENT}/tools/rollback").mock(
            return_value=httpx.Response(200, json={"restored": [], "removed": ["x.txt"]})
        )
        bot = await worker.bots.make("Files", instructions="Keep files tidy.")
        chat = await worker.bots.chat(bot, "Tidy up")
        agent = (await tell(worker, chat))["agent"]["session_id"]
        assert not run.called
        waiting = (await worker.bots.all())["Files"]["last_chat"]
        assert waiting["agent"]["status"] == "awaiting_approval"
        events = await worker.bots.call("GET", f"/api/v1/agent/sessions/{agent}/events")
        approval = next(e for e in events if e["kind"] == "approval_requested")["payload"]
        await worker.bots.call(
            "POST",
            f"/api/v1/agent/sessions/{agent}/approvals/{approval['approval_id']}",
            decision="approve",
        )
        await runtime.wait(uuid.UUID(agent))
        assert run.call_count == 1
        await worker.bots.call(
            "POST", f"/api/v1/agent/sessions/{agent}/rollback", checkpoint_id="a" * 32
        )
        assert undo.called
        # its name and job, from the bot, and what changed since
        system = model.requests[0].system
        assert "You are Files. Your job: Keep files tidy." in system and "Tidy up" not in system
        await worker.bots.patch(bot, name="Order", instructions="")
        await tell(worker, chat, "more")
    system = model.requests[-1].system
    assert "You are Order." in system and "Keep files tidy" not in system


def with_tools(*more):
    names = [{"id": n, "risk": "external", "description": "", "parameters": {}} for n in more]
    return {**TOOLS, "tools": [*TOOLS["tools"], *names]}


@pytest.mark.parametrize(
    ("mode", "more", "told"),
    [
        ("agent", (), "Web search is off on this computer now."),
        ("plan", (), "Web search is off on this computer now."),
        ("agent", ("mcp__lycosa_web__web_search",), None),
        ("plan", ("mcp__lycosa_web__web_search",), "Web search doesn't work in the mode Plan."),
        # a server of the user's own may search the web: nothing is claimed
        ("agent", ("mcp__brave__search",), None),
    ],
)
async def test_a_bot_is_told_when_it_has_no_web_search(worker, monkeypatch, mode, more, told):
    # found by the owner, 2026-12-26: a small model that had to find out by itself
    # tried curl instead of saying that it can't search
    model = ScriptedModel(monkeypatch, reply("ok"))
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=with_tools(*more)))
        agent = {**worker.bots.settings["agent"], "mode": mode}
        bot = await worker.bots.make(settings={**worker.bots.settings, "agent": agent})
        await tell(worker, await worker.bots.chat(bot))
    system = model.requests[0].system
    assert (told in system) if told else ("Web search" not in system)


async def test_a_cli_session_is_told_nothing_about_web_search(worker, monkeypatch):
    model = ScriptedModel(monkeypatch, reply("ok"))
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        own = await worker.bots.call("POST", f"{CLI}/workspaces", 201, name="Not a bot")
        await tell(worker, await worker.bots.chat(own, settings=worker.bots.settings))
    assert "Web search" not in model.requests[0].system


async def test_stopping_ends_a_turn_that_waits(worker, monkeypatch, db_session):
    ScriptedModel(monkeypatch, reply("", [("c1", "create_file", {"path": "a", "content": ""})]))
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        bot = await worker.bots.make()
        chat = await worker.bots.chat(bot)
        agent = (await tell(worker, chat))["agent"]["session_id"]
        await worker.bots.call("DELETE", f"{BOTS}/{bot['id']}", 409)
        await worker.bots.call("POST", f"{BOTS}/{bot['id']}/stop")
        await tell(worker, chat, expect=409)
    now = await worker.bots.call("GET", f"/api/v1/agent/sessions/{agent}")
    assert now["status"] == "stopped"
    assert (await db_session.scalars(select(AgentApproval.status))).all() == ["expired"]


async def test_tools_need_consent_and_an_allowed_folder(worker, users, db_session):
    cloud = await make_account(db_session, "openai", owner=users["operator"].id)
    await db_session.commit()
    s = worker.setup
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        for wrong in (
            agent_settings(s, account_id=cloud.id),
            agent_settings(s, agent={"workspace": "/etc"}),
        ):
            await worker.bots.make("No", 422, settings=wrong)
        bot = await worker.bots.make(settings=agent_settings(s, "chat"))
        await worker.bots.patch(bot, 422, settings=agent_settings(s, account_id=cloud.id))
        yes = agent_settings(s, account_id=cloud.id, cloud_consent=True)
        assert (await worker.bots.patch(bot, settings=yes))["settings"]["agent"]["mode"] == "agent"


async def test_a_model_that_misses_the_format_leaves_the_bots_mode_alone(worker, monkeypatch):
    """A CLI session drops to Chat after the second time. A bot's mode is the
    bot's, for all its chats, so nothing may say that it changed."""
    bad = reply('Sure! {"tool": "create_file"}')
    ScriptedModel(monkeypatch, *[bad] * 6)
    monkeypatch.setattr(runtime, "tool_strategy", lambda *_: runtime.PROMPT_JSON)
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        bot = await worker.bots.make()
        chat = await worker.bots.chat(bot)
        await tell(worker, chat)
        await tell(worker, chat)
    page = await worker.bots.page(bot, chat)
    assert page["bot"]["settings"]["agent"]["mode"] == "agent"
    agent = page["chat"]["agent"]
    assert agent["status"] == "failed" and "Chat mode" not in agent["last_error"]


async def test_an_api_key_gets_no_tools(client, users, worker):
    admin = bearer(await login(client, ADMIN_EMAIL))
    made = await client.post(
        "/api/v1/admin/api-keys", headers=admin, json={"name": "k", "role": "operator"}
    )
    key = Bots(client, {"X-API-Key": made.json()["api_key"]}, {})
    await key.make("No", 403, settings=agent_settings(worker.setup))
    await key.make("Yes", settings={})


# --- copies -----------------------------------------------------------------------


async def test_a_copy_gets_no_folder_no_tools_and_no_consent(worker):
    s = worker.setup
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        settings = agent_settings(s, cloud_consent=True, knowledge_collection="private")
        look = {"description": "Tidies", "icon": "folder", "color": "#22aa88"}
        bot = await worker.bots.make("Files", instructions="Tidy.", settings=settings, **look)
        copy = await worker.bots.call("POST", f"{BOTS}/{bot['id']}/duplicate", 201)
    assert copy["name"] == "Files copy" and copy["instructions"] == "Tidy."
    assert {k: copy[k] for k in look} == look
    assert copy["settings"]["llm_account_id"] == str(s.account.id)
    assert copy["settings"]["model"] == "qwen"
    assert copy["settings"]["knowledge_collection"] is None
    assert copy["settings"]["agent"] == {
        "mode": "chat",
        "node_id": None,
        "workspace": None,
        "cloud_consent": False,
        "worktree": False,
        "browser": None,
    }
    assert copy["last_chat"] is None and copy["stopped"] is False
    # its name stays unique, and never gets too long
    again = await worker.bots.call("POST", f"{BOTS}/{bot['id']}/duplicate", 201)
    assert again["name"] == "Files copy 2"
    long = await worker.bots.make("n" * 60, settings={})
    copied = await worker.bots.call("POST", f"{BOTS}/{long['id']}/duplicate", 201)
    assert copied["name"] == "n" * 55 + " copy"


# --- whose it is ------------------------------------------------------------------


async def test_nobody_else_sees_or_changes_a_bot(client, bots):
    bot = await bots.make()
    chat = await bots.chat(bot)
    other = Bots(client, bearer(await login(client, OPERATOR_EMAIL)), {})
    assert await other.all() == {}
    await other.page(bot, expect=404)
    await other.patch(bot, 404, name="Mine")
    await other.call("DELETE", f"{BOTS}/{bot['id']}", 404)
    for what in ("start", "stop", "duplicate"):
        await other.call("POST", f"{BOTS}/{bot['id']}/{what}", 404)
    await other.chat(bot, expect=404)
    await other.call("POST", f"{CLI}/sessions/{chat['id']}/tasks", 404, prompt="hi")
    # and a workspace that isn't a bot is none
    lab = await bots.call("POST", f"{CLI}/workspaces", 201, name="Lab")
    await bots.page(lab, expect=404)
    await bots.call("DELETE", f"{BOTS}/{lab['id']}", 404)
    assert (await bots.all())["Support"]["id"] == bot["id"]


# --- what the page shows ----------------------------------------------------------


async def test_the_cards_come_in_one_request_with_the_newest_chat(bots, db_session):
    bot, quiet = await bots.make("Busy"), await bots.make("Quiet")
    old, new = await bots.chat(bot, "Old"), await bots.chat(bot, "New")
    await bots.ask(new, "one")
    await bots.ask(new, "two", answer="the second answer")
    row = await db_session.get(CliSession, uuid.UUID(old["id"]))
    row.updated_at = row.created_at.replace(year=2020)
    await db_session.commit()
    cards = await bots.all()
    last = cards["Busy"]["last_chat"]
    assert last["name"] == "New" and [t["payload"]["prompt"] for t in last["tasks"]] == ["two"]
    assert cards["Busy"]["chat_count"] == 2
    assert cards["Quiet"]["last_chat"] is None and cards["Quiet"]["chat_count"] == 0

    page = await bots.page(bot, new)
    assert page["bot"]["name"] == "Busy"
    assert [c["name"] for c in page["chats"]] == ["New", "Old"]
    assert [t["payload"]["prompt"] for t in page["chat"]["tasks"]] == ["one", "two"]
    assert (await bots.page(bot))["chat"] is None
    await bots.page(quiet, new, expect=404)  # another bot's chat


# --- the task history, and deleting -----------------------------------------------


async def test_the_task_history_shows_no_bots_chats(bots):
    chat = await bots.chat(await bots.make())
    lab = await bots.call("POST", f"{CLI}/workspaces", 201, name="Lab")
    flow = await bots.call("POST", f"{CLI}/workspaces", 201, name="Flow", kind="workflow")
    for made, prompt in (
        (chat, "secret"),
        (await bots.chat(lab, settings=bots.settings), "cli"),
        (await bots.chat(flow, settings=bots.settings), "flow"),
    ):
        await bots.ask(made, prompt)
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(return_value=httpx.Response(200, json=openai_completion("ok")))
        await bots.call("POST", "/api/v1/tasks", 201, prompt="plain", **bots.settings)
    listed = await bots.call("GET", "/api/v1/tasks")
    assert [t["payload"]["prompt"] for t in listed] == ["plain", "flow", "cli"]


async def test_deleting_takes_the_chats_along(bots, db_session):
    bot = await bots.make()
    first, second = await bots.chat(bot), await bots.chat(bot, "Second")
    await bots.ask(first, "one")
    await bots.ask(second, "two")
    used = await db_session.scalar(select(func.count()).select_from(LLMUsage))
    await bots.call("DELETE", f"{CLI}/sessions/{first['id']}", 204)
    left = [t.payload["prompt"] for t in await db_session.scalars(select(Task))]
    assert left == ["two"]
    await bots.call("DELETE", f"{BOTS}/{bot['id']}", 204)
    db_session.expire_all()
    for model in (Bot, CliWorkspace, CliSession, Task, TaskExecution):
        assert await db_session.scalar(select(func.count()).select_from(model)) == 0, model
    assert await bots.call("GET", "/api/v1/tasks") == []
    # what was used stays counted
    assert await db_session.scalar(select(func.count()).select_from(LLMUsage)) == used > 0


async def test_deleting_a_bot_with_tools_leaves_nothing(worker, monkeypatch, db_session):
    ScriptedModel(monkeypatch, reply("Hello."))
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
        bot = await worker.bots.make()
        await tell(worker, await worker.bots.chat(bot))
        await worker.bots.call("DELETE", f"{BOTS}/{bot['id']}", 204)
    for model in (AgentSession, AgentEvent, CliSession, Bot):
        assert await db_session.scalar(select(func.count()).select_from(model)) == 0, model
    assert WS  # the folder itself is never touched: no call left for the computer
    assert not [c for c in mock.calls if c.request.method != "GET"]
