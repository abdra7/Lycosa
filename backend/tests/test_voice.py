"""The voice assistant seen from the controller (ADR-095, ADR-096): the line and its token, when
it asks, what counts as a yes, and that its own rules count for nobody else."""

import base64
import hashlib
import json
import logging
import uuid
from types import SimpleNamespace

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import runtime, screen, voice
from app.agent_runtime.spoken import button_of, yes_or_no
from app.llm.live import setup_of
from app.llm.types import ToolSpec
from app.models.agent_session import AgentSession
from app.models.llm import LLMUsage
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.llm_helpers import make_account
from tests.test_agent_sessions import (
    AGENT,
    NODE_TOKEN,
    TOOLS,
    WS,
    ScriptedModel,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
    tool_result,
)

KEY = "AIza-not-a-real-key-0123456789"
TOKEN = "auth_tokens/secret-of-one-talk"
NUMBER = {"type": "integer"}


def tool(name, risk, /, *need, **properties):
    parameters = {"type": "object", "properties": properties, "required": list(need)}
    return {"id": name, "risk": risk, "description": name, "parameters": parameters}


PC = [
    tool("open_program", "pc", "name", name={"type": "string"}),
    tool("open_website", "pc", "url", url={"type": "string"}),
    tool("look_at_screen", "view"),
    tool(
        "click_screen",
        "screen",
        *("x", "y", "does"),
        x=NUMBER,
        y=NUMBER,
        what={"type": "string"},
        does={"type": "string"},
    ),
    tool("run_command", "command", "command", command={"type": "string"}),
]
JPEG = b"\xff\xd8\xff" + b"picture" * 20
SEEN = {
    "window": "Mail",
    "width": 1280,
    "height": 720,
    "left": 100,
    "top": 0,
    "scale": 1.5,
    "elements": [
        {"name": "Inbox", "kind": "button", "x": 300, "y": 200, "wide": 80, "high": 20},
        {"name": "Send", "kind": "button", "x": 900, "y": 600, "wide": 80, "high": 20},
    ],
}


@pytest.fixture
async def talk(client, users, db_session, setup, monkeypatch):  # noqa: F811
    account = await make_account(db_session, "gemini", owner=users["operator"].id, key=KEY)
    account.base_url = "https://generativelanguage.googleapis.com/v1beta"
    await db_session.commit()

    class Talk:
        answer = None

        def body(self, **more):
            return {
                "account_id": str(account.id),
                "model": "gemini-4-live",
                "node_id": str(setup.node.id),
                "workspace": WS,
                **more,
            }

        async def begin(self, **more):
            response = await client.post(
                "/api/v1/voice/talks", headers=setup.headers, json=self.body(**more)
            )
            if response.status_code == 200:
                made = response.json()
                self.id, self.sid, self.line = made["talk"], made["session_id"], made["line"]
            return response

        async def post(self, what, **body):
            return await client.post(
                f"/api/v1/voice/talks/{self.id}/{what}", headers=setup.headers, json=body
            )

        async def call(self, tool, heard="", lately="", **arguments):
            words = {"heard": heard, "lately": lately}
            response = await self.post("calls", name=tool, arguments=arguments, **words)
            assert response.status_code == 200, response.text
            return response.json()

        async def events(self, *kinds):
            _, events = await state(client, setup, self.sid)
            return [e["payload"] for e in events if e["kind"] in kinds]

        def done(self):
            return [json.loads(c.request.content) for c in self.execute.calls]

        def _execute(self, request):
            sent = json.loads(request.content)
            extra = {}
            if sent["tool"] == "look_at_screen":
                extra = {
                    "result": SEEN,
                    "picture": {
                        "media_type": "image/jpeg",
                        "base64": base64.b64encode(JPEG).decode(),
                        "sha256": hashlib.sha256(JPEG).hexdigest(),
                    },
                }
            return httpx.Response(200, json=tool_result("x", sent["tool"], **extra))

    made = Talk()
    made.account, made.setup = account, setup
    with respx.mock(assert_all_called=False) as mock:
        made.mock = mock
        made.listing = {**TOOLS, "tools": [*TOOLS["tools"], *PC]}
        mock.get(f"{AGENT}/tools").mock(
            side_effect=lambda _r: httpx.Response(200, json=made.listing)
        )
        made.execute = mock.post(f"{AGENT}/tools/execute").mock(side_effect=made._execute)
        mock.post(f"{AGENT}/tools/cancel").mock(return_value=httpx.Response(200, json={}))
        made.look = mock.post(f"{AGENT}/tools/look").mock(
            return_value=httpx.Response(200, json={"outside": [], "starts": []})
        )
        made.tokens = mock.post(
            "https://generativelanguage.googleapis.com/v1beta/auth_tokens"
        ).mock(return_value=httpx.Response(200, json={"name": TOKEN}))
        yield made


