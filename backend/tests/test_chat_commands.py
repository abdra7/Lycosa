"""What stands behind "/" in a chat (ADR-091): a provider's own commands, and the search."""

import uuid

import httpx
import respx

from app.agent_runtime import runtime
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_bot_groups import (  # noqa: F401 — pytest fixtures
    CLI,
    computer,
    lab,
    models,
    reply,
)
from tests.test_llm_claude_subscription import AGENT, claude_node, connect
from tests.test_message_pictures import chat_of

COMMANDS = f"{AGENT}/claude/commands"
USAGE = {"name": "usage", "description": "Show plan limits"}


async def test_a_claude_plan_has_the_commands_that_claude_code_names(client, db_session, users):
    node = await claude_node(db_session)
    headers = bearer(await login(client, ADMIN_EMAIL))
    account = (await connect(client, headers, node.id)).json()
    url = f"/api/v1/llm/accounts/{account['id']}/commands"
    with respx.mock(assert_all_called=False) as mock:
        mock.get(COMMANDS).mock(return_value=httpx.Response(200, json={"commands": [USAGE]}))
        run = mock.post(f"{COMMANDS}/usage").mock(
            return_value=httpx.Response(200, json={"text": "Current session: 27% used"})
        )
        assert (await client.get(url, headers=headers)).json() == [USAGE]
        said = await client.post(f"{url}/usage", headers=headers)
        assert said.json() == {"text": "Current session: 27% used"}
        assert run.calls.last.request.headers["X-Lycosa-Owner"]
        assert (await client.post(f"{url}/..%2Fcomplete", headers=headers)).status_code in (
            404,
            422,
        )
        # a lycosa-agent from before: no commands, and no error either
        mock.get(COMMANDS).mock(return_value=httpx.Response(404, json={"detail": "Not Found"}))
        assert (await client.get(url, headers=headers)).json() == []


async def test_other_providers_have_none(lab):  # noqa: F811
    url = f"/api/v1/llm/accounts/{lab.cloud}/commands"
    assert await lab.call("GET", url) == []
    assert (await lab.client.post(f"{url}/usage", headers=lab.headers)).status_code >= 400


async def test_the_search_finds_words_in_every_kind_of_chat(lab, models, client, users):  # noqa: F811
    for name in ("One", "Two"):
        await lab.bot(name)
    await lab.bot("Tools", mode="agent")
    models.replies["One"] = [reply("The Blue invoice is in\nthe folder 100%_done.")]
    chat = await chat_of(lab, "One")
    await lab.call("POST", f"{chat}/tasks", 201, prompt="Where is the invoice for قهوة?")
    tools = await chat_of(lab, "Tools")
    session = await lab.call("POST", f"{tools}/agent/messages", 202, prompt="Sort the invoices")
    await runtime.wait(uuid.UUID(session["agent"]["session_id"]))
    group = await lab.group("One", "Two")
    await lab.send(group, "@Two an invoice here?")

    async def find(words):
        r = await client.get(f"{CLI}/search", headers=lab.headers, params={"q": words})
        assert r.status_code == 200, r.text
        return [(f["kind"], f["place"], f["mine"]) for f in r.json()], r.json()

    places, all_found = await find("INVOICE")
    assert set(places) == {
        ("group", "Report", True),
        ("bot", "Tools", True),
        ("bot", "One", True),
        ("bot", "One", False),
    }
    assert places[0][0] == "group"  # the newest first
    assert all_found[0]["session_id"] is None and all_found[0]["place_id"] == group
    places, found = await find("invoice blue")
    assert places == [("bot", "One", False)]
    assert found[0]["text"] == "The Blue invoice is in the folder 100%_done."
    assert (await find("قهوة"))[0] == [("bot", "One", True)]
    assert (await find("100%_d"))[0] == [("bot", "One", False)]
    assert (await find("100__d"))[0] == []  # a sign is a sign, no wildcard
    other = bearer(await login(client, ADMIN_EMAIL))
    r = await client.get(f"{CLI}/search", headers=other, params={"q": "invoice"})
    assert r.json() == []
