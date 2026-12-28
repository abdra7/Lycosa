"""Pages of a PDF that are only pictures, read by the text recognition of Windows.

Windows has it built in, offline, for each language with that part installed, so
Lycosa brings no model for it: two small packages reach it and draw the page
(ADR-077). Another system has none here, and `read` says so with None.
"""

import contextlib
import re
import sys
import time
from collections.abc import Iterator, Sequence
from typing import Any

PAGE_DPI = 300
MAX_ENGINES = 3  # each reads every page once

_WORD = re.compile(r"[^\W\d_]{3,}")


def _engines() -> list[Any]:
    """One for each script: first the user's own language."""
    if sys.platform != "win32":
        return []
    try:
        from winrt.runtime import ApartmentType, init_apartment
        from winrt.windows.media.ocr import OcrEngine
    except ImportError:
        return []
    with contextlib.suppress(OSError):  # this thread has one already
        init_apartment(ApartmentType.MULTI_THREADED)
    found: dict[str, Any] = {}
    with contextlib.suppress(OSError):
        own = OcrEngine.try_create_from_user_profile_languages()
        others = (
            OcrEngine.try_create_from_language(language)
            for language in OcrEngine.available_recognizer_languages
        )
        for engine in (own, *others):
            if engine is not None and len(found) < MAX_ENGINES:
                found.setdefault(engine.recognizer_language.script, engine)
    return list(found.values())


def pictures(
    data: bytes, pages: Sequence[int], *, most: int
) -> Iterator[tuple[int, bytes, int, int]]:
    """(page, its pixels in BGRA, width, height), no side longer than `most`."""
    import pypdfium2

    try:
        document = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError:
        return
    try:
        for index in pages:
            with contextlib.suppress(pypdfium2.PdfiumError):  # it stays among the unread
                page = document[index]
                longest = max(page.get_size())
                scale = min(PAGE_DPI / 72, (most - 1) / longest)
                bitmap = page.render(scale=scale, prefer_bgrx=True)
                yield index, bytes(bitmap.buffer), bitmap.width, bitmap.height
    finally:
        document.close()


def best_of(texts: Sequence[str]) -> str:
    """The text of the language that found the most words. One that can't read a
    page gives a few single letters, not nothing."""
    return max(texts, key=lambda text: sum(len(word) for word in _WORD.findall(text)))


def _recognise(engine: Any, pixels: bytes, width: int, height: int) -> str:
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap

    bitmap = SoftwareBitmap.create_copy_from_buffer(
        pixels, BitmapPixelFormat.BGRA8, width, height, BitmapAlphaMode.IGNORE
    )
    return "\n".join(line.text for line in engine.recognize_async(bitmap).get().lines)


def read(data: bytes, pages: Sequence[int], seconds: float | None = None) -> dict[int, str] | None:
    """The text of these pages (counted from 0), as far as `seconds` allow. None:
    nothing on this computer can read a picture."""
    engines = _engines()
    if not engines:
        return None
    from winrt.windows.media.ocr import OcrEngine

    ends = time.monotonic() + seconds if seconds is not None else None
    found: dict[int, str] = {}
    for index, pixels, width, height in pictures(data, pages, most=OcrEngine.max_image_dimension):
        with contextlib.suppress(OSError):  # as WinRT's errors come: the page stays unread
            found[index] = best_of([_recognise(e, pixels, width, height) for e in engines])
        if ends is not None and time.monotonic() > ends:
            break
    return found