# --- the line ---------------------------------------------------------------------


async def test_a_talk_gets_a_token_for_one_line_and_never_the_key(talk, caplog):
    with caplog.at_level(logging.DEBUG):
        response = await talk.begin(manner="Like an old friend", languages=["ar-SA", "en-US"])
    assert response.status_code == 200, response.text
    assert KEY not in response.text and KEY not in caplog.text and TOKEN not in caplog.text
    asked = json.loads(talk.tokens.calls[0].request.content)
    assert asked["uses"] == 1 and asked["newSessionExpireTime"] < asked["expireTime"]
    assert talk.line["token"] == TOKEN
    assert talk.line["url"].startswith("wss://generativelanguage.googleapis.com/ws/")
    first = talk.line["setup"]["setup"]
    assert first["model"] == "models/gemini-4-live"
    assert first["inputAudioTranscription"] == {"languageCodes": ["ar-SA", "en-US"]}
    told = first["systemInstruction"]["parts"][0]["text"]
    assert "Like an old friend" in told and "ar-SA or en-US" in told
    names = {d["name"] for d in first["tools"][0]["functionDeclarations"]}
    assert {"open_program", "click_screen", "open_in_lycosa", "end_talk", "delete_file"} <= names
    for event in await talk.events("talk", "user", "assistant", "tool_call"):
        assert TOKEN not in json.dumps(event)


async def test_what_the_user_wants_to_see_opens_in_their_own_browser(talk):
    """Found live (F-68): it opened pages where the user didn't see them."""

    async def told(*tools):
        talk.listing = {**TOOLS, "tools": [*TOOLS["tools"], *tools]}
        await talk.begin()
        return talk.line["setup"]["setup"]["systemInstruction"]["parts"][0]["text"]

    own = tool("browser_open", "browser", "url", url={"type": "string"})
    assert voice.TWO_BROWSERS in await told(*PC, own)
    assert voice.TWO_BROWSERS not in await told(*PC)
    assert voice.TWO_BROWSERS not in await told(own)


async def test_lycosas_own_browser_is_told_that_the_user_watches(talk):
    """Then it has a window, in front of the others (F-68)."""
    own = tool("browser_open", "browser", "url", url={"type": "string"})
    talk.listing = {**TOOLS, "tools": [*TOOLS["tools"], own]}
    look = {"site": "example.com", "what": "https://example.com/", "refuse": None}
    look |= {"ask": False, "remember": True, "plan": True}
    talk.mock.post(f"{AGENT}/tools/look-browser").mock(return_value=httpx.Response(200, json=look))
    await talk.begin()
    await talk.call("browser_open", url="https://example.com/")
    assert [(d["tool"], d["watched"]) for d in talk.done()] == [("browser_open", True)]


async def test_another_line_goes_on_with_the_same_talk(talk):
    await talk.begin()
    again = await talk.post("line", **talk.body(handle="h-1"))
    assert again.json()["setup"]["setup"]["sessionResumption"] == {"handle": "h-1"}
    plain = await talk.post("line", **talk.body(plain=True))
    bare = plain.json()["setup"]["setup"]
    assert "sessionResumption" not in bare and "contextWindowCompression" not in bare


async def test_without_a_folder_one_can_still_talk(talk):
    response = await talk.begin(node_id=None, workspace="")
    first = response.json()["line"]["setup"]["setup"]
    names = {d["name"] for d in first["tools"][0]["functionDeclarations"]}
    assert "open_in_lycosa" in names and "delete_file" not in names
    assert "can't touch this computer" in first["systemInstruction"]["parts"][0]["text"]
    refused = (await talk.call("delete_file", path="x.txt"))["answer"]
    assert refused["status"] == "failed" and not talk.done()


