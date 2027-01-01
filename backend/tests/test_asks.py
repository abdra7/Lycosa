"""What waits for the user, wherever it works (ADR-093)."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.agent_runtime import runtime
from app.core.events import get_event_bus
from app.models.agent_session import AgentApproval
from app.services import asks
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_attachments import chat_of
from tests.test_bot_groups import (  # noqa: F401 — pytest fixtures
    SECRET,
    WRITE,
    WS,
    computer,
    lab,
    models,
    reply,
    until,
)
from tests.test_memory import flow  # noqa: F401 — pytest fixture

ASKS = "/api/v1/agent/asks"
AGENTS = "/api/v1/agent/sessions"


async def test_one_request_has_all_that_waits_and_an_event_says_only_that(
    lab,  # noqa: F811
    flow,  # noqa: F811
    models,  # noqa: F811
    client,
    users,
    db_session,
):
    bus = get_event_bus()
    heard = bus.subscribe()
    models.replies |= {n: [reply("", [WRITE])] for n in ("Bot", "Writer", "Member")}
    options = [{"answer": "A"}, {"answer": "B"}]
    question = ("q1", "ask_user", {"question": "Which language?", "options": options})
    models.replies["Asker"] = [reply("", [question])]
    for name in ("Bot", "Member", "Asker", "Other"):
        await lab.bot(name, mode="agent")
    chats = {n: await chat_of(lab, n) for n in ("Bot", "Asker")}
    for chat in chats.values():
        made = await lab.call("POST", f"{chat}/agent/messages", 202, prompt="go")
        await runtime.wait(uuid.UUID(made["agent"]["session_id"]))
    await flow.add("Writer", "agent")
    await flow.ask("Writer", "go")
    group = await lab.group("Member", "Other")
    await lab.send(group, "@Member go", finish=False)
    await lab.question(group)

    found = await lab.call("GET", ASKS)
    assert [(a["kind"], a["who"], a["place"]) for a in found] == [
        ("bot", "Bot", ""),
        ("bot", "Asker", ""),
        ("agent", "Writer", "Shop"),
        ("group", "Member", "Report"),
    ]
    first, asker, writer, member = found
    assert first["chat_id"] == chats["Bot"].split("/")[-1] and member["chat_id"] is None
    assert member["place_id"] == group and writer["chat_id"] == flow.ids["Writer"]
    assert first["folder"] == WS and first["computer"] == "box" and first["expires_at"]
    assert asker["event"]["kind"] == "question" and asker["expires_at"] is None
    assert first["event"]["payload"]["tool"] == "create_file"
    other = bearer(await login(client, ADMIN_EMAIL))
    assert (await client.get(ASKS, headers=other)).json() == []
    events = []
    while not heard.empty():
        events.append(heard.get_nowait())
    mine = [e for e in events if e["type"] == asks.EVENT]
    assert len(mine) >= 4 and all(e["data"] == {} for e in mine)

    # decided here or in the chat: it waits no more
    number = first["event"]["payload"]["approval_id"]
    await lab.call("POST", f"{AGENTS}/{first['session_id']}/approvals/{number}", decision="approve")
    await runtime.wait(uuid.UUID(first["session_id"]))
    question = asker["event"]["payload"]["question_id"]
    await lab.call("POST", f"{AGENTS}/{asker['session_id']}/questions/{question}", answer="A")
    await runtime.wait(uuid.UUID(asker["session_id"]))
    await lab.call("POST", f"{AGENTS}/{writer['session_id']}/stop")
    assert [a["who"] for a in await lab.call("GET", ASKS)] == ["Member"]
    assert [e for e in iter_events(heard) if e["type"] == asks.EVENT]
    bus.unsubscribe(heard)
    assert SECRET not in json.dumps(found)


def iter_events(queue):
    while not queue.empty():
        yield queue.get_nowait()


async def test_a_late_yes_is_a_no_and_the_card_can_see_it(lab, models, computer, db_session):  # noqa: F811
    models.replies["Bot"] = [reply("", [WRITE])]
    await lab.bot("Bot", mode="agent")
    chat = await chat_of(lab, "Bot")
    made = await lab.call("POST", f"{chat}/agent/messages", 202, prompt="go")
    agent = made["agent"]["session_id"]
    await runtime.wait(uuid.UUID(agent))
    past = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.execute(update(AgentApproval).values(expires_at=past))
    await db_session.commit()
    (ask,) = await lab.call("GET", ASKS)
    assert datetime.fromisoformat(ask["expires_at"]) < datetime.now(UTC)
    number = ask["event"]["payload"]["approval_id"]
    await lab.call("POST", f"{AGENTS}/{agent}/approvals/{number}", decision="approve")
    await runtime.wait(uuid.UUID(agent))
    assert not [name for name, _ in computer.did if name == "create_file"]
