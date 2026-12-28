"""Document loading and chunking: bytes in, text chunks out."""

import csv
import io
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any


class ExtractionError(ValueError):
    """The document's text could not be extracted; message is operator-facing."""


class NoTextLayer(ExtractionError):
    """A PDF that is only pictures, and nothing here reads text from a picture."""


# Extracted text may not exceed what a plain-text upload could carry (the raw
# 20 MB cap). CSV header labels, JSON key paths, shared PDF content streams and
# compressed DOCX parts otherwise expand a small upload without bound (ADR-030).
MAX_EXTRACTED_CHARS = 20 * 1024 * 1024
# A DOCX is a zip: refuse archives that declare a huge inflated size before
# python-docx decompresses them.
MAX_DOCX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024


class _TextBudget:
    """Running size of a loader's output, checked as it is produced so an
    expanding document fails before it is ever fully materialized."""

    def __init__(self, filename: str) -> None:
        self._filename = filename
        self._used = 0

    def take(self, text: str) -> str:
        self._used += len(text) + 1  # + separator
        if self._used > MAX_EXTRACTED_CHARS:
            raise ExtractionError(
                f"{self._filename!r} expands past the {MAX_EXTRACTED_CHARS:,}-character "
                "extraction limit"
            )
        return text


def _ocr_pdf(filename: str, reader: Any) -> str | None:
    """Best-effort OCR over the page images of a text-layer-less PDF. Returns
    None when the optional OCR stack (`.[ocr]` extra + the tesseract binary)
    is not installed, so the caller can fail with an operator-facing message
    instead — OCR stays off by default (ADR-026)."""
    try:
        import pytesseract
        from PIL import Image  # noqa: F401 — pypdf needs Pillow to decode page images
    except ImportError:
        return None
    pages: list[str] = []
    budget = _TextBudget(filename)
    try:
        for page in reader.pages:
            texts = [pytesseract.image_to_string(image.image) for image in page.images]
            pages.append(budget.take("\n".join(t.strip() for t in texts if t.strip())))
    except pytesseract.TesseractNotFoundError:
        return None
    except Exception as exc:
        raise ExtractionError(f"OCR failed for PDF {filename!r}: {exc}") from exc
    return "\n\n".join(p for p in pages if p)


@dataclass
class PdfPages:
    texts: list[str]
    recognised: list[int] = field(default_factory=list)  # pages read from their picture
    unread: list[int] = field(default_factory=list)  # pages that are a picture, not read


def _shows_a_picture(page: Any) -> bool:
    try:
        return bool(page.images.keys())
    except Exception:  # a page that can't be looked into isn't called empty
        return True


def pdf_pages(filename: str, data: bytes, seconds: float | None = None) -> PdfPages:
    """The text of each page. Pages that are only a picture are read by text
    recognition where this computer has one, for at most `seconds`, and named."""
    from pypdf import PdfReader

    from app.services.knowledge import scanned

    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            # some PDFs carry an owner password only; an empty user password opens them
            try:
                decrypted = bool(reader.decrypt(""))
            except Exception:
                decrypted = False
            if not decrypted:
                raise ExtractionError(
                    f"PDF {filename!r} is password-protected — upload a decrypted copy"
                )
        budget = _TextBudget(filename)
        found = PdfPages([budget.take(page.extract_text() or "") for page in reader.pages])
        empty = [i for i, text in enumerate(found.texts) if not text.strip()]
        no_text = len(empty) == len(found.texts)
        scans = empty if no_text else [i for i in empty if _shows_a_picture(reader.pages[i])]
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(
            f"could not parse PDF {filename!r} (corrupt or unsupported file): {exc}"
        ) from exc
    if not scans:
        return found
    # pages without a text layer: scanned, or only a picture (issue #29)
    texts = scanned.read(data, scans, seconds)
    for index, text in (texts or {}).items():
        found.texts[index] = budget.take(text)
        if text.strip():
            found.recognised.append(index + 1)
    found.unread = [i + 1 for i in scans if i not in (texts or {})]
    if not no_text or found.recognised:
        return found
    ocr_text = "" if texts is not None else _ocr_pdf(filename, reader)
    if ocr_text is None:
        raise NoTextLayer(
            f"PDF {filename!r} has no text layer — it looks like a scanned/image-only "
            "document. OCR support is not installed on this controller (install the "
            "backend's [ocr] extra plus the tesseract binary), or upload a text-layer PDF"
        )
    if not ocr_text.strip():
        raise ExtractionError(
            f"PDF {filename!r} has no text layer and OCR found no readable text in its pages"
        )
    return PdfPages([ocr_text])


