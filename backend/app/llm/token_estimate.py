"""Token counts for a local program that gives none (Sprint 18, phase 4).

Every model cuts text its own way, and the tables that say how are large files
Lycosa would have to download. This is an estimate from the letters instead:
how many tokens each script usually needs, taken from the mean of four real
tokenizers (Llama 3, Qwen 2.5, Gemma 3, DeepSeek V3) over 27 languages, code and
data. On other texts than those it is about 11% off on average; "four characters
are one token" is 22% off, and far worse outside English. How it was measured:
ADR-066.

Rules: only for a model on the user's own computers, never for a cloud account.
A count the program did give is always kept. What is estimated is marked, and
never becomes a cost.
"""

import json
import math
import re
from collections.abc import Callable, Iterable

from app.llm.types import LLMRequest, LLMResponse, Role, ToolCall, Usage

# letters of the Latin alphabet, with their accents
_LATIN = re.compile(
    "[A-Za-z\u00aa\u00b5\u00ba\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f\u1e00-\u1eff]+"
)
_ACCENTED = re.compile("[\u00c0-\u024f\u1e00-\u1eff]")
_ACCENT = 0.5
# A word, and each letter after its third. The models' tables are full of whole
# English words (and code is written with them); other languages are cut finer.
_ENGLISH, _OTHER_LATIN = (1.0, 0.1), (0.55, 0.38)
_COMMON = frozenset("the and of to is in a that for it you this with are be on or not".split())
_COMMON_SHARE, _CODE_SIGNS = 0.12, 0.06  # of the words, of the characters

# tokens for one character of a script
_SCRIPTS: tuple[tuple[re.Pattern[str], float], ...] = tuple(
    (re.compile(f"[{ranges}]"), rate)
    for ranges, rate in (
        ("\u0600-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefe", 0.46),  # Arabic, Persian, Urdu
        ("\u0400-\u052f", 0.34),  # Cyrillic
        ("\u0370-\u03ff\u1f00-\u1fff", 0.58),  # Greek
        ("\u0531-\u058f\u10a0-\u10ff", 0.95),  # Armenian, Georgian
        ("\u0590-\u05ff\ufb1d-\ufb4f", 0.63),  # Hebrew
        ("\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff", 0.72),  # Chinese characters
        ("\u3040-\u30ff", 0.62),  # Japanese kana
        ("\u1100-\u11ff\uac00-\ud7af", 0.8),  # Korean
        ("\u0900-\u0dff", 0.68),  # the scripts of India
        ("\u0e00-\u0fff", 0.43),  # Thai, Lao
    )
)
_DIGIT = re.compile(r"\d")
_DIGIT_RATE = 0.85
# a new line or a run of spaces; one space belongs to the word after it
_GAP = re.compile(r"\s*\n\s*|\s{2,}")
_GAP_RATE = 1.0
_ASCII_SIGN = re.compile(r"[!-/:-@\[-`{-~]")
_SIGN_RATE = 0.5
_ELSE_RATE = 1.5  # emoji, symbols and every other script

_PER_MESSAGE = 4  # the marks around each message that say who speaks


def estimate_tokens(text: str) -> int:
    """About how many tokens a model makes of this text. 0 only for no text."""
    if not text:
        return 0
    words = _LATIN.findall(text)
    english = sum(w.lower() in _COMMON for w in words) >= _COMMON_SHARE * len(words)
    code = len(_ASCII_SIGN.findall(text)) >= _CODE_SIGNS * len(text)
    word, longer = _ENGLISH if english or code else _OTHER_LATIN
    tokens = word * len(words) + longer * sum(max(0, len(w) - 3) for w in words)
    tokens += _ACCENT * len(_ACCENTED.findall(text))
    known = sum(map(len, words))
    for script, rate in (*_SCRIPTS, (_DIGIT, _DIGIT_RATE), (_ASCII_SIGN, _SIGN_RATE)):
        found = len(script.findall(text))
        known += found
        tokens += rate * found
    tokens += _GAP_RATE * len(_GAP.findall(text))
    blank = sum(map(len, re.findall(r"\s+", text)))
    tokens += _ELSE_RATE * max(0, len(text) - known - blank)
    return max(1, math.ceil(tokens))


def _calls(calls: Iterable[ToolCall]) -> str:
    return "\n".join(f"{c.name} {json.dumps(c.arguments, ensure_ascii=False)}" for c in calls)


def of_request(request: LLMRequest) -> int | None:
    """What a request sends; None with a picture in it, which can't be guessed."""
    if request.uses_vision():
        return None
    texts = [request.system_text()] if request.system_text() else []
    texts += [
        "\n".join((m.text(), _calls(m.tool_calls)))
        for m in request.messages
        if m.role != Role.SYSTEM
    ]
    total = sum(estimate_tokens(t.strip()) + _PER_MESSAGE for t in texts)
    return total + of_tools(request)


def of_tools(request: LLMRequest) -> int:
    if not request.tools:
        return 0
    return estimate_tokens(json.dumps([t.model_dump() for t in request.tools], ensure_ascii=False))


def of_answer(*texts: str | None, calls: Iterable[ToolCall] = ()) -> int:
    return estimate_tokens("\n".join(filter(None, (*texts, _calls(calls)))))


def fill(usage: Usage, prompt: Callable[[], int | None], completion: Callable[[], int]) -> Usage:
    """The program's own counts, with only the missing ones estimated. A server
    that counts nothing may say 0 instead of leaving a count out."""
    known_prompt = usage.prompt_tokens or None  # a prompt is never empty
    known_answer = usage.completion_tokens
    known_total = usage.total_tokens or None
    if known_answer == 0 and completion() > 0:
        known_answer = None
    if known_prompt is not None and known_answer is not None:
        return usage.model_copy(update={"total_tokens": known_total or known_prompt + known_answer})
    # a total and one part give the other part, exactly
    if known_total is not None:
        if known_prompt is not None and known_total >= known_prompt:
            known_answer = known_total - known_prompt
        elif known_answer is not None and known_total >= known_answer:
            known_prompt = known_total - known_answer
        return usage.model_copy(
            update={
                "prompt_tokens": known_prompt,
                "completion_tokens": known_answer,
                "total_tokens": known_total,
            }
        )
    guessed_prompt = known_prompt if known_prompt is not None else prompt()
    guessed_answer = known_answer if known_answer is not None else completion()
    return usage.model_copy(
        update={
            "prompt_tokens": guessed_prompt,
            "completion_tokens": guessed_answer,
            "total_tokens": None if guessed_prompt is None else guessed_prompt + guessed_answer,
            "estimated": True,
        }
    )


def for_response(request: LLMRequest, response: LLMResponse) -> Usage:
    return fill(
        response.usage,
        lambda: of_request(request),
        lambda: of_answer(response.reasoning, response.content, calls=response.tool_calls),
    )


def for_text(usage: Usage, prompt: str, answer: str) -> Usage:
    """A task run by a computer's own program: one prompt, one answer."""
    return fill(usage, lambda: estimate_tokens(prompt) + _PER_MESSAGE, lambda: of_answer(answer))
