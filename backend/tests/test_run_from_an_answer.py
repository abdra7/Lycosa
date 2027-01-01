"""The button Run on a code block (ADR-088): a command that the user read and said yes to."""

import asyncio
import uuid

from sqlalchemy import select

from app.agent_runtime import runtime
from app.models import AuditLog
from tests.test_attachments import chat_of
from tests.test_bot_groups import (  # noqa: F401 — pytest fixtures
    BOTS,
    CLI,
    computer,
    lab,
    models,
)

AGENTS = "/api/v1/agent/sessions"


async def files_bot(lab, mode="agent"):  # noqa: F811
    """A bot with a folder, after its first answer. Returns (its chat, its agent)."""
    await lab.bot("Files", mode=mode)
    chat = await chat_of(lab, "Files")
    session = await lab.call("POST", f"{chat}/agent/messages", 202, prompt="How do I build it?")
    agent = uuid.UUID(session["agent"]["session_id"])
    await runtime.wait(agent)
    return chat, agent


async def test_it_runs_on_the_agents_way_and_shows_in_the_chat(
    lab,  # noqa: F811
    computer,  # noqa: F811
    models,  # noqa: F811
    db_session,
):
    chat, agent = await files_bot(lab)
    session = await lab.call("POST", f"{chat}/agent/commands", 202, command="npm run build")
    assert session["agent"]["status"] == "running"
    await runtime.wait(agent)
    assert computer.did == [("run_command", {"command": "npm run build", "cwd": "."})]
    events = await lab.call("GET", f"{AGENTS}/{agent}/events")
    call, result = events[-2:]
    assert (call["kind"], call["payload"]["by"]) == ("tool_call", "user")
    assert (result["kind"], result["payload"]["status"]) == ("tool_result", "succeeded")
    assert result["payload"]["command"]["command"] == "npm run build"
    assert (await lab.call("GET", f"{AGENTS}/{agent}"))["status"] == "idle"
    done = await db_session.scalars(
        select(AuditLog.detail).where(AuditLog.action == "agent.tool.execute")
    )
    assert [(d["command"], d["by"]) for d in done] == [("npm run build", "user")]


async def test_no_model_is_asked_and_the_next_message_brings_the_output(
    lab,  # noqa: F811
    computer,  # noqa: F811
    models,  # noqa: F811
):
    chat, agent = await files_bot(lab)
    await lab.call("POST", f"{chat}/agent/commands", 202, command="npm run build")
    await runtime.wait(agent)
    assert len(models.asked) == 1
    for _ in range(2):
        await lab.call("POST", f"{chat}/agent/messages", 202, prompt="Why did it fail?")
        await runtime.wait(agent)
    newest = models.asked[-2][1].messages[-1].text()
    assert "<ran>\n$ npm run build" in newest and "the user ran these commands" in newest
    assert "<ran>" not in models.asked[-1][1].messages[-1].text()  # once is enough


async def test_what_is_refused(lab, computer):  # noqa: F811
    chat, agent = await files_bot(lab, mode="plan")
    run = f"{chat}/agent/commands"
    refused = await lab.call("POST", run, 409, command="rm -rf build")
    assert "Plan mode" in str(refused)
    await lab.call("POST", run, 422, command=" ")
    await lab.call("POST", f"{AGENTS}/{agent}/rules", 201, kind="deny", pattern="git push *")
    await lab.bot("Chat")
    plain = await chat_of(lab, "Chat")
    await lab.call("POST", f"{plain}/agent/commands", 409, command="ls")  # it has no folder
    assert computer.did == []


async def test_a_no_of_the_user_counts_here_too(lab, computer):  # noqa: F811
    chat, agent = await files_bot(lab)
    await lab.call("POST", f"{AGENTS}/{agent}/rules", 201, kind="deny", pattern="git push *")
    refused = await lab.call("POST", f"{chat}/agent/commands", 409, command="git push origin main")
    assert "Blocked by your rule" in str(refused) and computer.did == []
    await lab.call("POST", f"{BOTS}/{lab.bots['Files']}/stop")
    await lab.call("POST", f"{chat}/agent/commands", 409, command="ls")


async def test_one_thing_at_a_time_and_stop_ends_it(lab, computer):  # noqa: F811
    chat, agent = await files_bot(lab)
    computer.gate = asyncio.Event()
    await lab.call("POST", f"{chat}/agent/commands", 202, command="npm run build")
    await lab.call("POST", f"{chat}/agent/commands", 409, command="ls")
    await lab.call("POST", f"{chat}/agent/messages", 409, prompt="Hello")
    asyncio.get_running_loop().call_later(0.1, computer.gate.set)  # the computer ends it
    assert (await lab.call("POST", f"{AGENTS}/{agent}/stop"))["status"] == "stopped"
    await runtime.wait(agent)
    assert (await lab.call("GET", f"{AGENTS}/{agent}"))["status"] == "stopped"


async def test_a_chat_of_a_group_has_no_such_door(lab, computer, db_session):  # noqa: F811
    from app.models import BotGroupMember

    await lab.bot("Files", mode="agent")
    await lab.bot("Two")
    await lab.group("Files", "Two")
    member = BotGroupMember.bot_id == uuid.UUID(lab.bots["Files"])
    behind = await db_session.scalar(select(BotGroupMember.session_id).where(member))
    await lab.call("POST", f"{CLI}/sessions/{behind}/agent/commands", 409, command="ls")
    assert computer.did == []