def _extract_pdf(filename: str, data: bytes) -> str:
    return "\n\n".join(pdf_pages(filename, data).texts)


def _extract_docx(filename: str, data: bytes) -> str:
    """Paragraphs become blank-line-separated blocks (so the paragraph chunker
    packs them); each table row becomes a 'cell | cell | ...' block."""
    import zipfile

    import docx
    from docx.table import Table

    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            declared = sum(info.file_size for info in archive.infolist())
        if declared > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise ExtractionError(
                f"DOCX {filename!r} declares {declared:,} uncompressed bytes, over the "
                f"{MAX_DOCX_UNCOMPRESSED_BYTES:,}-byte limit"
            )
        document = docx.Document(BytesIO(data))
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(
            f"could not parse DOCX {filename!r} (corrupt or unsupported file): {exc}"
        ) from exc
    budget = _TextBudget(filename)
    blocks = []
    for part in document.iter_inner_content():  # in the order of the file (F-46)
        if isinstance(part, Table):
            for row in part.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    blocks.append(budget.take(" | ".join(cells)))
        elif part.text.strip():
            blocks.append(budget.take(part.text.strip()))
    if not blocks:
        raise ExtractionError(f"DOCX {filename!r} contained no extractable text")
    return "\n\n".join(blocks)


def _extract_csv(filename: str, data: bytes) -> str:
    """Each row becomes a 'header: value | ...' paragraph so retrieval can
    isolate a single record. The first row is taken as the header (ADR-024)."""
    text = data.decode("utf-8-sig", errors="replace")  # -sig strips a BOM if present
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as exc:
        raise ExtractionError(f"could not parse CSV {filename!r}: {exc}") from exc
    rows = [r for r in rows if any(cell.strip() for cell in r)]  # drop blank lines
    if len(rows) < 2:
        raise ExtractionError(f"CSV {filename!r} has no data rows below the header")
    header = [h.strip() for h in rows[0]]
    budget = _TextBudget(filename)
    records = []
    for row in rows[1:]:
        fields = []
        for i, value in enumerate(row):
            value = value.strip()
            if not value:
                continue
            label = header[i] if i < len(header) and header[i] else f"col{i + 1}"
            fields.append(f"{label}: {value}")
        if fields:
            records.append(budget.take(" | ".join(fields)))
    if not records:
        raise ExtractionError(f"CSV {filename!r} has no non-empty data rows")
    return "\n\n".join(records)