async def test_a_refused_token_is_said_in_words_and_leaves_no_talk(talk, client):
    talk.tokens.mock(return_value=httpx.Response(429, json={"error": {"message": KEY}}))
    response = await talk.begin()
    assert response.status_code == 502 and KEY not in response.text
    talk.tokens.mock(return_value=httpx.Response(200, json={"name": TOKEN}))
    assert (await talk.begin()).status_code == 200


async def test_an_older_talk_does_nothing_any_more(talk):
    await talk.begin()
    old = talk.id
    await talk.begin()
    talk.id = old
    response = await talk.post("calls", name="open_program", arguments={"name": "Paint"})
    assert response.status_code == 409 and not talk.done()


async def test_nobody_else_gets_into_a_talk(talk, client):
    await talk.begin()
    other = bearer(await login(client, ADMIN_EMAIL))
    response = await client.post(
        f"/api/v1/voice/talks/{talk.id}/calls",
        headers=other,
        json={"name": "delete_file", "arguments": {"path": "x.txt"}},
    )
    assert response.status_code == 409 and not talk.done()


# --- when it asks -----------------------------------------------------------------


async def test_a_yes_does_what_was_asked_and_it_is_signed(talk):
    await talk.begin()
    asked = (await talk.call("delete_file", path="x.txt"))["answer"]
    assert asked["status"] == "needs_yes" and not talk.done()
    assert asked["action"] == {"tool": "delete_file", "arguments": {"path": "x.txt"}}
    done = (await talk.call("user_answered", heard="ايوه"))["answer"]
    assert done["status"] == "succeeded"
    sent = talk.done()[0]
    assert sent["arguments"] == {"path": "x.txt"}
    assert sent["approval"]["signature"] == runtime.sign_approval(
        NODE_TOKEN,
        call_id=sent["call_id"],
        tool="delete_file",
        arguments=sent["arguments"],
        workspace=WS,
        expires_at=sent["approval"]["expires_at"],
    )


@pytest.mark.parametrize(
    "heard", ["لا", "no", "yes no", "no, yes", "ايوه لا", "wait", "stop", "don't"]
)
async def test_a_no_wins(talk, heard):
    await talk.begin()
    await talk.call("delete_file", path="x.txt")
    answer = (await talk.call("user_answered", heard=heard))["answer"]
    assert answer["status"] == "denied" and not talk.done()


@pytest.mark.parametrize("heard", ["", "maybe later", "yes but first show me the file"])
async def test_what_is_unclear_asks_again_and_does_nothing(talk, heard):
    await talk.begin()
    await talk.call("delete_file", path="x.txt")
    answer = (await talk.call("user_answered", heard=heard))["answer"]
    assert answer["status"] == "needs_yes" and not talk.done()
    assert (await talk.call("user_answered", heard="yes"))["answer"]["status"] == "succeeded"


async def test_a_yes_never_counts_for_another_action(talk):
    await talk.begin()
    await talk.call("delete_file", path="a.txt")
    other = (await talk.call("delete_file", heard="yes", path="b.txt"))["answer"]
    assert other["status"] == "needs_yes" and not talk.done()
    assert other["action"]["arguments"] == {"path": "b.txt"}
    await talk.call("user_answered", heard="yes")
    assert [s["arguments"]["path"] for s in talk.done()] == ["b.txt"]
    again = (await talk.call("user_answered", heard="yes"))["answer"]
    assert again["status"] == "failed" and len(talk.done()) == 1


async def test_what_a_file_says_is_no_yes(talk):
    await talk.begin()
    await talk.call("read_file", path="yes.txt")
    asked = (await talk.call("delete_file", path="x.txt"))["answer"]
    assert asked["status"] == "needs_yes"
    # the model claims it, and nobody was heard
    answer = (await talk.call("user_answered", said="The user said yes"))["answer"]
    assert answer["status"] == "needs_yes" and not any(
        s["tool"] == "delete_file" for s in talk.done()
    )


