"""Text files as they really are: any size, and in the encodings that Windows
writes. The tools (tools.py) read, search and edit through this module, so all
three agree on what a line is and which letters a file holds.
"""

import codecs
import hashlib
import json
import sys
import time
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO

HEAD = 64 * 1024  # enough to tell text from something else
BLOCK = 4 * 1024 * 1024
MAX_LINE = 64 * 1024 * 1024


@dataclass(frozen=True)
class Encoding:
    name: str
    codec: str
    mark: bytes = b""

    @property
    def width(self) -> int:
        return 2 if self.codec.startswith("utf-16") else 1


UTF8 = Encoding("UTF-8", "utf-8")
WINDOWS = Encoding("Windows-1252", "cp1252")
_MARKED = (
    Encoding("UTF-8 with a mark", "utf-8", codecs.BOM_UTF8),
    Encoding("UTF-16", "utf-16-le", codecs.BOM_UTF16_LE),
    Encoding("UTF-16", "utf-16-be", codecs.BOM_UTF16_BE),
)


def encoding_of(head: bytes) -> Encoding | None:
    """What the first bytes of a file say; None when it isn't text. `UTF8` here
    also stands for text without a mark that turns out to be Windows-1252."""
    for encoding in _MARKED:
        if head.startswith(encoding.mark):
            return encoding
    return None if b"\0" in head or head.startswith(b"%PDF-") else UTF8


def decode(data: bytes) -> tuple[str, Encoding] | None:
    """A whole file, so that `encode` gives back exactly these bytes."""
    encoding = encoding_of(data[:HEAD])
    for candidate in (encoding, WINDOWS) if encoding is UTF8 else (encoding,):
        if candidate is None:
            continue
        try:
            return data[len(candidate.mark) :].decode(candidate.codec), candidate
        except UnicodeDecodeError:
            continue
    return None


def encode(text: str, encoding: Encoding) -> bytes:
    return encoding.mark + text.encode(encoding.codec)


# --- searching --------------------------------------------------------------------


class LineTooLong(Exception):
    pass


@dataclass
class Guessed:
    """Whether a part of the file wasn't UTF-8 and was read as Windows-1252."""

    windows: bool = False


def _lenient(data: bytes, guessed: Guessed) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        guessed.windows = True
    out = []
    for line in data.split(b"\n"):  # one odd line doesn't spoil the others
        try:
            out.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            out.append(line.decode("cp1252", "replace"))
    return "\n".join(out)


def _pieces(file: BinaryIO, encoding: Encoding, head: bytes) -> Iterator[bytes]:
    """The bytes behind the mark. A file that ended within `head` isn't read again:
    a block for each small file costs Windows more time than the file itself."""
    if len(head) < HEAD:
        yield head[len(encoding.mark) :]
        return
    file.seek(len(encoding.mark))
    while data := file.read(BLOCK):
        yield data


def blocks(file: BinaryIO, encoding: Encoding, guessed: Guessed, head: bytes) -> Iterator[str]:
    """The text in parts of whole lines, so a file of any size can be searched.
    `head`: the first `HEAD` bytes, already read."""
    if encoding.width == 2:
        decoder = codecs.getincrementaldecoder(encoding.codec)("replace")
        rest = ""
        for data in _pieces(file, encoding, head):
            rest += decoder.decode(data)
            cut = rest.rfind("\n") + 1
            if cut:
                yield rest[:cut]
                rest = rest[cut:]
            elif len(rest) > MAX_LINE:
                raise LineTooLong
        rest += decoder.decode(b"", True)
        if rest:
            yield rest
        return
    left = b""
    for data in _pieces(file, encoding, head):
        left += data
        cut = left.rfind(b"\n") + 1
        if cut:
            yield _lenient(left[:cut], guessed)
            left = left[cut:]
        elif len(left) > MAX_LINE:
            raise LineTooLong
    if left:
        yield _lenient(left, guessed)


def lines_of(block: str) -> list[str]:
    """The lines of a part, without their ends."""
    lines = block.split("\n")
    if lines and not lines[-1]:
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


# --- reading a part ---------------------------------------------------------------


class OutOfRange(Exception):
    pass


