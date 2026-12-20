"""Every common document type reaches the knowledge base (owner request
2026-12-20). The fixtures were made with the real libraries (openpyxl,
python-pptx, odfpy, ebooklib) and LibreOffice; the controller reads them with
the standard library."""

import io
import zipfile
from pathlib import Path

import pytest

from app.services.knowledge import formats
from app.services.knowledge.loader import ExtractionError, extract_text
from tests.conftest import ADMIN_EMAIL, bearer, login
from tests.test_knowledge_ingest import create_collection, upload

DOCS = Path(__file__).parent / "fixtures" / "documents"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("spiders.xlsx", ["Sheet: Spiders", "Sheet: Notes", "Wolf spiders hunt at night",
                          "Species: Lycosa tarantula | Venom: mild | Size (cm): 2.5"]),
        ("counts-libreoffice.xlsx", ["Garden: North | Count: 12", "Garden: South | Count: 7"]),
        ("spiders.pptx", ["Slide 1: Wolf spiders", "They carry their spiderlings on their backs",
                          "Notes: Mention the eye arrangement", "Slide 2: Habitat"]),
        ("intro-libreoffice.pptx", ["Slide 1: Spiders are not insects"]),
        ("spiders.odt", ["Lycosa", "Wolf spiders are agile hunters."]),
        ("counts.ods", ["Sheet: Counts", "Garden: North | Count: 12"]),
        ("intro.odp", ["Spiders are not insects"]),
        ("spider-book.epub", ["Chapter One", "The wolf spider waits.", "Then it pounces."]),
        ("notes.rtf", ["Wolf spiders hunt at night.", "عنكبوت الذئب يصطاد ليلاً."]),
    ],
)  # fmt: skip
def test_each_format_yields_its_text(name, expected):
    text = extract_text(name, (DOCS / name).read_bytes())
    for piece in expected:
        assert piece in text, (name, piece)


def test_chapters_keep_their_order():
    text = extract_text("b.epub", (DOCS / "spider-book.epub").read_bytes())
    assert text.index("Chapter One") < text.index("Chapter Two")


def test_html_keeps_text_and_tables_and_drops_scripts():
    page = (
        b"<html><head><title>Spiders</title><script>steal()</script></head><body>"
        b"<h1>Wolf spiders</h1><p>Fast &amp; agile.</p><style>p{}</style>"
        b"<table><tr><th>Name</th><th>Size</th></tr><tr><td>Lycosa</td><td>2 cm</td></tr></table>"
        b"</body></html>"
    )
    text = extract_text("page.html", page)
    assert "Wolf spiders" in text and "Fast & agile." in text
    assert "Name | Size" in text and "Lycosa | 2 cm" in text
    assert "steal" not in text and "p{}" not in text


def test_tsv_rows_become_records():
    text = extract_text("t.tsv", b"name\tsize\nLycosa\t2 cm\n")
    assert text == "name: Lycosa | size: 2 cm"


def test_utf16_text_from_windows_notepad():
    assert extract_text("notes.txt", "Hello عالم".encode("utf-16")) == "Hello عالم"


def test_markdown_and_code_stay_plain_text():
    assert extract_text("a.md", b"# Title\n\nBody") == "# Title\n\nBody"
    assert "def f" in extract_text("a.py", b"def f():\n    return 1\n")


@pytest.mark.parametrize(
    ("suffix", "modern"), [(".doc", ".docx"), (".xls", ".xlsx"), (".ppt", ".pptx")]
)
def test_old_binary_office_files_say_how_to_convert(suffix, modern):
    with pytest.raises(ExtractionError, match=rf"save it as \{modern}"):
        extract_text(f"old{suffix}", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)


def test_an_unknown_binary_lists_what_is_supported():
    with pytest.raises(ExtractionError, match="Excel"):
        extract_text("x.bin", b"\x00\x01\x02" * 100)


def _zip(parts: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_an_archive_that_inflates_too_far_is_refused(monkeypatch):
    monkeypatch.setattr(formats, "MAX_ARCHIVE_BYTES", 1000)
    bomb = _zip({"xl/workbook.xml": b"<workbook/>", "pad": b"\0" * 5000})
    with pytest.raises(ExtractionError, match="uncompressed bytes"):
        extract_text("bomb.xlsx", bomb)


def test_xml_entity_declarations_are_refused():
    evil = _zip(
        {"content.xml": b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]><d>&a;&a;</d>'}
    )
    with pytest.raises(ExtractionError, match="entities"):
        extract_text("evil.odt", evil)


def test_a_corrupt_archive_is_a_clear_error():
    with pytest.raises(ExtractionError, match="corrupt"):
        extract_text("broken.pptx", b"PK\x03\x04 not really a zip")


def test_an_empty_workbook_says_so():
    empty = _zip({"xl/workbook.xml": b'<workbook xmlns="x"><sheets/></workbook>'})
    with pytest.raises(ExtractionError, match="no extractable text"):
        extract_text("empty.xlsx", empty)


async def test_an_excel_upload_is_searchable(client, users, qdrant):
    token = await login(client, ADMIN_EMAIL)
    collection = await create_collection(client, token, name="spreadsheets")
    document = await upload(
        client, token, collection["id"], "spiders.xlsx", (DOCS / "spiders.xlsx").read_bytes()
    )
    assert document["status"] == "embedded" and document["chunk_count"] >= 1
    found = await client.post(
        "/api/v1/knowledge/retrieve",
        headers=bearer(token),
        json={"query": "Hogna carolinensis venom", "collection": "spreadsheets"},
    )
    assert any("Hogna carolinensis" in c["text"] for c in found.json()["chunks"])


def _picker_extensions() -> set[str]:
    """The desktop file picker's "Documents" filter (desktop-tauri commands.rs)."""
    import re

    source = (
        Path(__file__).parents[2] / "desktop-tauri" / "src-tauri" / "src" / "commands.rs"
    ).read_text()
    block = re.search(r"KNOWLEDGE_EXTENSIONS: &\[&str\] = &\[(.*?)\];", source, re.S)
    assert block, "KNOWLEDGE_EXTENSIONS not found"
    return {f".{e}" for e in re.findall(r'"([a-z0-9]+)"', block.group(1))}


def test_the_desktop_picker_offers_every_format_the_controller_reads():
    offered = _picker_extensions()
    assert set(formats.EXTRACTORS) <= offered
    assert {".pdf", ".docx", ".csv", ".json", ".txt", ".md"} <= offered
    # nothing offered that the controller would refuse as binary
    assert not offered & set(formats.LEGACY_OFFICE)