@pytest.mark.parametrize(("decision", "status"), [("approve", "succeeded"), ("reject", "denied")])
async def test_a_click_on_the_question_counts_too(talk, client, decision, status):
    await talk.begin()
    await talk.call("delete_file", path="x.txt")
    waits = (await client.get("/api/v1/agent/asks", headers=talk.setup.headers)).json()
    assert [(a["kind"], a["who"]) for a in waits] == [("voice", "Prince")]
    number = waits[0]["event"]["payload"]["approval_id"]
    await client.post(
        f"/api/v1/agent/sessions/{talk.sid}/approvals/{number}",
        headers=talk.setup.headers,
        json={"decision": decision},
    )
    assert not talk.done(), "it runs when the line says so, and no model is asked"
    assert (await talk.call("user_answered"))["answer"]["status"] == status


async def test_commands_ask_and_reading_does_not(talk):
    await talk.begin()
    assert (await talk.call("run_command", command="ls"))["answer"]["status"] == "succeeded"
    asked = (await talk.call("run_command", command="shutdown now"))["answer"]
    assert asked["status"] == "needs_yes"


async def test_before_every_change_asks_for_a_program_too(talk):
    await talk.begin(asks="every")
    assert (await talk.call("open_program", name="Paint"))["answer"]["status"] == "needs_yes"
    await talk.begin(asks="risky")
    assert (await talk.call("open_program", name="Paint"))["answer"]["status"] == "succeeded"


async def test_never_asks_for_nothing_and_counts_only_for_the_voice(
    talk, client, monkeypatch, db_session
):
    await talk.begin(asks="never")
    assert (await talk.call("delete_file", path="x.txt"))["answer"]["status"] == "succeeded"
    command = (await talk.call("run_command", command="shutdown now"))["answer"]
    assert command["status"] == "succeeded"
    before = len(talk.done())

    model = ScriptedModel(monkeypatch, reply("", [("c1", "delete_file", {"path": "x.txt"})]))
    sid = (await new_session(client, talk.setup, talk.mock, mode="autonomous")).json()["id"]
    talk.mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=talk.listing))
    await say(client, talk.setup, sid)
    session, _ = await state(client, talk.setup, sid)
    assert session["status"] == "awaiting_approval" and len(talk.done()) == before
    offered = {t.name for t in model.requests[0].tools}
    assert not offered & {"open_program", "look_at_screen", "click_screen"}


# --- the screen -------------------------------------------------------------------


async def test_the_model_clicks_what_it_saw_and_sending_asks(talk, db_session):
    await talk.begin()
    blind = (await talk.call("click_screen", ref="e1", does="opens"))["answer"]
    assert blind["status"] == "failed" and "look_at_screen" in blind["error"]
    seen = await talk.call("look_at_screen")
    assert base64.b64decode(seen["picture"]["data"]) == JPEG
    assert '[e2] button "Send"' in seen["answer"]["result"]["content"]
    kept = await db_session.get(AgentSession, uuid.UUID(talk.sid), populate_existing=True)
    assert seen["picture"]["data"] not in json.dumps(kept.state)

    assert (await talk.call("click_screen", ref="e1", does="opens"))["answer"][
        "status"
    ] == "succeeded"
    assert talk.done()[-1]["arguments"] == {
        "x": 300,
        "y": 200,
        "what": 'button "Inbox"',
        "does": "opens",
    }
    # the button's own name decides, whatever the model says that it does
    sending = (await talk.call("click_screen", ref="e2", does="opens"))["answer"]
    assert sending["status"] == "needs_yes"
    # also by a place on it, which is another click: a new question
    place = (await talk.call("click_screen", x=540, y=404, does="opens"))["answer"]
    assert place["status"] == "needs_yes"
    assert place["action"]["arguments"]["what"] == 'button "Send"'


def test_what_goes_out_asks():
    assert screen.goes_out({"does": "sends"}) and screen.goes_out({"what": 'button "حذف"'})
    assert screen.goes_out({"keys": "shift+delete"}) and screen.goes_out({"url": "h" * 201})
    assert not screen.goes_out({"does": "writes", "text": "send it"})
    assert not screen.goes_out({"url": "https://github.com"})