def _json_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def _flatten_json(node: Any, prefix: str = "") -> Iterator[str]:
    """Yield 'a.b[0]: value' leaf lines, keeping structure searchable."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _flatten_json(value, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _flatten_json(value, f"{prefix}[{index}]")
    else:
        leaf = _json_scalar(node)
        yield f"{prefix}: {leaf}" if prefix else leaf


def _extract_json(filename: str, data: bytes) -> str:
    """A top-level array yields one record (paragraph) per element; any other
    value is flattened to path/value lines (ADR-024)."""
    try:
        parsed = json.loads(data.decode("utf-8-sig", errors="replace"))
    except (json.JSONDecodeError, ValueError) as exc:
        raise ExtractionError(f"could not parse JSON {filename!r}: {exc}") from exc
    budget = _TextBudget(filename)
    items = parsed if isinstance(parsed, list) else [parsed]
    records = ["\n".join(budget.take(line) for line in _flatten_json(item)) for item in items]
    text = "\n\n".join(r for r in records if r.strip())
    if not text.strip():
        raise ExtractionError(f"JSON {filename!r} contained no extractable values")
    return text


_ZIP_MAGIC = b"PK\x03\x04"  # docx/xlsx/pptx/odt/zip
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy .doc/.xls/.ppt
# A real text file may carry a few mojibake bytes (still replaced, not fatal);
# wholesale binary decodes to a large share of replacement chars — refuse it.
_MAX_REPLACEMENT_CHARS = 4
_MAX_REPLACEMENT_RATIO = 0.05


SUPPORTED_FORMATS = (
    "PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx), OpenDocument (.odt, .ods, .odp), "
    "EPUB, HTML, RTF, CSV, TSV, JSON, Markdown and other plain text"
)


def _utf16_text(data: bytes) -> str | None:
    """UTF-16 with a BOM, if it really is text: binary that happens to start
    with those two bytes decodes to control, format and unassigned characters."""
    import unicodedata

    try:
        text = data.decode("utf-16")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    odd = sum(1 for ch in text if unicodedata.category(ch)[0] == "C" and ch not in "\n\r\t")
    return text if odd / len(text) <= _MAX_REPLACEMENT_RATIO else None


def _decode_text(filename: str, data: bytes) -> str:
    """Plain text (md/txt/code/xml/yaml...) as UTF-8, or UTF-16 with a BOM (what
    Windows Notepad saves as "Unicode"), refusing binary content: silently
    embedding undecodable bytes stores unsearchable junk as 'embedded' (#28)."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        decoded = _utf16_text(data)
        if decoded is not None:
            return decoded
    if data.startswith(_ZIP_MAGIC) or data.startswith(_OLE2_MAGIC):
        raise ExtractionError(
            f"{filename!r} is a binary document format with no loader. "
            f"Supported: {SUPPORTED_FORMATS}"
        )
    text = data.decode("utf-8-sig", errors="replace")
    replacements = text.count("�")
    if "\x00" in text or (
        replacements > _MAX_REPLACEMENT_CHARS and replacements / len(text) > _MAX_REPLACEMENT_RATIO
    ):
        raise ExtractionError(
            f"{filename!r} is not UTF-8 text and not a supported document. "
            f"Supported: {SUPPORTED_FORMATS}"
        )
    return text


def extract_text(filename: str, data: bytes) -> str:
    """PDF via pypdf; DOCX via python-docx; CSV/JSON parsed structure-aware
    (ADR-024); Excel, PowerPoint, OpenDocument, EPUB, HTML, RTF and TSV via
    `formats`; everything else must decode as text (md/txt/code)."""
    from app.services.knowledge.formats import EXTRACTORS, LEGACY_OFFICE

    name = filename.lower()
    suffix = name[name.rfind(".") :] if "." in name else ""
    if suffix in EXTRACTORS:
        return EXTRACTORS[suffix](filename, data)
    if suffix in LEGACY_OFFICE:
        raise ExtractionError(
            f"{filename!r} is an old binary Office file. Open it and save it as "
            f"{LEGACY_OFFICE[suffix]} (File → Save As), then upload that"
        )
    if name.endswith(".pdf"):
        return _extract_pdf(filename, data)
    if name.endswith(".docx"):
        return _extract_docx(filename, data)
    if name.endswith(".csv"):
        return _extract_csv(filename, data)
    if name.endswith(".json"):
        return _extract_json(filename, data)
    return _decode_text(filename, data)


def chunk_text(text: str, size: int = 800, overlap: int = 100) -> list[str]:
    """Paragraph-aware chunking: pack paragraphs up to `size` chars; oversized
    paragraphs are hard-split with `overlap` chars of continuity."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for paragraph in paragraphs:
        if len(paragraph) > size:
            flush()
            start = 0
            while start < len(paragraph):
                chunks.append(paragraph[start : start + size].strip())
                start += size - overlap
        elif len(current) + len(paragraph) + 2 > size:
            flush()
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    flush()
    return chunks