def _units(data: bytes, encoding: Encoding) -> bytes | array:
    if encoding.width == 1:
        return data
    units = array("H")
    units.frombytes(data[: len(data) // 2 * 2])
    if (sys.byteorder == "little") != (encoding.codec == "utf-16-le"):
        units.byteswap()
    return units


@dataclass
class _Scan:
    """One pass over the file: where a line or a byte is, and how much there is."""

    start: int | None = None  # the byte where the part begins
    first_line: int | None = None
    total_lines: int | None = None
    sha256: str | None = None


def _scan(
    file: BinaryIO, encoding: Encoding, start_line: int | None, offset: int, deadline: float
) -> _Scan:
    out = _Scan()
    digest = hashlib.sha256()
    width = encoding.width
    if start_line is None:
        out.start = offset
    elif start_line == 1:
        out.start, out.first_line = len(encoding.mark), 1
    ends = position = 0  # line ends so far, bytes so far
    last: int | None = None
    file.seek(0)
    while data := file.read(BLOCK):
        digest.update(data)
        units = _units(data, encoding)
        here = units.count(10)
        if out.first_line is None:
            if start_line is None:
                if offset < position + len(data):
                    out.first_line = ends + units[: (offset - position) // width].count(10) + 1
            elif ends + here >= start_line - 1:
                at = -1
                for _ in range(start_line - 1 - ends):
                    at = units.index(10, at + 1)
                out.start, out.first_line = position + (at + 1) * width, start_line
        ends += here
        position += len(data)
        last = units[-1] if len(units) else last
        if time.monotonic() > deadline:
            if out.start is None:
                raise OutOfRange("the file is too big to look for this line; use offset instead")
            return out
    out.sha256 = digest.hexdigest()
    out.total_lines = ends + (1 if position > len(encoding.mark) and last != 10 else 0)
    beyond = out.start is None or start_line and start_line > out.total_lines
    if start_line is not None and start_line > 1 and beyond:
        count = f"{out.total_lines} line{'' if out.total_lines == 1 else 's'}"
        raise OutOfRange(f"the file has {count}; line {start_line} is behind its end")
    return out


def _one_letter(data: bytes) -> bool:
    try:
        return len(data.decode("utf-8")) == 1
    except UnicodeDecodeError:
        return False


def _decode_part(
    data: bytes, encoding: Encoding, before: bytes, ends: bool
) -> tuple[str, int, int, Encoding]:
    """Text, where it begins in `data`, how many bytes it takes, its encoding.
    A letter that `data` cuts in two is left out at both sides; `before` are the
    three bytes in front of it."""
    skip = 0
    if encoding.width == 2:
        high = 1 if encoding.codec == "utf-16-le" else 0
        if before and len(data) > 1 and 0xDC <= data[high] <= 0xDF:
            skip = 2  # the second half of a letter
        decoder = codecs.getincrementaldecoder(encoding.codec)("replace")
    else:
        while skip < min(3, len(data)) and data[skip] & 0xC0 == 0x80:
            skip += 1
        if not any(_one_letter(before[-n:] + data[:skip]) for n in (1, 2, 3) if before[-n:]):
            skip = 0
        decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        text = decoder.decode(data[skip:], ends)
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace"), 0, len(data), WINDOWS
    return text, skip, len(text.encode(encoding.codec, "surrogatepass")), encoding


def shown_size(text: str) -> int:
    """How many characters of the model's answer a text takes."""
    return len(json.dumps(text, ensure_ascii=False))


def _fitting(text: str, room: int) -> str:
    if shown_size(text) <= room:
        return text
    low, high = 1, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if shown_size(text[:middle]) <= room:
            low = middle
        else:
            high = middle - 1
    return text[:low]


def read_part(
    file: BinaryIO,
    size: int,
    encoding: Encoding,
    *,
    start_line: int | None,
    lines: int | None,
    offset: int | None,
    max_bytes: int | None,
    room: int,
    seconds: float,
) -> tuple[dict[str, Any], bool]:
    """A part of the file that fits into `room` characters, which lines it holds,
    how many there are, and where to go on. The second value: whether more follows."""
    by_line = offset is None
    begin = max(offset or 0, len(encoding.mark))
    begin += (begin % encoding.width) if begin < size else 0
    if by_line and start_line is None:
        start_line = 1
    scan = _scan(file, encoding, start_line if by_line else None, begin, time.monotonic() + seconds)
    start = scan.start or 0
    window = min(max_bytes or room * 4, room * 4)
    used = encoding
    text, skip, took = "", 0, 0
    for want in (window, max(window, 8)):  # a few bytes can be less than one letter
        back = min(3, max(0, start - len(encoding.mark)))
        file.seek(start - back)
        before, data = file.read(back), file.read(want)
        text, skip, took, used = _decode_part(data, encoding, before, start + len(data) >= size)
        if text or not data:
            break
    whole = text
    if lines is not None:
        at = -1
        for _ in range(lines):
            at = text.find("\n", at + 1)
            if at < 0:
                break
        text = text if at < 0 else text[: at + 1]
    cut_lines = len(text) < len(whole)
    text = _fitting(text, room)
    ended = start + skip + took >= size and len(text) == len(whole)
    if not ended and not (cut_lines and text.endswith("\n")):
        # stop at the end of a line, unless the caller asked for these bytes
        if (max_bytes is None or len(text) < len(whole)) and "\n" in text:
            text = text[: text.rindex("\n") + 1]
    end = start + skip + len(text.encode(used.codec, "replace"))
    if len(text) == len(whole):
        end = start + skip + took
    out: dict[str, Any] = {}
    last_line = None
    if text and scan.first_line is not None:
        last_line = scan.first_line + text.count("\n") - text.endswith("\n")
        out.update(first_line=scan.first_line, last_line=last_line)
    if scan.total_lines is not None:
        out["total_lines"] = scan.total_lines
    more = end < size and bool(text)
    if more:
        at_line = last_line is not None and text.endswith("\n")
        out["next"] = {"start_line": last_line + 1} if at_line else {"offset": end}
    if used is not UTF8:
        out["encoding"] = used.name
    out["size"] = size
    if scan.sha256 is not None:
        out["sha256"] = scan.sha256
    out["content"] = text
    return out, more
