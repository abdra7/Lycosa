"""How much works now, for an update that stops it (ADR-094)."""

import uuid

from app.agent_runtime import runtime
from app.core.config import get_settings
from app.models import AgentWorkflowRun
from app.services import node_link, work
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node
from tests.test_attachments import chat_of
from tests.test_bot_groups import (  # noqa: F401 — pytest fixtures
    WRITE,
    computer,
    lab,
    models,
    reply,
)
from tests.test_memory import flow  # noqa: F401 — pytest fixture

WORK = "/api/v1/work"
NOTHING = {"agents": 0, "workflows": 0, "groups": 0, "documents": 0, "downloads": 0}


async def test_an_update_hears_of_all_that_works_and_only_how_much(
    lab,  # noqa: F811
    flow,  # noqa: F811
    models,  # noqa: F811
    client,
    users,
    db_session,
):
    assert (await client.get(WORK)).status_code == 401
    assert await lab.call("GET", WORK) == NOTHING
    models.replies |= {n: [reply("", [WRITE])] for n in ("Bot", "Writer", "Member")}
    for name in ("Bot", "Member", "Other"):
        await lab.bot(name, mode="agent")
    chat = await chat_of(lab, "Bot")
    made = await lab.call("POST", f"{chat}/agent/messages", 202, prompt="go")
    await runtime.wait(uuid.UUID(made["agent"]["session_id"]))
    # one chat, also when its turn and its agent are both written down as busy
    assert await lab.call("GET", WORK) == NOTHING | {"agents": 1}
    await flow.add("Writer", "agent")
    await flow.ask("Writer", "go")
    group = await lab.group("Member", "Other")
    await lab.send(group, "@Member go", finish=False)
    await lab.question(group)
    db_session.add(
        AgentWorkflowRun(
            workspace_id=uuid.UUID(flow.url.split("/")[-1]), input="go", status="running", steps={}
        )
    )
    await db_session.commit()
    full = {"agents": 3, "workflows": 1, "groups": 1, "documents": 0, "downloads": 0}
    assert await lab.call("GET", WORK) == full
    # the services stop for everyone on this computer, so another user hears the same numbers
    other = bearer(await login(client, ADMIN_EMAIL))
    assert (await client.get(WORK, headers=other)).json() == full


async def test_a_model_that_comes_now_counts_until_it_is_there_or_fails(
    client, users, db_session, monkeypatch
):
    monkeypatch.setattr(get_settings(), "node_model_install_enabled", True)
    node, seen = await make_node(db_session, "box"), []

    async def call(*_, **__):
        seen.append(work.pulls)
        raise node_link.NodeLinkError(502, "gone")

    monkeypatch.setattr(node_link, "call", call)
    admin = bearer(await login(client, ADMIN_EMAIL))
    url = f"/api/v1/nodes/{node.id}/models"
    assert (await client.post(url, headers=admin, json={"model": "tiny"})).status_code == 502
    assert seen == [1] and work.pulls == 0
