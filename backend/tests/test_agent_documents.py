"""Word, Excel and PDF files for an agent (Sprint 22, part C, ADR-077): the agent sends the
file, its text is made here with the knowledge base's reader, in a process of its own."""

import base64
import json
import sys
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
import respx

from app.agent_runtime import documents, runtime
from app.services.knowledge import loader, reader, scanned
from tests.pdf_helpers import BLANK, PICTURE, pdf
from tests.test_agent_sessions import (
    AGENT,
    TOOLS,
    ScriptedModel,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
    state,
)
from tests.test_loader_docx import _build_docx

READ_DOCUMENT = {
    "id": "read_document",
    "risk": "document",
    "description": "a document's text",
    "parameters": {
        "type": "object",
        "additionalProperties": False,
        "required": ["path"],
        "properties": {
            "path": {"type": "string"},
            "part": {"type": "integer", "minimum": 1},
        },
    },
}
WITH_IT = {**TOOLS, "tools": [*TOOLS["tools"], READ_DOCUMENT]}


@pytest.fixture(autouse=True)
def nothing_kept():
    documents._kept.clear()


def sent_by_agent(path, data):
    return {
        "call_id": "c1",
        "tool": "read_document",
        "status": "succeeded",
        "result": {"path": path, "base64": base64.b64encode(data).decode()},
        "affected_paths": [],
    }


async def answer_of(data, name="handbook.docx", part=1, key=None):
    return await documents.answer(key or uuid.uuid4(), sent_by_agent(name, data), part)


async def turn(client, setup, monkeypatch, *calls, data, name="handbook.docx", mode="agent"):  # noqa: F811
    """What the model gets for each call."""
    model = ScriptedModel(
        monkeypatch,
        *(reply("", [(f"c{i}", "read_document", args)]) for i, args in enumerate(calls)),
        reply("done"),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock, mode=mode)).json()["id"]
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=WITH_IT))
        mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(200, json=sent_by_agent(name, data))
        )
        await say(client, setup, sid)
    _, events = await state(client, setup, sid)
    answers = [json.loads(m.text()) for m in model.requests[-1].messages if m.role == "tool"]
    return answers, events, model


# --- what the model gets ------------------------------------------------------------


@pytest.mark.parametrize("mode", ["plan", "agent", "autonomous"])
async def test_a_model_gets_the_text_and_not_the_file(
    client,
    setup,  # noqa: F811
    monkeypatch,
    mode,
):
    data = _build_docx(["Full time: 24 days of holiday."])
    [answer], events, _ = await turn(
        client, setup, monkeypatch, {"path": "handbook.docx"}, data=data, mode=mode
    )
    assert answer["status"] == "succeeded", answer
    assert answer["result"] == {
        "path": "handbook.docx",
        "text": "Full time: 24 days of holiday.",
        "part": 1,
        "parts": 1,
    }
    kinds = [e["kind"] for e in events]
    assert "approval_requested" not in kinds and "tool_denied" not in kinds
    # neither the text nor the file stands in the timeline
    assert "24 days" not in json.dumps(events) and "base64" not in json.dumps(events)


async def test_several_documents_are_read_side_by_side(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(
        monkeypatch,
        reply("", [(f"c{i}", "read_document", {"path": f"{i}.docx"}) for i in range(3)]),
        reply("done"),
    )
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=WITH_IT))

        def file(request):
            path = json.loads(request.content)["arguments"]["path"]
            return httpx.Response(200, json=sent_by_agent(path, _build_docx([f"This is {path}"])))

        mock.post(f"{AGENT}/tools/execute").mock(side_effect=file)
        await say(client, setup, sid)
    got = [json.loads(m.text()) for m in model.requests[-1].messages if m.role == "tool"]
    assert [g["result"]["text"] for g in got] == [f"This is {i}.docx" for i in range(3)]


async def test_a_long_document_comes_in_parts_that_the_model_gets_whole(
    client,
    setup,  # noqa: F811
    monkeypatch,
):
    lines = [f'Rule {n}: "say it" — القاعدة رقم {n} \\ and so on' for n in range(1200)]
    data = _build_docx(lines)
    asked = [{"path": "handbook.docx"}, *({"path": "handbook.docx", "part": n} for n in (2, 3))]
    answers, _, model = await turn(client, setup, monkeypatch, *asked, data=data)
    first = answers[0]["result"]
    assert first["parts"] > 3 and first["next"] == 2 and answers[1]["result"]["part"] == 2
    assert all(
        len(m.text()) <= runtime.MAX_TOOL_RESULT_CHARS
        for m in model.requests[-1].messages
        if m.role == "tool"
    )
    whole = [
        (await answer_of(data, part=n))["result"]["text"] for n in range(1, first["parts"] + 1)
    ]
    assert "\n\n".join(whole) == "\n\n".join(lines)
    last = await answer_of(data, part=first["parts"])
    assert "next" not in last["result"]