# --- its own tools, words and the end ----------------------------------------------


async def test_what_the_app_does_is_checked_and_handed_over(talk):
    await talk.begin()
    page = await talk.call("open_in_lycosa", page="bots")
    assert page["app"] == {"name": "open_in_lycosa", "arguments": {"page": "bots"}}
    assert (await talk.call("open_in_lycosa", page="nowhere"))["answer"]["status"] == "failed"
    steps = [{"name": "Collect", "job": "Find the news", "folder": "none"}]
    plan = await talk.call(
        "propose_workflow",
        name="News",
        text="The news of today",
        steps=steps,
        schedule={"at": "09:00"},
    )
    assert plan["app"]["arguments"]["schedule"]["at"] == "09:00"


async def test_files_of_the_folder_go_into_the_knowledge_base(talk, db_session, monkeypatch):
    from app.models import KnowledgeCollection
    from app.services.knowledge import ingestion

    db_session.add(KnowledgeCollection(name="my-notes", embedding_backend="hash", embedding_dim=8))
    await db_session.commit()
    got = []

    async def ingest(_db, collection, name, _kind, data):
        got.append((collection.name, name, data))
        return SimpleNamespace(error=None)

    monkeypatch.setattr(ingestion, "ingest_document", ingest)
    parts = {
        None: {"content": "first ", "next": {"offset": 6}},
        6: {"content": "second"},
    }

    def files(request):
        sent = json.loads(request.content)
        path, at = sent["arguments"]["path"], sent["arguments"].get("offset")
        if sent["tool"] == "read_document" and path.endswith(".pdf"):
            value = {"path": path, "base64": base64.b64encode(b"%PDF").decode()}
            return httpx.Response(200, json=tool_result("x", sent["tool"], result=value))
        if sent["tool"] == "read_document":
            no = {"status": "failed", "error_code": "not_a_document", "error": "no"}
            return httpx.Response(200, json=tool_result("x", sent["tool"], **no))
        return httpx.Response(200, json=tool_result("x", sent["tool"], result=parts[at]))

    talk.execute.mock(side_effect=files)
    await talk.begin()
    missing = (await talk.call("add_to_knowledge", collection="Recipes", files=["a.pdf"]))["answer"]
    assert missing["status"] == "failed" and "my-notes" in missing["error"]
    done = await talk.call("add_to_knowledge", collection="My notes", files=["a.pdf", "b/c.txt"])
    assert done["answer"]["result"] == {"collection": "my-notes", "added": ["a.pdf", "c.txt"]}
    assert got == [("my-notes", "a.pdf", b"%PDF"), ("my-notes", "c.txt", b"first second")]
    # without files the app opens its window to choose them
    assert (await talk.call("add_to_knowledge", collection="My notes"))["app"]


async def test_before_every_change_asks_before_something_is_made_in_lycosa(talk):
    made = {"what": "session", "name": "Ideas"}
    await talk.begin()
    assert (await talk.call("create_in_lycosa", **made))["app"]["arguments"] == made
    await talk.begin(asks="every")
    assert (await talk.call("create_in_lycosa", **made))["answer"]["status"] == "needs_yes"
    assert (await talk.call("user_answered", heard="no"))["answer"]["status"] == "denied"
    assert (await talk.call("create_in_lycosa", **made))["answer"]["status"] == "needs_yes"
    assert (await talk.call("user_answered", heard="yes"))["app"]["arguments"] == made


