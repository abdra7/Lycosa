"""Messages written while something works (ADR-089): the queue, steering, Stop."""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from app.agent_runtime import runtime
from app.api.v1 import waiting
from app.models import Attachment, WaitingMessage
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_attachments import LOG, chat_of, pasted
from tests.test_bot_groups import (  # noqa: F401 — pytest fixtures
    GROUPS,
    READ,
    WRITE,
    computer,
    lab,
    models,
    reply,
    until,
)
from tests.test_run_from_an_answer import files_bot

WAIT = "/api/v1/waiting"


def place(url):
    return url.rsplit("/", 1)[-1]


async def wait_for(lab, chat, text, expect=202, **more):  # noqa: F811
    return await lab.call("POST", WAIT, expect, session_id=place(chat), text=text, **more)


async def send_all(rounds=6):
    """What the background loop does, until nothing more begins."""
    for _ in range(rounds):
        await waiting.look()
        await waiting.settled()
        for agent in runtime.live_sessions():
            await runtime.wait(agent)


async def page_of(lab, bot, chat):  # noqa: F811
    return (await lab.call("GET", f"/api/v1/bots/{lab.bots[bot]}?chat={place(chat)}"))["chat"]


@pytest.fixture
def slow(models):  # noqa: F811
    """The model answers only after `.set()`."""
    models.gate = asyncio.Event()
    return models.gate


async def test_plain_answers_come_one_after_the_other(lab, models, slow):  # noqa: F811
    await lab.bot("One")
    chat = await chat_of(lab, "One")
    first = asyncio.create_task(lab.call("POST", f"{chat}/tasks", 201, prompt="first"))
    await until(lambda: models.asked)
    await wait_for(lab, chat, "second [pasted-text-1.txt]", attachments=pasted())
    await wait_for(lab, chat, "third", steer=True)  # no steps to read it in, so it waits too
    shown = (await page_of(lab, "One", chat))["waiting"]
    assert [(w["text"], w["steer"], w["held"]) for w in shown] == [
        ("second [pasted-text-1.txt]", False, False),
        ("third", False, False),
    ]
    assert shown[0]["attachments"][0]["chars"] == len(LOG)
    await waiting.look()
    await waiting.settled()
    assert len(models.asked) == 1  # nothing goes out before the answer is there
    slow.set()
    await first
    await send_all()
    session = await page_of(lab, "One", chat)
    assert [t["payload"]["prompt"] for t in session["tasks"]] == [
        "first",
        "second [pasted-text-1.txt]",
        "third",
    ]
    assert session["waiting"] == [] and LOG in models.seen("One", 1)


async def test_an_agent_reads_it_before_its_next_step(lab, models, computer):  # noqa: F811
    chat, agent = await files_bot(lab)
    models.asked.clear()
    computer.gate = asyncio.Event()
    models.replies["Files"] = [reply("", [READ]), reply("Read, without January.")]
    await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Read it")
    await until(lambda: computer.did)
    await wait_for(lab, chat, "Leave out January", steer=True)
    assert (await page_of(lab, "Files", chat))["waiting"][0]["steer"] is True
    computer.gate.set()
    await runtime.wait(agent)
    last = models.asked[-1][1].messages
    assert [m.role.value for m in last[-3:]] == ["assistant", "tool", "user"]
    assert (
        last[-1].text().startswith("Leave out January") and "go on with the task" in last[-1].text()
    )
    events = await lab.call("GET", f"/api/v1/agent/sessions/{agent}/events")
    steered = next(e for e in events if e["payload"].get("steered"))
    assert steered["payload"]["text"] == "Leave out January"
    session = await page_of(lab, "Files", chat)
    assert session["waiting"] == [] and session["agent"]["status"] == "idle"
    # an answer in the mode Chat afterwards knows one question, with what was added
    settings = {**session["settings"], "agent": {"mode": "chat"}}
    await lab.call("PATCH", f"/api/v1/bots/{lab.bots['Files']}", settings=settings)
    await lab.call("POST", f"{chat}/tasks", 201, prompt="And now?")
    assert "User: Read it\n\nLeave out January\nAssistant: Read, without" in models.seen("Files")


