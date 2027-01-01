"""Pictures in a message (ADR-090): what is taken, which models get them, and where they end."""

import base64
import json
import uuid

import pytest
import respx
from sqlalchemy import func, select

from app.agent_runtime import runtime
from app.llm import gateway
from app.llm.errors import InvalidRequestError
from app.llm.types import Message
from app.models import Attachment, LLMUsage
from app.schemas.attachments import MAX_PICTURE_BYTES
from app.services import message_pictures
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_agent_local_model import MODEL, MODELS, computer, ollama, ollama_says
from tests.test_agent_sessions import setup  # noqa: F401 — pytest fixture
from tests.test_bot_groups import (  # noqa: F401 — pytest fixtures
    CLI,
    GROUPS,
    WRITE,
    lab,
    lines_of,
    models,
    reply,
)
from tests.test_bot_groups import computer as agent_computer  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(name="computer")
def _computer(agent_computer):  # noqa: F811
    return agent_computer


def b64(content: bytes) -> str:
    return base64.b64encode(content).decode()


def picture(content="one", name="screen.png"):
    return {"name": name, "data": b64(PNG + content.encode())}


async def chat_of(lab, bot):  # noqa: F811
    made = await lab.call("POST", f"{CLI}/workspaces/{lab.bots[bot]}/sessions", 201, name="Chat")
    return f"{CLI}/sessions/{made['id']}"


def pictures_of(models, name, which=-1):  # noqa: F811
    """What this bot's model saw with one request."""
    request = [r for n, r in models.asked if n == name][which]
    return [base64.b64decode(i.data)[8:].decode() for m in request.messages for i in m.images()]


async def test_a_plain_answer_sees_it_and_the_page_gets_its_name(lab, models):  # noqa: F811
    await lab.bot("Eyes")
    chat = await chat_of(lab, "Eyes")
    task = await lab.call(
        "POST", f"{chat}/tasks", 201, prompt="Why is it blue?", attachments=[picture()]
    )
    (info,) = task["payload"]["attachments"]
    assert (info["name"], info["media_type"], info["size"]) == ("screen.png", "image/png", 11)
    assert picture()["data"] not in json.dumps(task) and "blind" not in task["result"]
    assert pictures_of(models, "Eyes") == ["one"]
    assert "(Picture 1 of this message: screen.png)" in models.seen("Eyes")
    assert info["id"] not in models.seen("Eyes")  # Lycosa's own number means nothing to it
    kept = await lab.call("GET", f"{CLI}/attachments/{info['id']}")
    assert kept["data"] == picture()["data"]
    # the next question is about the same picture
    await lab.call("POST", f"{chat}/tasks", 201, prompt="And the next one?")
    assert pictures_of(models, "Eyes") == ["one"]


async def test_the_newest_eight_go_along_and_the_others_are_named(lab, models):  # noqa: F811
    await lab.bot("Eyes")
    chat = await chat_of(lab, "Eyes")
    first = [picture(f"a{i}", f"a{i}.png") for i in range(5)]
    await lab.call("POST", f"{chat}/tasks", 201, prompt="First", attachments=first)
    second = [picture(f"b{i}", f"b{i}.png") for i in range(5)]
    await lab.call("POST", f"{chat}/tasks", 201, prompt="Second", attachments=second)
    assert pictures_of(models, "Eyes") == ["a2", "a3", "a4", "b0", "b1", "b2", "b3", "b4"]
    seen = models.seen("Eyes")
    assert "a0.png (Lycosa: it isn't sent again" in seen and "a1.png (Lycosa:" in seen


async def test_an_agent_with_tools_sees_it_in_every_step(lab, models, db_session):  # noqa: F811
    await lab.bot("Tools", mode="agent")
    chat = await chat_of(lab, "Tools")
    for prompt in ("Look", "Again"):
        given = [picture()] if prompt == "Look" else []
        session = await lab.call(
            "POST", f"{chat}/agent/messages", 202, prompt=prompt, attachments=given
        )
        agent = uuid.UUID(session["agent"]["session_id"])
        await runtime.wait(agent)
        assert pictures_of(models, "Tools") == ["one"]
    events = await lab.call("GET", f"/api/v1/agent/sessions/{agent}/events")
    assert events[0]["payload"]["attachments"][0]["name"] == "screen.png"
    # neither the timeline nor the conversation in the database holds it
    from app.models import AgentSession

    state = (await db_session.get(AgentSession, agent)).state
    assert picture()["data"] not in json.dumps([events, state])


