"""The text of one document, made in a process of its own (ADR-077).

An agent's folder can hold a file from anywhere, also one that its browser just
brought. A PDF can keep a reader busy for ever, and a thread can't be ended from
outside; a process can. `python -m app.services.knowledge.reader NAME` reads the
file from its input and writes one JSON object: `text` and perhaps `note`, or
`error`. The formats are those of the knowledge base, read by the same code.
"""

import json
import sys

from app.services.knowledge import loader

RECOGNITION_SECONDS = 45.0  # of the 60 that the whole reading may take


def _pages(numbers: list[int]) -> str:
    named = ", ".join(map(str, numbers[:20]))
    more = f" and {len(numbers) - 20} more" if len(numbers) > 20 else ""
    return f"Page{'' if len(numbers) == 1 else 's'} {named}{more}"


def _read_pdf(filename: str, data: bytes) -> dict[str, str]:
    try:
        found = loader.pdf_pages(filename, data, RECOGNITION_SECONDS)
    except loader.NoTextLayer:
        raise loader.ExtractionError(
            f"{filename} is a scan: its pages are pictures without text, and this computer has "
            "nothing that reads text from a picture. Say that you can't read this file"
        ) from None
    out = {
        "text": "\n\n".join(
            f"[Page {n}]\n{text.strip()}" for n, text in enumerate(found.texts, 1) if text.strip()
        )
    }
    notes = []
    if found.recognised:
        notes.append(
            f"{_pages(found.recognised)}: a scan, read by text recognition. Letters and numbers "
            "can be wrong; say so when it matters"
        )
    if found.unread:
        notes.append(f"{_pages(found.unread)}: only a picture, not read. Say so")
    if notes:
        out["note"] = ". ".join(notes)
    return out


def read(filename: str, data: bytes) -> dict[str, str]:
    if filename.lower().endswith(".pdf"):
        return _read_pdf(filename, data)
    return {"text": loader.extract_text(filename, data)}


def main() -> None:
    filename = sys.argv[1]
    try:
        out = read(filename, sys.stdin.buffer.read())
    except loader.ExtractionError as exc:
        out = {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a sentence for the model, not a trace
        out = {"error": f"{filename} couldn't be read ({type(exc).__name__})"}
    sys.stdout.buffer.write(json.dumps(out).encode())


if __name__ == "__main__":
    main()