async def test_what_came_after_the_last_step_is_sent_as_the_next_message(
    lab,  # noqa: F811
    models,  # noqa: F811
    computer,  # noqa: F811
    slow,
):
    await lab.bot("Files", mode="agent")
    chat = await chat_of(lab, "Files")
    await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Hello")
    await until(lambda: models.asked)
    await wait_for(lab, chat, "And shorter", steer=True)
    slow.set()
    await send_all()
    assert len(models.asked) == 2 and "And shorter" in models.seen("Files")
    now = await page_of(lab, "Files", chat)
    assert now["waiting"] == []
    # how far the timeline goes, for a page that looked only before and after all of it
    events = await lab.call("GET", f"/api/v1/agent/sessions/{now['agent']['session_id']}/events")
    assert now["agent"]["events"] == events[-1]["seq"] + 1


async def test_it_is_no_yes_to_an_open_question(lab, models, computer):  # noqa: F811
    chat, agent = await files_bot(lab)
    models.replies["Files"] = [reply("", [WRITE]), reply("Done.")]
    await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Write it")
    await runtime.wait(agent)
    await wait_for(lab, chat, "yes", steer=True)
    await wait_for(lab, chat, "then the next")
    await send_all()
    session = await page_of(lab, "Files", chat)
    assert session["agent"]["status"] == "awaiting_approval" and not computer.did
    assert len(session["waiting"]) == 2


async def test_after_stop_nothing_starts_by_itself(lab, models, computer):  # noqa: F811
    chat, agent = await files_bot(lab)
    computer.gate = asyncio.Event()
    models.replies["Files"] = [reply("", [READ]), reply("Read.")]
    await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Read it")
    await until(lambda: computer.did)
    waits = await wait_for(lab, chat, "next")
    await wait_for(lab, chat, "now", steer=True)
    stopping = asyncio.create_task(lab.call("POST", f"/api/v1/agent/sessions/{agent}/stop"))
    await asyncio.sleep(0.05)
    computer.gate.set()
    await stopping
    await send_all()
    shown = (await page_of(lab, "Files", chat))["waiting"]
    assert [(w["text"], w["held"], w["steer"]) for w in shown] == [
        ("next", True, False),
        ("now", True, False),
    ]
    models.replies["Files"] = None
    await lab.call("POST", f"{WAIT}/{waits['id']}/send", 202)
    await send_all()
    assert [w["text"] for w in (await page_of(lab, "Files", chat))["waiting"]] == ["now"]
    assert "next" in models.seen("Files")


async def test_stop_of_a_plain_answer_holds_it_too(lab, models, slow):  # noqa: F811
    await lab.bot("One")
    chat = await chat_of(lab, "One")
    first = asyncio.create_task(lab.call("POST", f"{chat}/tasks", 201, prompt="first"))
    await until(lambda: models.asked)
    await wait_for(lab, chat, "second")
    session = await lab.call("POST", f"{chat}/tasks/stop")
    await first
    assert session["waiting"][0]["held"] is True
    await send_all()
    assert len(models.asked) == 1


async def test_after_a_failure_it_waits_and_says_why(lab, models, slow):  # noqa: F811
    await lab.bot("One")
    chat = await chat_of(lab, "One")
    models.replies["One"] = ValueError("no money")
    first = asyncio.create_task(lab.call("POST", f"{chat}/tasks", 201, prompt="first"))
    await until(lambda: models.asked)
    waits = await wait_for(lab, chat, "second")
    slow.set()
    await first
    await send_all()
    shown = (await page_of(lab, "One", chat))["waiting"]
    assert (shown[0]["held"], shown[0]["problem"]) == (True, waiting.FAILED)
    models.replies["One"] = None
    await lab.call("POST", f"{WAIT}/{waits['id']}/send", 202)
    await send_all()
    assert "second" in models.seen("One")