@pytest.mark.parametrize(
    "text",
    [
        '"' * 15_000 + "x" * 20_000,  # what JSON writes as two characters, all at the beginning
        "x" * 3_000_000,  # one word, as in a file that isn't really text
        "\n\n\n\n" + "a line\n" * 9_000,
        "",
    ],
)
def test_no_part_is_longer_than_a_model_gets(text):
    began = time.monotonic()
    parts = documents._parts(text)
    assert all(documents._size(p) <= documents.PART_CHARS + 2 for p in parts)
    assert "".join(parts).replace("\n", "") == text.replace("\n", "")
    assert time.monotonic() - began < 2


async def test_a_part_that_is_not_there_says_how_many_there_are():
    answer = await answer_of(_build_docx(["short"]), part=4)
    assert answer["status"] == "failed" and "1 part" in answer["error"]
    assert "base64" not in json.dumps(answer)


async def test_an_agent_from_before_it_is_not_asked(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(monkeypatch, reply("hello"))
    with respx.mock(assert_all_called=False) as mock:
        sid = (await new_session(client, setup, mock)).json()["id"]
        await say(client, setup, sid)
    assert "read_document" not in {t.name for t in model.requests[0].tools}


# --- the process of its own ---------------------------------------------------------


async def test_the_next_part_does_not_read_the_file_again(monkeypatch):
    data = _build_docx([f"Rule {n}: " + "x" * 100 for n in range(600)])
    started = []
    real = documents.subprocess.Popen
    monkeypatch.setattr(
        documents.subprocess, "Popen", lambda *a, **k: started.append(1) or real(*a, **k)
    )
    for part in (1, 2, 3):
        assert (await answer_of(data, part=part))["status"] == "succeeded"
    assert len(started) == 1


async def test_a_file_that_never_ends_is_given_up(monkeypatch):
    monkeypatch.setattr(documents, "SECONDS", 1.0)
    monkeypatch.setattr(
        documents, "_command", lambda name: [documents.sys.executable, "-c", "while True: pass"]
    )
    began = time.monotonic()
    answer = await answer_of(b"%PDF")
    assert answer["status"] == "failed" and "took too long" in answer["error"]
    assert time.monotonic() - began < 8


async def test_stop_ends_the_reading(monkeypatch):
    monkeypatch.setattr(
        documents, "_command", lambda name: [documents.sys.executable, "-c", "while True: pass"]
    )
    key = uuid.uuid4()
    task = documents.asyncio.create_task(answer_of(b"%PDF", key=key))
    while not documents._running.get(key):
        await documents.asyncio.sleep(0.02)
    began = time.monotonic()
    documents.stop(key)
    answer = await task
    assert answer["status"] == "failed" and time.monotonic() - began < 5
    assert not documents._running


async def test_the_reader_gets_none_of_lycosas_secrets(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "s3cret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://x:s3cret@localhost/x")
    show = "import os, json; print(json.dumps({'text': repr(sorted(os.environ))}))"
    monkeypatch.setattr(documents, "_command", lambda name: [documents.sys.executable, "-c", show])
    answer = await answer_of(b"x")
    assert "JWT_SECRET" not in answer["result"]["text"]
    assert "DATABASE_URL" not in answer["result"]["text"]


async def test_a_broken_file_is_a_sentence_and_not_a_trace():
    answer = await answer_of(b"PK\x03\x04 not a zip")
    assert answer["status"] == "failed" and "Traceback" not in answer["error"]
    assert "handbook.docx" in answer["error"]
    old = await answer_of(b"\xd0\xcf\x11\xe0", name="old.doc")
    assert old["status"] == "failed" and ".docx" in old["error"]


# --- PDF files ----------------------------------------------------------------------


async def test_a_pdf_names_its_pages():
    answer = await answer_of(pdf("Delivery on Tuesday", "A kilogram: 83 SAR"), name="c.pdf")
    text = answer["result"]["text"]
    assert text == "[Page 1]\nDelivery on Tuesday\n\n[Page 2]\nA kilogram: 83 SAR"


async def test_pages_that_are_only_pictures_are_named():
    """Never as if the file had nothing more to say."""
    answer = await answer_of(pdf("Contract", PICTURE, BLANK, PICTURE), name="c.pdf")
    assert answer["status"] == "succeeded" and "Contract" in answer["result"]["text"]
    assert "Pages 2, 4" in answer["result"]["note"] and "3" not in answer["result"]["note"]


async def test_a_scan_that_cannot_be_read_says_so():
    answer = await answer_of(pdf(PICTURE, PICTURE), name="scan.pdf")
    assert answer["status"] == "failed"
    assert "scan" in answer["error"] and "picture" in answer["error"]
    assert "[ocr]" not in answer["error"]  # nothing a user of the app could do


def test_a_scan_is_read_by_text_recognition(monkeypatch):
    seen = []

    def read(data, pages, seconds=None):
        seen.append(pages)
        return {i: f"recognised {i + 1}" for i in pages}

    monkeypatch.setattr(scanned, "read", read)
    found = reader.read("scan.pdf", pdf("typed", PICTURE, PICTURE))
    assert seen == [[1, 2]]
    assert "[Page 1]\ntyped" in found["text"] and "[Page 3]\nrecognised 3" in found["text"]
    assert "Pages 2, 3" in found["note"] and "wrong" in found["note"]
    # Knowledge has the same reader
    assert loader.extract_text("scan.pdf", pdf(PICTURE)) == "recognised 1"


def test_pages_that_the_time_was_too_short_for_are_named(monkeypatch):
    monkeypatch.setattr(scanned, "read", lambda data, pages, seconds=None: {0: "one"})
    found = reader.read("scan.pdf", pdf(PICTURE, PICTURE, PICTURE))
    assert "[Page 1]\none" in found["text"] and "Pages 2, 3" in found["note"]


def test_a_picture_of_a_page_fits_the_recognition():
    pytest.importorskip("pypdfium2")
    [page] = scanned.pictures(pdf(PICTURE), [0], most=1000)
    index, pixels, width, height = page
    assert index == 0 and max(width, height) <= 1000 and len(pixels) == width * height * 4


@pytest.mark.parametrize(
    ("texts", "best"),
    [
        (["Holidays, full time: 24 days", "ا لـ"], 0),
        (["il l. ;: J", "ساعات العمل يوم الجمعة"], 1),
        (["", "شاي"], 1),
    ],
)
def test_the_language_that_reads_most_words_wins(texts, best):
    assert scanned.best_of(texts) == texts[best]


def test_a_table_of_a_word_file_stays_where_it_stands():
    """F-46: all tables came after all paragraphs, so a price stood under the wrong heading."""
    import docx

    document = docx.Document()
    for name, price in (("Drinks", "17"), ("Cakes", "21")):
        document.add_heading(name)
        document.add_table(rows=1, cols=1).cell(0, 0).text = price
    out = loader.BytesIO()
    document.save(out)
    assert loader.extract_text("p.docx", out.getvalue()) == "Drinks\n\n17\n\nCakes\n\n21"


@pytest.mark.parametrize(
    "seen, read",
    [  # as Windows gives the words: from left to right, in every script
        ("12 الملك طريق الزعفران، بلاط مقهى", "مقهى بلاط الزعفران، طريق الملك 12"),
        ("اليوم Low 2 Tide قهوة", "قهوة Low 2 Tide اليوم"),
        ("SAR 7400 السعر", "السعر 7400 SAR"),
        ("The word سلام صباح is Arabic", "The word صباح سلام is Arabic"),
        ("Warranty until 30 June 2027", "Warranty until 30 June 2027"),
    ],
)
def test_a_scanned_line_from_right_to_left_keeps_its_order(monkeypatch, seen, read):
    """F-51: every Arabic line of a scan was read backwards, word by word."""
    imaging = SimpleNamespace(
        BitmapAlphaMode=SimpleNamespace(IGNORE=0),
        BitmapPixelFormat=SimpleNamespace(BGRA8=0),
        SoftwareBitmap=SimpleNamespace(create_copy_from_buffer=lambda *_: None),
    )
    monkeypatch.setitem(sys.modules, "winrt.windows.graphics.imaging", imaging)
    words = [
        SimpleNamespace(text=word, bounding_rect=SimpleNamespace(x=100.0 * n))
        for n, word in enumerate(seen.split())
    ]
    page = SimpleNamespace(lines=[SimpleNamespace(text=seen, words=words)])
    waiting = SimpleNamespace(get=lambda: page)
    engine = SimpleNamespace(recognize_async=lambda _: waiting)
    assert scanned._recognise(engine, b"", 1, 1) == read
