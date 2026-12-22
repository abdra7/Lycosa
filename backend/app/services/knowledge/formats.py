"""More document formats for the knowledge base, read with the standard
library only (the bundled runtime installs nothing extra): Excel (.xlsx,
.xlsm), PowerPoint (.pptx), OpenDocument (.odt, .ods, .odp), EPUB, HTML, RTF
and TSV. Office and OpenDocument files are zipped XML; every archive is
checked before it is inflated, and XML carrying entity declarations is
refused (Office never uses them, and they are how XML bombs expand)."""

import csv
import io
import posixpath
import re
import zipfile
from collections.abc import Callable, Iterator
from html.parser import HTMLParser
from xml.etree import ElementTree

from app.services.knowledge.loader import ExtractionError
from app.services.knowledge.loader import _TextBudget as TextBudget

MAX_ARCHIVE_BYTES = 200 * 1024 * 1024  # declared inflated size of all members
MAX_ARCHIVE_MEMBERS = 10_000
MAX_REPEATED_CELLS = 100  # OpenDocument repeats empty cells thousands of times


# --- shared helpers ---------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class _Archive:
    def __init__(self, filename: str, data: bytes, kind: str) -> None:
        self.filename, self.kind = filename, kind
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zip.infolist()
        except zipfile.BadZipFile as exc:
            raise ExtractionError(
                f"could not open {kind} {filename!r} (corrupt or unsupported file): {exc}"
            ) from exc
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            raise ExtractionError(f"{kind} {filename!r} has too many parts")
        declared = sum(info.file_size for info in infos)
        if declared > MAX_ARCHIVE_BYTES:
            raise ExtractionError(
                f"{kind} {filename!r} declares {declared:,} uncompressed bytes, over the "
                f"{MAX_ARCHIVE_BYTES:,}-byte limit"
            )
        self.names = {info.filename for info in infos}

    def read(self, name: str) -> bytes | None:
        if name not in self.names:
            return None
        return self.zip.read(name)

    def xml(self, name: str) -> ElementTree.Element | None:
        raw = self.read(name)
        if raw is None:
            return None
        if b"<!ENTITY" in raw:
            raise ExtractionError(f"{self.kind} {self.filename!r} uses XML entities; refused")
        try:
            return ElementTree.fromstring(raw)
        except ElementTree.ParseError as exc:
            raise ExtractionError(
                f"could not parse {self.kind} {self.filename!r} (corrupt part {name}): {exc}"
            ) from exc


def _records(rows: list[list[str]], budget: TextBudget) -> list[str]:
    """CSV-style records: the first non-empty row labels the columns."""
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []
    if len(rows) == 1:
        return [budget.take(" | ".join(c.strip() for c in rows[0] if c.strip()))]
    header = [h.strip() for h in rows[0]]
    records = []
    for row in rows[1:]:
        fields = []
        for i, value in enumerate(row):
            value = value.strip()
            if value:
                label = header[i] if i < len(header) and header[i] else f"col{i + 1}"
                fields.append(f"{label}: {value}")
        if fields:
            records.append(budget.take(" | ".join(fields)))
    return records


def _finish(blocks: list[str], kind: str, filename: str) -> str:
    text = "\n\n".join(b for b in blocks if b.strip())
    if not text.strip():
        raise ExtractionError(f"{kind} {filename!r} contained no extractable text")
    return text


# --- Excel ------------------------------------------------------------------------

_CELL_REF = re.compile(r"([A-Z]+)")


def _column(ref: str | None, fallback: int) -> int:
    match = _CELL_REF.match(ref or "")
    if not match:
        return fallback
    number = 0
    for letter in match.group(1):
        number = number * 26 + (ord(letter) - 64)
    return number - 1


def _relationships(archive: _Archive, rels_path: str, base: str) -> dict[str, str]:
    root = archive.xml(rels_path)
    targets: dict[str, str] = {}
    if root is None:
        return targets
    for rel in root:
        rid, target = rel.get("Id"), rel.get("Target")
        if rid and target:
            path = target.lstrip("/") if target.startswith("/") else posixpath.join(base, target)
            targets[rid] = posixpath.normpath(path)
    return targets


