"""The second way to talk (ADR-099): an ear, a model and a voice on their own."""

import base64
import json

import httpx
import pytest
import respx
from sqlalchemy import select

from app.agent_runtime import parts
from app.llm import speech
from app.llm.types import Message, Role, ToolCall
from app.models.llm import LLMUsage
from tests.conftest import ADMIN_EMAIL, login
from tests.llm_helpers import make_account, openai_completion
from tests.test_agent_sessions import setup  # noqa: F401 — pytest fixture
from tests.test_voice import JPEG, talk  # noqa: F401 — pytest fixture

GROQ = "https://api.groq.com/openai/v1"
GOOGLE = "https://generativelanguage.googleapis.com/v1beta"
SOUND = base64.b64encode(b"\x01\x00" * 16_000).decode()
ORPHEUS = "canopylabs/orpheus-arabic-saudi"


def whisper(text, language="Arabic", silent=0.01, sure=-0.2):
    part = {"text": text, "no_speech_prob": silent, "avg_logprob": sure}
    return httpx.Response(200, json={"text": text, "language": language, "segments": [part]})


def wants(name, call_id="call_0", **arguments):
    call = {"id": call_id, "function": {"name": name, "arguments": json.dumps(arguments)}}
    answer = openai_completion("", "tool_calls")
    answer["choices"][0]["message"]["tool_calls"] = [call]
    return httpx.Response(200, json=answer)


def says(text):
    return httpx.Response(200, json=openai_completion(text))


@pytest.fixture
async def three(talk, users, db_session):  # noqa: F811
    """A talk whose ear, model and voice are Groq's."""
    account = await make_account(db_session, "groq", owner=users["operator"].id)

    class Three:
        id = str(account.id)
        talk_ = talk

        async def begin(self, reads=True, languages=("ar-SA", "en-US"), **more):
            voice = {"account_id": self.id, "model": ORPHEUS, "voice": "fahad"}
            return await talk.begin(
                account_id=self.id,
                model="llama-free",
                languages=list(languages),
                parts={
                    "ear": {"account_id": self.id, "model": "whisper-large-v3-turbo"},
                    "reads": voice if reads else None,
                },
                **more,
            )

        async def ask(self, what, **body):
            response = await talk.post(what, **body)
            assert response.status_code == 200, response.text
            return response.json()

    with respx.mock(assert_all_called=False) as web:
        Three.web = web
        Three.ear = web.post(f"{GROQ}/audio/transcriptions")
        Three.model = web.post(f"{GROQ}/chat/completions")
        Three.voice = web.post(f"{GROQ}/audio/speech")
        yield Three()


def sent(route, n=-1):
    return json.loads(route.calls[n].request.content)


async def test_there_is_no_line_and_no_key_in_it(three):
    made = await three.begin()
    assert made.status_code == 200, made.text
    assert made.json()["line"] == {"parts": True, "here": False}
    assert (await three.begin(reads=False)).json()["line"]["here"] is True


async def test_the_words_are_written_down_in_a_language_of_the_user(three):
    await three.begin()
    # a short Arabic yes that Whisper took for German
    three.ear.side_effect = [whisper(" Ja.", "German"), whisper(" إيوه", "Arabic")]
    assert await three.ask("hear", sound=SOUND) == {"text": "إيوه"}
    first, second = (c.request.content for c in three.ear.calls)
    assert b'name="language"' not in first and b"RIFF" in first
    assert b'name="language"\r\n\r\nar' in second
    three.ear.side_effect = [whisper(" Open Bots", "English")]
    assert await three.ask("hear", sound=SOUND) == {"text": "Open Bots"}
    assert len(three.ear.calls) == 3


async def test_a_door_that_closes_is_no_word(three):
    await three.begin()
    three.ear.side_effect = [whisper(" Thank you.", "English", silent=0.9, sure=-1.2)]
    assert await three.ask("hear", sound=SOUND) == {"text": ""}


async def test_the_model_acts_and_says_what_came_of_it(three):
    await three.begin()
    three.model.side_effect = [wants("open_page", page="bots"), says("**Bots** is open. 😀 Next?")]
    thought = await three.ask("think", heard="افتح البوتات")
    [wish] = thought["calls"]
    assert (wish["name"], wish["args"]) == ("open_page", {"page": "bots"})
    first = sent(three.model)
    assert "read aloud by a voice" in first["messages"][0]["content"]
    assert first["messages"][-1] == {"role": "user", "content": "افتح البوتات"}
    assert "user_answered" in {t["function"]["name"] for t in first["tools"]}

    done = {"id": wish["id"], "name": "open_page", "answer": {"status": "succeeded"}}
    thought = await three.ask("think", results=[done])
    assert thought == {
        "said": "**Bots** is open. 😀 Next?",
        "aloud": ["Bots is open.", "Next?"],
        "calls": [],
    }
    told = sent(three.model)["messages"]
    assert told[-2]["tool_calls"][0]["id"] == told[-1]["tool_call_id"] == wish["id"]