async def test_a_model_known_to_be_blind_gets_no_message_with_a_picture(
    lab,  # noqa: F811
    models,  # noqa: F811
    monkeypatch,
    db_session,
):
    await lab.bot("Plain")
    await lab.bot("Tools", mode="agent")
    sees = [None]
    monkeypatch.setattr(gateway, "sees", lambda target: sees[0])
    for bot, path in (("Plain", "tasks"), ("Tools", "agent/messages")):
        chat = await chat_of(lab, bot)
        sees[0] = False
        refused = await lab.call(
            "POST", f"{chat}/{path}", 409, prompt="What is this?", attachments=[picture()]
        )
        assert "can't see pictures" in refused["error"]["message"] and not models.asked
        (reader,) = await lab.call("GET", f"{CLI}/picture-readers/{chat.split('/')[-1]}")
        assert reader == {"name": bot, "sees": False, "goes_to": None}
        # a new chat isn't there before its first message: then the bot itself is asked
        assert await lab.call("GET", f"{CLI}/picture-readers/{lab.bots[bot]}") == [reader]
    assert await db_session.scalar(select(func.count()).select_from(Attachment)) == 0


async def test_a_provider_that_refuses_one_is_asked_without_it_and_it_is_said(
    lab,  # noqa: F811
    models,  # noqa: F811
):
    def answer(request):
        if request.uses_vision():
            raise InvalidRequestError(provider="ollama", status=400)
        return reply("I see no picture.")

    models.replies |= {"Plain": answer, "Tools": answer}
    await lab.bot("Plain")
    await lab.bot("Tools", mode="agent")
    asked = {"prompt": "What is this?", "attachments": [picture()]}
    task = await lab.call("POST", f"{await chat_of(lab, 'Plain')}/tasks", 201, **asked)
    assert task["result"]["blind"] is True and task["result"]["output"] == "I see no picture."
    assert "this model can't see pictures. Say so" in models.seen("Plain")
    chat = await chat_of(lab, "Tools")
    session = await lab.call("POST", f"{chat}/agent/messages", 202, **asked)
    agent = session["agent"]["session_id"]
    await runtime.wait(uuid.UUID(agent))
    events = await lab.call("GET", f"/api/v1/agent/sessions/{agent}/events")
    assert "blind" in [e["kind"] for e in events]
    assert "Say so" in models.seen("Tools")
    # from then on it is known
    await lab.call("POST", f"{chat}/agent/messages", 409, **asked)


async def test_what_is_no_picture_or_too_much_is_refused_in_words(lab, db_session):  # noqa: F811
    await lab.bot("Eyes")
    chat = await chat_of(lab, "Eyes")
    big = PNG + b"x" * MAX_PICTURE_BYTES
    for wrong, why in (
        ([{"name": "a.png", "data": b64(b"<svg/>")}], "isn't a PNG, JPEG, GIF or WebP"),
        ([{"name": "a.png", "data": "not base64!"}], "isn't a PNG"),
        ([{"name": "a.png", "data": b64(big)}], "can have 4 MB"),
        ([picture(name=f"{i}.png") for i in range(9)], "can have 8 pictures"),
        ([{"name": f"{i}", "data": b64(big[:-9])} for i in range(6)], "20 MB together"),
        ([picture(), picture("two")], "the same name"),
    ):
        refused = await lab.call("POST", f"{chat}/tasks", 422, prompt="Hi", attachments=wrong)
        assert why in json.dumps(refused), refused
    assert await db_session.scalar(select(func.count()).select_from(Attachment)) == 0