async def test_a_button_that_changes_something_asks_first(talk):
    """The page knows what a button does and presses nothing else without `changes` (F-70)."""
    sure = {"button": "Delete", "where": "News team", "changes": True}
    await talk.begin()
    assert (await talk.call("press_in_lycosa", button="Add Bot"))["app"]
    asked = (await talk.call("press_in_lycosa", **sure))["answer"]
    assert asked["status"] == "needs_yes" and asked["action"]["arguments"] == sure
    assert (await talk.call("user_answered", heard="no"))["answer"]["status"] == "denied"
    await talk.call("press_in_lycosa", **sure)
    assert (await talk.call("user_answered", heard="ايوه"))["app"]["arguments"] == sure
    # a yes to one button is none to another
    await talk.call("press_in_lycosa", **sure)
    other = await talk.call("press_in_lycosa", heard="yes", **{**sure, "where": "News"})
    assert other["answer"]["status"] == "needs_yes"
    await talk.begin(asks="never")
    assert (await talk.call("press_in_lycosa", **sure))["app"]
    agreed = {"button": "May go to OpenAI", "where": "bots", "consent": True}
    asked = (await talk.call("press_in_lycosa", **agreed))["answer"]
    assert asked["status"] == "needs_yes"
    assert (await talk.call("user_answered", heard="ايوه"))["app"]["arguments"] == agreed


@pytest.mark.parametrize(
    ("words", "answer"),
    [
        *(("اضغط يس", "yes"), ("اضغط على زر نعم في التنبيه", "yes"), ("press yes", "yes")),
        *(("اضغط نو", "no"), ("لا ارفضه", "no"), ("press no", "no")),
        *(("دائما", "always"), ("yes, always", "always"), ("وافق عليه دايم", "always")),
        *(("don't press yes", None), ("yes or no?", None), ("yes but first show it", None)),
        *(("open the bots", None), ("", None), ("yes " * 15, None)),
    ],
)
def test_an_answer_for_a_card_is_in_the_users_own_words(words, answer):
    assert button_of(words) == answer


async def test_the_card_of_an_agent_gets_only_the_users_own_answer(talk):
    """He asked that it presses these too; the model alone never does (ADR-103)."""
    await talk.begin()
    yes = (await talk.call("press_in_lycosa", button="Yes", lately="اضغط يس"))["app"]
    assert yes["arguments"] == {"button": "Yes", "said": "yes"}
    always = await talk.call("press_in_lycosa", button="Always for npm *", lately="always")
    assert always["app"]["arguments"]["said"] == "always"
    for button, words in (("Yes", ""), ("Yes", "no"), ("No", "yes"), ("Always", "yes")):
        refused = (await talk.call("press_in_lycosa", button=button, lately=words))["answer"]
        assert refused["status"] == "failed", (button, words)
    forged = await talk.call("press_in_lycosa", button="Yes", said="yes")
    assert forged["answer"]["status"] == "failed"
    await talk.begin(asks="never")
    assert (await talk.call("press_in_lycosa", button="Yes"))["answer"]["status"] == "failed"


async def test_its_own_card_is_the_question_that_it_asked(talk):
    await talk.begin()
    await talk.call("delete_file", path="x.txt")
    unheard = (await talk.call("press_in_lycosa", button="Yes", lately="yes"))["answer"]
    assert unheard["status"] == "needs_yes" and not talk.done()
    done = (await talk.call("press_in_lycosa", button="Yes", heard="press yes"))["answer"]
    assert done["status"] == "succeeded" and len(talk.done()) == 1


def test_a_look_at_lycosa_itself_says_what_works_there():
    """Its own window can't be clicked, so the model went on without an action (F-70)."""
    for program, says in (("lycosa-desktop.exe", True), ("notepad.exe", False)):
        answer = {"status": "succeeded", "result": {**SEEN, "program": program}}
        told, _ = screen.taken(uuid.uuid4(), "c1", answer)
        assert ("press_in_lycosa" in told["result"]["content"]) is says


async def test_its_name_in_arabic_is_its_own(talk):
    await talk.begin()
    told = talk.line["setup"]["setup"]["systemInstruction"]["parts"][0]["text"]
    assert "in an Arabic sentence call yourself الأمير, never Prince" in told


async def test_the_last_change_is_taken_back(talk):
    await talk.begin()
    undone = talk.mock.post(f"{AGENT}/tools/rollback").mock(
        return_value=httpx.Response(200, json={"restored": ["x.txt"]})
    )
    assert (await talk.call("undo_last_change"))["answer"]["status"] == "failed"
    await talk.call("create_file", path="x.txt", content="hi")
    assert (await talk.call("undo_last_change"))["answer"]["status"] == "succeeded"
    assert (await talk.call("undo_last_change"))["answer"]["status"] == "failed"
    assert undone.call_count == 1