async def test_the_way_of_a_yes_is_the_same(three, talk):  # noqa: F811
    """The model only says that the user answered; the words decide (ADR-096)."""
    await three.begin()
    three.model.side_effect = [wants("run_command", command="rm notes.txt")]
    [wish] = (await three.ask("think", heard="run rm"))["calls"]
    asked = (await talk.call(wish["name"], **wish["args"]))["answer"]
    assert asked["status"] == "needs_yes"
    assert (await talk.call("user_answered", "no, don't"))["answer"]["status"] == "denied"
    assert not talk.done()


async def test_a_picture_goes_to_the_model_once(three):
    await three.begin()
    three.model.side_effect = [wants("look_at_screen"), says("I see mail."), says("Yes.")]
    [wish] = (await three.ask("think", heard="what is on my screen"))["calls"]
    picture = {"media_type": "image/jpeg", "data": base64.b64encode(JPEG).decode()}
    seen = {"id": wish["id"], "name": "look_at_screen", "answer": {"status": "succeeded"}}
    await three.ask("think", results=[{**seen, "picture": picture}])
    assert "image_url" in three.model.calls[-1].request.content.decode()
    await three.ask("think", heard="is it open?")
    assert "image_url" not in three.model.calls[-1].request.content.decode()


async def test_a_model_that_refuses_pictures_goes_on_without(three):
    await three.begin()
    refused = httpx.Response(400, json={"error": {"message": "image input is not supported"}})
    three.model.side_effect = [wants("look_at_screen"), refused, says("I can't see it.")]
    [wish] = (await three.ask("think", heard="look"))["calls"]
    picture = {"media_type": "image/jpeg", "data": base64.b64encode(JPEG).decode()}
    seen = {"id": wish["id"], "name": "look_at_screen", "picture": picture}
    assert (await three.ask("think", results=[seen]))["said"] == "I can't see it."


async def test_a_call_without_an_answer_does_not_end_the_talk(three):
    """The user spoke into it, so its answer never came. No provider takes such a talk."""
    await three.begin()
    three.model.side_effect = [wants("open_page", page="bots"), says("Fine.")]
    await three.ask("think", heard="open bots")
    await three.ask("think", heard="no, leave it")
    told = sent(three.model)["messages"]
    assert [m["role"] for m in told] == ["system", "user", "assistant", "tool", "user"]
    assert "cancelled" in told[3]["content"]


async def test_what_was_done_is_known_also_after_a_fault(three, talk):  # noqa: F811
    """Or the model would do it a second time."""
    await three.begin()
    busy = httpx.Response(400, json={"error": {"message": "no"}})
    three.model.side_effect = [wants("open_page", page="bots"), busy, says("It is open.")]
    [wish] = (await three.ask("think", heard="open bots"))["calls"]
    done = {"id": wish["id"], "name": "open_page", "answer": {"status": "succeeded"}}
    assert (await talk.post("think", results=[done])).status_code == 502
    await three.ask("think", heard="well?")
    told = sent(three.model)["messages"]
    assert [m["role"] for m in told] == ["system", "user", "assistant", "tool", "user"]
    assert "succeeded" in told[3]["content"]


async def test_steps_without_an_end_are_stopped(three, monkeypatch):
    monkeypatch.setattr(parts, "MAX_STEPS", 2)
    await three.begin()
    three.model.side_effect = lambda _: wants("open_page", page="bots")
    thought = await three.ask("think", heard="go")
    for _ in range(2):
        done = {"id": thought["calls"][0]["id"], "name": "open_page"}
        thought = await three.ask("think", results=[done])
    done = {"id": thought["calls"][0]["id"], "name": "open_page"}
    thought = await three.ask("think", results=[done])
    assert thought["said"] == parts.TOO_MANY and not thought["calls"]


async def test_a_voice_of_a_provider_reads(three):
    await three.begin()
    wav = speech.as_wav(b"\x05\x00\x06\x00", 24_000)
    three.voice.return_value = httpx.Response(200, content=wav)
    got = await three.ask("aloud", text="أهلاً")
    assert got == {"sound": base64.b64encode(b"\x05\x00\x06\x00").decode(), "rate": 24_000}
    assert sent(three.voice) == {
        "model": ORPHEUS,
        "voice": "fahad",
        "input": "أهلاً",
        "response_format": "wav",
    }


async def test_what_goes_wrong_is_said_in_words(three, talk):  # noqa: F811
    await three.begin()
    three.voice.return_value = httpx.Response(
        402, json={"error": {"message": "You exceeded your current quota"}}
    )
    answer = await talk.post("aloud", text="hello")
    assert answer.status_code == 502 and "quota" in answer.text
    assert (await talk.post("hear", sound="????")).status_code == 422