async def test_every_bot_of_a_group_sees_it_and_the_later_ones_too(lab, models):  # noqa: F811
    await lab.bot("One")
    await lab.bot("Two", cloud=True)
    group = await lab.group("One", "Two")
    readers = await lab.call("GET", f"{CLI}/picture-readers/{group}")
    assert [(r["name"], r["goes_to"]) for r in readers] == [("One", None), ("Two", "OpenAI")]
    asked = {"text": "@One @Two what is this?", "attachments": [picture()]}
    page = await lab.call("POST", f"{GROUPS}/{group}/messages", 202, **asked)
    await lab.over(page["group"]["run"]["id"])
    assert pictures_of(models, "One") == pictures_of(models, "Two") == ["one"]
    await lab.send(group, "@Two and the color?")
    assert pictures_of(models, "Two") == ["one"]
    first = lines_of(models.seen("Two"))[0]
    assert first["from"] == "user" and first["pictures"] == ["screen.png"]


async def test_nobody_else_gets_it_and_it_goes_with_its_chat(
    lab,  # noqa: F811
    client,
    users,
    db_session,
):
    await lab.bot("Eyes")
    chat = await chat_of(lab, "Eyes")
    task = await lab.call("POST", f"{chat}/tasks", 201, prompt="Look", attachments=[picture()])
    number = task["payload"]["attachments"][0]["id"]
    other = bearer(await login(client, ADMIN_EMAIL))
    assert (await client.get(f"{CLI}/attachments/{number}", headers=other)).status_code == 404
    readers = await client.get(f"{CLI}/picture-readers/{chat.split('/')[-1]}", headers=other)
    assert readers.json() == []
    bots = await client.get(f"{CLI}/picture-readers/{lab.bots['Eyes']}", headers=other)
    assert bots.json() == []
    # a mark that somebody wrote himself brings nobody else's picture to a model
    said = [Message(role="user", content=message_pictures.mark(number, "screen.png"))]
    (got,) = await message_pictures.shown(db_session, said, users["admin"].id, blind=False)
    assert not got.images() and "isn't kept any more" in got.text()
    folder = message_pictures.root() / chat.split("/")[-1]
    assert [f.name for f in folder.iterdir()] == [number]
    await client.delete(chat, headers=lab.headers)
    assert not folder.exists()


async def test_a_waiting_message_keeps_it_and_gives_it_back(lab, models):  # noqa: F811
    await lab.bot("Eyes")
    chat = await chat_of(lab, "Eyes")
    place = chat.split("/")[-1]
    row = await lab.call(
        "POST",
        "/api/v1/waiting",
        202,
        session_id=place,
        text="Look",
        attachments=[picture()],
    )
    assert row["attachments"][0]["media_type"] == "image/png"
    folder = message_pictures.root() / place
    assert len(list(folder.iterdir())) == 1
    taken = await lab.call("DELETE", f"/api/v1/waiting/{row['id']}")
    assert taken["attachments"] == [picture()] and not list(folder.iterdir())


async def test_a_computers_own_model_sees_it_in_a_plain_chat(client, setup, db_session):  # noqa: F811
    node = await computer(db_session, ollama("completion", "vision"))
    made = await client.post(
        f"{CLI}/workspaces/{setup.workspace}/sessions",
        headers=setup.headers,
        json={
            "name": "Lab",
            "node_id": str(node.id),
            "settings": {"provider": "ollama", "model": MODEL, "model_runtime": "ollama"},
        },
    )
    session = made.json()["id"]
    readers = await client.get(f"{CLI}/picture-readers/{session}", headers=setup.headers)
    assert readers.json() == [{"name": "Lab", "sees": True, "goes_to": None}]
    with respx.mock(assert_all_called=False) as mock:
        chat = mock.post(f"{MODELS}/local/ollama/api/chat").mock(return_value=ollama_says("Blue."))
        answer = await client.post(
            f"{CLI}/sessions/{session}/tasks",
            headers=setup.headers,
            json={"prompt": "Which color?", "attachments": [picture()]},
        )
    task = answer.json()
    assert task["status"] == "succeeded" and task["result"]["output"] == "Blue."
    sent = json.loads(chat.calls.last.request.content)
    assert sent["messages"][-1]["images"] == [picture()["data"]]
    assert await db_session.scalar(select(func.count()).select_from(LLMUsage)) == 1