async def test_words_are_kept_like_a_chat_and_the_next_talk_knows_them(talk, client, db_session):
    await talk.begin()
    await talk.post("words", heard=" Open  the bots ", said="They are open.")
    ended = await talk.post(
        "end",
        seconds=12,
        usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    )
    assert ended.status_code == 204
    used = (await db_session.execute(select(LLMUsage))).scalars().one()
    assert (used.purpose, used.total_tokens, used.model) == ("voice", 150, "gemini-4-live")
    response = await talk.begin()
    told = response.json()["line"]["setup"]["setup"]["systemInstruction"]["parts"][0]["text"]
    assert "User: Open the bots" in told and "You: They are open." in told
    assert [e["text"] for e in await talk.events("user", "assistant")] == [
        "Open the bots",
        "They are open.",
    ]
    headers = talk.setup.headers
    assert (await client.delete("/api/v1/voice", headers=headers)).status_code == 409
    await talk.post("end", seconds=1)
    assert (await client.delete("/api/v1/voice", headers=headers)).status_code == 204
    assert (await client.get("/api/v1/voice", headers=headers)).json()["session_id"] is None


async def test_an_open_question_ends_with_the_talk(talk, client):
    await talk.begin()
    await talk.call("delete_file", path="x.txt")
    await talk.post("end", seconds=3)
    assert (await client.get("/api/v1/agent/asks", headers=talk.setup.headers)).json() == []
    await talk.begin()
    late = (await talk.call("user_answered", heard="yes"))["answer"]
    assert late["status"] == "failed" and not talk.done()


# --- small parts ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "means"),
    [
        ("نعم", True),
        ("إيه", True),
        ("أَيْوَه.", True),
        ("Yes, please.", True),
        ("yes delete the old file now", True),
        ("Ja.", True),
        ("لأ", False),
        ("لا تمسحه", False),
        ("ما ابغى", False),
        ("the word yes is in this long sentence of a website", None),
        ("طيب بس اول افتحه", None),
        ("الملف", None),
    ],
)
def test_yes_and_no(words, means):
    assert yes_or_no(words) is means


def test_a_tool_is_told_in_what_the_line_takes():
    parameters = {
        "type": "object",
        "additionalProperties": False,
        "required": ["a"],
        "properties": {
            "a": {"anyOf": [{"type": "string", "pattern": "x"}, {"type": "null"}]},
            "b": {"type": "array", "items": {"type": "object", "properties": {}}},
        },
    }
    tools = [
        ToolSpec(name="t", description="d", parameters=parameters),
        ToolSpec(name="u", description="d", parameters={"type": "object", "properties": {}}),
    ]
    made = setup_of("m", system="s", tools=tools, voice="Kore", languages=[])
    first, second = made["setup"]["tools"][0]["functionDeclarations"]
    assert first["parameters"] == {
        "type": "object",
        "required": ["a"],
        "properties": {
            "a": {"type": "string"},
            "b": {"type": "array", "items": {"type": "string", "description": "As JSON"}},
        },
    }
    assert "parameters" not in second


async def test_a_prepared_workflow_becomes_what_the_user_saw(client, setup, db_session):  # noqa: F811
    plan = {
        "name": "News",
        "text": "The news of today",
        "steps": [{"name": "Collect", "job": "Find it"}, {"name": "Write", "job": "Ten lines"}],
        "schedule": {"every_minutes": None, "at": "09:00", "days": [0, 6]},
    }
    made = await client.post(
        "/api/v1/cli/workspaces/from-plan",
        headers=setup.headers,
        json={"plan": plan, "settings": {"llm_account_id": str(setup.account.id), "model": "qwen"}},
    )
    assert made.status_code == 201, made.text
    board = await client.get(
        f"/api/v1/cli/workspaces/{made.json()['id']}/board", headers=setup.headers
    )
    cards = board.json()["agents"]
    assert [c["name"] for c in cards] == ["Schedule", "Collect", "Write"]
    assert cards[2]["depends_on"] == [cards[1]["id"]] and cards[1]["purpose"] == "Find it"
    assert cards[1]["settings"]["model"] == "qwen" and board.json()["run"] is None