def extract_xlsx(filename: str, data: bytes) -> str:
    archive = _Archive(filename, data, "Excel workbook")
    shared: list[str] = []
    strings = archive.xml("xl/sharedStrings.xml")
    if strings is not None:
        for item in strings:
            shared.append("".join(t.text or "" for t in item.iter() if _local(t.tag) == "t"))
    workbook = archive.xml("xl/workbook.xml")
    if workbook is None:
        raise ExtractionError(f"Excel workbook {filename!r} has no workbook part")
    targets = _relationships(archive, "xl/_rels/workbook.xml.rels", "xl")
    budget = TextBudget(filename)
    blocks: list[str] = []
    for sheet in (e for e in workbook.iter() if _local(e.tag) == "sheet"):
        rid = next((v for k, v in sheet.attrib.items() if _local(k) == "id"), None)
        root = archive.xml(targets.get(rid or "", ""))
        if root is None:
            continue
        rows: list[list[str]] = []
        for row in (e for e in root.iter() if _local(e.tag) == "row"):
            cells: dict[int, str] = {}
            for index, cell in enumerate(c for c in row if _local(c.tag) == "c"):
                kind = cell.get("t")
                value = next((c.text or "" for c in cell if _local(c.tag) == "v"), "")
                if kind == "s" and value.isdigit() and int(value) < len(shared):
                    value = shared[int(value)]
                elif kind == "inlineStr":
                    value = "".join(t.text or "" for t in cell.iter() if _local(t.tag) == "t")
                elif kind == "b":
                    value = "TRUE" if value == "1" else "FALSE"
                if value.strip():
                    cells[_column(cell.get("r"), index)] = value
            if cells:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
        records = _records(rows, budget)
        if records:
            blocks.append(budget.take(f"Sheet: {sheet.get('name', '')}"))
            blocks.extend(records)
    return _finish(blocks, "Excel workbook", filename)


# --- PowerPoint -------------------------------------------------------------------


def _paragraphs(root: ElementTree.Element, paragraph: str, run_text: str) -> Iterator[str]:
    for p in (e for e in root.iter() if _local(e.tag) == paragraph):
        text = "".join(t.text or "" for t in p.iter() if _local(t.tag) == run_text).strip()
        if text:
            yield text


