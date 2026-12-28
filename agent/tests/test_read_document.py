"""Word, Excel and PDF files in an agent's folder (ADR-077). The agent gives them to the
controller as they are; their text is made there, with the reader of the knowledge base."""

import base64
import sys

import pytest

from lycosa_agent.workspace import tools
from lycosa_agent.workspace.tools import DOCUMENT, TOOLS, ToolRunner

WORD = b"PK\x03\x04 a Word file, \x00\x01\x02 as far as this side knows"


@pytest.fixture
def root(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture
def ask(root, tmp_path):
    runner = ToolRunner([str(root)], "token", tmp_path / "checkpoints")
    count = iter(range(10**6))

    def go(tool, **arguments):
        return runner.run(
            call_id=f"c{next(count)}",
            tool=tool,
            arguments=arguments,
            workspace=str(root.resolve()),
        )

    return go


def test_a_document_goes_to_the_controller_as_it_is(root, ask):
    (root / "docs").mkdir()
    (root / "docs" / "handbook.docx").write_bytes(WORD)
    result = ask("read_document", path="docs/handbook.docx", part=2)
    assert result.status == "succeeded", result.error
    assert base64.b64decode(result.result["base64"]) == WORD
    assert result.result["path"] == "docs/handbook.docx" and result.affected_paths == []


def test_an_older_controller_never_offers_it():
    """It would give a model the file's bytes. It offers only the kinds of tools it knows."""
    known = {"read", "write", "destructive", "command", "control", "external", "browser"}
    assert TOOLS["read_document"].risk == DOCUMENT and DOCUMENT not in known


def test_a_text_file_is_for_read_file(root, ask):
    (root / "notes.txt").write_text("hello")
    result = ask("read_document", path="notes.txt")
    assert result.status == "failed" and "read_file" in result.error


def test_a_document_that_is_too_large_is_refused_with_its_limit(root, ask, monkeypatch):
    monkeypatch.setattr(tools, "MAX_DOCUMENT_BYTES", 2 * 1024 * 1024)
    (root / "big.pdf").write_bytes(b"%PDF" + bytes(2 * 1024 * 1024))
    result = ask("read_document", path="big.pdf")
    assert result.status == "failed" and "2 MB" in result.error


def test_a_document_outside_the_folder_is_refused(root, ask, tmp_path):
    (tmp_path / "secret.docx").write_bytes(WORD)
    assert ask("read_document", path="../secret.docx").status == "failed"
    assert ask("read_document", path=str(tmp_path / "secret.docx")).status == "failed"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
def test_a_link_to_a_document_is_not_followed(root, ask, tmp_path):
    (tmp_path / "secret.docx").write_bytes(WORD)
    (root / "link.docx").symlink_to(tmp_path / "secret.docx")
    assert ask("read_document", path="link.docx").status == "failed"


@pytest.mark.parametrize(
    ("name", "kind"), [("a.docx", "Word"), ("b.XLSX", "Excel"), ("c.pdf", "PDF"), ("d.odt", "Open")]
)
def test_read_file_says_which_tool_reads_a_document(root, ask, name, kind):
    (root / name).write_bytes(WORD)
    result = ask("read_file", path=name)
    assert result.status == "failed"
    assert "read_document" in result.error and kind in result.error


def test_an_edit_of_a_document_says_that_it_cant_be_changed(root, ask):
    (root / "a.docx").write_bytes(WORD)
    result = ask("edit_file", path="a.docx", old_text="x", new_text="y")
    assert result.status == "failed"
    assert "read_document" in result.error and "can't be changed" in result.error


def test_a_picture_is_still_no_text_file(root, ask):
    (root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    result = ask("read_file", path="photo.png")
    assert result.status == "failed" and "read_document" not in result.error


def test_a_search_names_the_documents_it_did_not_look_into(root, ask):
    (root / "handbook.docx").write_bytes(WORD)
    (root / "prices.xlsx").write_bytes(WORD)
    (root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    result = ask("search_content", query="holidays")
    said = result.result["left_out"]
    [documents] = [s for s in said if "read_document" in s]
    assert documents.startswith("2 documents") and "handbook.docx, prices.xlsx" in documents
    [other] = [s for s in said if "photo.png" in s]
    assert other.startswith("1 file left out that isn't text") and "handbook" not in other