async def test_what_it_used_is_counted(three, db_session):
    await three.begin()
    three.ear.side_effect = [whisper(" hi", "English")]
    three.model.side_effect = [says("Hello.")]
    await three.ask("hear", sound=SOUND)
    await three.ask("think", heard="hi")
    rows = (await db_session.scalars(select(LLMUsage).order_by(LLMUsage.created_at))).all()
    assert [(r.model, r.purpose, r.status) for r in rows] == [
        ("whisper-large-v3-turbo", "voice", "succeeded"),
        ("llama-free", "voice", "succeeded"),
    ]
    assert rows[1].prompt_tokens == 3


async def test_nobody_else_gets_into_it(three, talk, client, users):  # noqa: F811
    await three.begin()
    headers = {"Authorization": f"Bearer {await login(client, ADMIN_EMAIL)}"}
    for what, body in (
        ("hear", {"sound": SOUND}),
        ("think", {"heard": "x"}),
        ("aloud", {"text": "x"}),
    ):
        path = f"/api/v1/voice/talks/{talk.id}/{what}"
        assert (await client.post(path, headers=headers, json=body)).status_code == 409


async def test_a_talk_with_a_live_model_has_no_parts(talk):  # noqa: F811
    await talk.begin()
    assert (await talk.post("think", heard="hi")).status_code == 409


# --- Google -----------------------------------------------------------------------------


async def test_google_writes_down_and_reads(talk, three):  # noqa: F811
    google = talk.body()["account_id"]
    made = await talk.begin(
        account_id=three.id,
        model="llama-free",
        languages=["ar-SA"],
        manner="calm",
        parts={
            "ear": {"account_id": google, "model": "gemini-3.1-flash-lite"},
            "reads": {"account_id": google, "model": "gemini-3.1-flash-tts", "voice": "Kore"},
        },
    )
    assert made.status_code == 200, made.text
    ear = three.web.post(f"{GOOGLE}/models/gemini-3.1-flash-lite:generateContent")
    for text, heard in (("افتح البوتات\n", "افتح البوتات"), ("-", "")):
        part = {"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}
        ear.return_value = httpx.Response(200, json={"candidates": [part]})
        assert await three.ask("hear", sound=SOUND) == {"text": heard}
    asked = sent(ear)["contents"][0]["parts"]
    assert "ar-SA" in asked[0]["text"] and asked[1]["inlineData"]["mimeType"] == "audio/wav"

    voice = three.web.post(f"{GOOGLE}/models/gemini-3.1-flash-tts:generateContent")
    data = {"mimeType": "audio/L16;codec=pcm;rate=24000", "data": "BQAGAA=="}
    part = {"content": {"parts": [{"inlineData": data}]}}
    voice.return_value = httpx.Response(200, json={"candidates": [part]})
    assert await three.ask("aloud", text="hi") == {"sound": "BQAGAA==", "rate": 24_000}
    body = sent(voice)
    assert body["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert "calm" in body["contents"][0]["parts"][0]["text"]


# --- without a provider -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "model", "does"),
    [
        ("groq", "whisper-large-v3-turbo", {"hears": True, "chat": False}),
        ("openai", "gpt-4o-mini-transcribe", {"hears": True, "chat": False}),
        ("openai", "gpt-realtime-whisper", {}),
        ("openai", "gpt-5.2", {}),
        ("groq", ORPHEUS, {"reads_aloud": True, "chat": False}),
        ("gemini", "gemini-3.1-flash-tts-preview", {"reads_aloud": True, "chat": False}),
        ("gemini", "gemini-3.1-flash-lite", {"hears": True}),
        ("gemini", "gemini-3.1-flash-image", {}),
        ("gemini", "gemini-4-live", {}),
    ],
)
def test_a_model_is_known_by_its_name(provider, model, does):
    assert speech.known(provider, model) == does


def test_sentences_fit_every_voice():
    long = "word " * 90
    pieces = parts.sentences(f"# Title\n{long}\nSee [the page](https://x.y/z). `code`")
    assert pieces[0] == "Title" and pieces[-2:] == ["See the page.", "code"]
    assert all(len(p) <= speech.SENTENCE for p in pieces)
    assert " ".join(pieces[1:-2]) == long.strip()
    assert parts.sentences("x" * 500)[0] == "x" * speech.SENTENCE
    assert parts.sentences("… 👍") == []


def test_what_the_model_gets_again_begins_with_the_user():
    many = [
        Message(role=Role.USER, content="a"),
        *(
            m
            for n in range(40)
            for m in (
                Message(role=Role.USER, content=f"u{n}"),
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[ToolCall(id=f"c{n}", name="x", arguments={})],
                ),
                Message(role=Role.TOOL, tool_call_id=f"c{n}", name="x", content="{}"),
            )
        ),
    ]
    late = parts._newest(many)
    assert len(late) <= parts.KEPT and late[0].role == Role.USER
    assert not parts._unanswered(late)