async def test_one_that_cant_be_sent_says_why(lab, models, slow):  # noqa: F811
    await lab.bot("One")
    chat = await chat_of(lab, "One")
    first = asyncio.create_task(lab.call("POST", f"{chat}/tasks", 201, prompt="first"))
    await until(lambda: models.asked)
    await wait_for(lab, chat, "second")
    slow.set()
    await first
    await lab.call("POST", f"/api/v1/bots/{lab.bots['One']}/stop")
    await send_all()
    shown = (await page_of(lab, "One", chat))["waiting"]
    assert shown[0]["problem"] == "This bot is stopped. Start it to send messages."


async def test_it_is_taken_out_whole_and_leaves_nothing(lab, models, db_session):  # noqa: F811
    await lab.bot("One")
    chat = await chat_of(lab, "One")
    waits = await wait_for(lab, chat, "see [pasted-text-1.txt]", attachments=pasted())
    url = f"{WAIT}/{waits['id']}"
    other = bearer(await login(lab.client, ADMIN_EMAIL))
    assert (await lab.client.delete(url, headers=other)).status_code == 404
    assert (await lab.client.post(f"{url}/send", headers=other)).status_code == 404
    taken = await lab.call("DELETE", url)
    assert taken == {"text": "see [pasted-text-1.txt]", "attachments": pasted()}
    await lab.call("DELETE", url, 404)
    assert await db_session.scalar(select(func.count()).select_from(Attachment)) == 0


async def test_it_goes_with_its_chat_and_there_is_a_limit(lab, models, db_session):  # noqa: F811
    await lab.bot("One")
    chat = await chat_of(lab, "One")
    for n in range(20):
        await wait_for(lab, chat, str(n))
    await wait_for(lab, chat, "too many", expect=409)
    await lab.call("DELETE", chat, 204)
    assert await db_session.scalar(select(func.count()).select_from(WaitingMessage)) == 0


async def test_a_message_for_nowhere_or_for_two_places_is_refused(lab):  # noqa: F811
    await lab.call("POST", WAIT, 422, text="x")
    nowhere = str(uuid.uuid4())
    await lab.call("POST", WAIT, 422, text="x", session_id=nowhere, group_id=nowhere)
    await lab.call("POST", WAIT, 404, text="x", session_id=nowhere)
    await lab.call("POST", WAIT, 404, text="x", group_id=nowhere)


# --- groups -----------------------------------------------------------------------------


async def test_a_group_steers_the_next_bot_and_then_takes_the_queue(lab, models, slow):  # noqa: F811
    for name in ("One", "Two"):
        await lab.bot(name)
    group = await lab.group("One", "Two", routing_mode="everyone")
    page = await lab.send(group, "Compare them", finish=False)
    await until(lambda: models.asked)
    await lab.call("POST", WAIT, 202, group_id=group, text="Only 2026", steer=True)
    await lab.call("POST", WAIT, 202, group_id=group, text="@One and now 2025")
    assert [w["text"] for w in (await lab.page(group))["waiting"]] == [
        "Only 2026",
        "@One and now 2025",
    ]
    slow.set()
    await lab.over(page["group"]["run"]["id"])
    assert "Only 2026" not in models.seen("One", 0)
    told = models.seen("Two")
    assert "the user added this to the message that you answer" in told and "Only 2026" in told
    assert models.names == ["One", "Two"]
    await waiting.look()
    await waiting.settled()
    await lab.over((await lab.page(group))["group"]["run"]["id"])
    after = await lab.page(group)
    assert [m["text"] for m in after["messages"] if m["kind"] == "user"] == [
        "Compare them",
        "Only 2026",
        "@One and now 2025",
    ]
    assert after["waiting"] == [] and models.names == ["One", "Two", "One"]


async def test_stop_of_a_group_holds_its_queue(lab, models, slow):  # noqa: F811
    await lab.bot("One")
    await lab.bot("Two")
    group = await lab.group("One", "Two")
    await lab.send(group, "Hello", finish=False)
    await until(lambda: models.asked)
    await lab.call("POST", WAIT, 202, group_id=group, text="next")
    page = await lab.call("POST", f"{GROUPS}/{group}/stop")
    assert page["waiting"][0]["held"] is True
    await send_all()
    assert len(models.asked) == 1