def extract_pptx(filename: str, data: bytes) -> str:
    archive = _Archive(filename, data, "PowerPoint deck")
    presentation = archive.xml("ppt/presentation.xml")
    targets = _relationships(archive, "ppt/_rels/presentation.xml.rels", "ppt")
    slides: list[str] = []
    if presentation is not None:
        for slide in (e for e in presentation.iter() if _local(e.tag) == "sldId"):
            rid = next((v for k, v in slide.attrib.items() if _local(k) == "id"), None)
            if rid in targets:
                slides.append(targets[rid])
    if not slides:  # no order recorded: slide1, slide2, ...
        numbered = [n for n in archive.names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        slides = sorted(numbered, key=lambda n: int(re.findall(r"\d+", n)[-1]))
    budget = TextBudget(filename)
    blocks: list[str] = []
    for number, path in enumerate(slides, start=1):
        root = archive.xml(path)
        if root is None:
            continue
        lines = list(_paragraphs(root, "p", "t"))
        notes_path = None
        rels = _relationships(
            archive,
            posixpath.join(posixpath.dirname(path), "_rels", posixpath.basename(path) + ".rels"),
            posixpath.dirname(path),
        )
        notes_path = next((t for t in rels.values() if "notesSlide" in t), None)
        notes_root = archive.xml(notes_path) if notes_path else None
        notes = list(_paragraphs(notes_root, "p", "t")) if notes_root is not None else []
        notes = [n for n in notes if not n.isdigit()]  # the slide-number placeholder
        if lines or notes:
            text = f"Slide {number}: " + "\n".join(lines)
            if notes:
                text += "\nNotes: " + "\n".join(notes)
            blocks.append(budget.take(text))
    return _finish(blocks, "PowerPoint deck", filename)


# --- OpenDocument -----------------------------------------------------------------


def _odf_text(element: ElementTree.Element) -> str:
    parts: list[str] = []

    def walk(node: ElementTree.Element) -> None:
        name = _local(node.tag)
        if name == "s":
            parts.append(" " * min(int(node.get(_attr(node, "c"), "1") or 1), 50))
        elif name == "tab":
            parts.append("\t")
        elif name == "line-break":
            parts.append("\n")
        elif node.text:
            parts.append(node.text)
        for child in node:
            walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(element)
    return "".join(parts)


def _attr(node: ElementTree.Element, name: str) -> str:
    return next((k for k in node.attrib if _local(k) == name), name)


def _repeat(node: ElementTree.Element, name: str) -> int:
    try:
        return max(1, int(node.get(_attr(node, name), "1")))
    except ValueError:
        return 1


_CELL_TAGS = ("table-cell", "covered-table-cell")


def extract_odf(filename: str, data: bytes) -> str:
    kind = {
        ".odt": "OpenDocument text",
        ".ods": "OpenDocument spreadsheet",
        ".odp": "OpenDocument presentation",
    }.get(posixpath.splitext(filename.lower())[1], "OpenDocument file")
    archive = _Archive(filename, data, kind)
    root = archive.xml("content.xml")
    if root is None:
        raise ExtractionError(f"{kind} {filename!r} has no content part")
    budget = TextBudget(filename)
    blocks: list[str] = []

    def walk(node: ElementTree.Element) -> None:
        name = _local(node.tag)
        if name == "table":
            rows: list[list[str]] = []
            for row in (r for r in node.iter() if _local(r.tag) == "table-row"):
                cells: list[str] = []
                for cell in (
                    c for c in row if _local(c.tag) in ("table-cell", "covered-table-cell")
                ):
                    text = "\n".join(
                        _odf_text(p) for p in cell if _local(p.tag) in ("p", "h")
                    ).strip()
                    repeat = _repeat(cell, "number-columns-repeated")
                    cells.extend([text] * (min(repeat, MAX_REPEATED_CELLS) if text else 1))
                if any(cells):
                    rows.append(cells)
            if node.get(_attr(node, "name")):
                blocks.append(budget.take(f"Sheet: {node.get(_attr(node, 'name'))}"))
            blocks.extend(_records(rows, budget))
            return
        if name in ("p", "h"):
            text = _odf_text(node).strip()
            if text:
                blocks.append(budget.take(text))
            return
        if name == "page":  # a presentation slide
            blocks.append(budget.take(f"Slide: {node.get(_attr(node, 'name'), '')}"))
        for child in node:
            walk(child)

    walk(root)
    return _finish(blocks, kind, filename)


# --- HTML and EPUB ----------------------------------------------------------------

_BLOCK_TAGS = {
    "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section",
    "article", "header", "footer", "blockquote", "pre", "table", "ul", "ol", "dt", "dd",
}  # fmt: skip
_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head"}


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0
        self.title: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self.in_title = True
        elif tag in _SKIP_TAGS:
            self.skipping += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        elif tag in _SKIP_TAGS:
            self.skipping = max(0, self.skipping - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title.append(data)
        elif not self.skipping:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _HTMLText()
    parser.feed(markup)
    parser.close()
    lines = (
        re.sub(r"[ \t\r\f\v]+", " ", line).strip(" |") for line in "".join(parser.parts).split("\n")
    )
    body = "\n\n".join(line for line in lines if line)
    title = " ".join("".join(parser.title).split())
    return f"{title}\n\n{body}" if title and title not in body[:200] else body


def _decode(data: bytes) -> str:
    for bom, codec in (
        (b"\xef\xbb\xbf", "utf-8-sig"),
        (b"\xff\xfe", "utf-16"),
        (b"\xfe\xff", "utf-16"),
    ):
        if data.startswith(bom):
            return data.decode(codec, errors="replace")
    head = data[:1024].decode("ascii", errors="ignore").lower()
    match = re.search(r'charset=["\']?([a-z0-9_-]+)', head)
    if match:
        try:
            return data.decode(match.group(1), errors="replace")
        except LookupError:
            pass
    return data.decode("utf-8", errors="replace")


def extract_html(filename: str, data: bytes) -> str:
    budget = TextBudget(filename)
    return _finish([budget.take(html_to_text(_decode(data)))], "HTML page", filename)


def extract_epub(filename: str, data: bytes) -> str:
    archive = _Archive(filename, data, "EPUB book")
    container = archive.xml("META-INF/container.xml")
    opf_path = None
    if container is not None:
        opf_path = next(
            (e.get("full-path") for e in container.iter() if _local(e.tag) == "rootfile"), None
        )
    opf = archive.xml(opf_path) if opf_path else None
    chapters: list[str] = []
    if opf is not None and opf_path:
        base = posixpath.dirname(opf_path)
        manifest = {
            e.get("id"): posixpath.normpath(posixpath.join(base, e.get("href", "")))
            for e in opf.iter()
            if _local(e.tag) == "item"
        }
        for ref in (e for e in opf.iter() if _local(e.tag) == "itemref"):
            path = manifest.get(ref.get("idref"))
            if path:
                chapters.append(path)
    if not chapters:
        chapters = sorted(n for n in archive.names if n.endswith((".xhtml", ".html", ".htm")))
    budget = TextBudget(filename)
    blocks = []
    for path in chapters:
        raw = archive.read(path)
        if raw is not None:
            blocks.append(budget.take(html_to_text(_decode(raw))))
    return _finish(blocks, "EPUB book", filename)


# --- RTF --------------------------------------------------------------------------

_RTF_TOKEN = re.compile(
    r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|[\r\n]+|([^\\{}\r\n]+)"
)
_RTF_DESTINATIONS = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "footer",
    "headerl", "headerr", "footerl", "footerr", "xmlnstbl", "listtable", "listoverridetable",
    "rsidtbl", "generator", "themedata", "colorschememapping", "datastore", "latentstyles",
    "fldinst", "bkmkstart", "bkmkend", "revtbl", "pgdsctbl", "filetbl",
}  # fmt: skip


def rtf_to_text(rtf: str) -> str:
    """A small RTF reader: text, paragraphs, \\'hh bytes in the document's code
    page and \\uN characters; ignorable destinations are skipped."""
    out: list[str] = []
    stack: list[tuple[bool, int]] = []
    skipping, uc_skip, pending_skip = False, 1, 0
    codepage = "cp1252"
    for match in _RTF_TOKEN.finditer(rtf):
        word, arg, hexbyte, symbol, brace, text = match.groups()
        if brace == "{":
            stack.append((skipping, uc_skip))
            continue
        if brace == "}":
            skipping, uc_skip = stack.pop() if stack else (False, 1)
            continue
        if pending_skip and (text or hexbyte):
            if text:
                cut = min(pending_skip, len(text))
                text, pending_skip = text[cut:], pending_skip - cut
            else:
                pending_skip -= 1
                continue
        if symbol is not None:
            if symbol == "*":
                skipping = True
            elif not skipping and symbol in "\\{}":
                out.append(symbol)
            elif not skipping and symbol == "~":
                out.append("\u00a0")
            continue
        if word is not None:
            if word in _RTF_DESTINATIONS:
                skipping = True
            elif word == "ansicpg" and arg:
                codepage = f"cp{arg}"
            elif word == "uc" and arg:
                uc_skip = int(arg)
            elif skipping:
                pass
            elif word in ("par", "line", "sect", "page", "row"):
                out.append("\n")
            elif word in ("tab", "cell"):
                out.append("\t")
            elif word == "u" and arg:
                out.append(chr(int(arg) % 65536))
                pending_skip = uc_skip
            continue
        if skipping:
            continue
        if hexbyte:
            try:
                out.append(bytes([int(hexbyte, 16)]).decode(codepage))
            except (LookupError, UnicodeDecodeError):
                out.append(bytes([int(hexbyte, 16)]).decode("cp1252", errors="replace"))
        elif text:
            out.append(text)
    lines = (" ".join(line.split()) for line in "".join(out).split("\n"))
    return "\n\n".join(line for line in lines if line)


def extract_rtf(filename: str, data: bytes) -> str:
    if not data.lstrip().startswith(b"{\\rtf"):
        raise ExtractionError(f"{filename!r} is not an RTF document")
    budget = TextBudget(filename)
    text = rtf_to_text(data.decode("latin-1"))
    return _finish([budget.take(text)], "RTF document", filename)


# --- TSV --------------------------------------------------------------------------


def extract_tsv(filename: str, data: bytes) -> str:
    text = _decode(data)
    rows = list(csv.reader(io.StringIO(text), delimiter="\t"))
    budget = TextBudget(filename)
    records = _records(rows, budget)
    if len([r for r in rows if any(c.strip() for c in r)]) < 2:
        raise ExtractionError(f"TSV {filename!r} has no data rows below the header")
    return _finish(records, "TSV", filename)


EXTRACTORS: dict[str, Callable[[str, bytes], str]] = {
    ".xlsx": extract_xlsx,
    ".xlsm": extract_xlsx,
    ".pptx": extract_pptx,
    ".odt": extract_odf,
    ".ods": extract_odf,
    ".odp": extract_odf,
    ".epub": extract_epub,
    ".html": extract_html,
    ".htm": extract_html,
    ".xhtml": extract_html,
    ".rtf": extract_rtf,
    ".tsv": extract_tsv,
}

# legacy binary Office formats: no reader without extra packages
LEGACY_OFFICE = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx"}
