"""Who answers in a group of bots, and in which order (ADR-087).

Counted, not guessed: no model is asked, and the same message always gives the same
bots. Pure functions, without the database.
"""

import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.services.knowledge.embedder import keywords

BotId = uuid.UUID
RoutingMode = Literal["fitting", "everyone", "mentions"]
# why it is a bot's turn: the user named it, its words stand in the message, its place in
# the order, everybody answers, it sums up, or another bot asked it
Why = Literal["named", "fits", "order", "everyone", "sums_up", "asked"]
FITTING = 2  # this many answer without a name, and then the one that sums up

# "me@example.com" names nobody. Other scripts write words onto each other: "و@Bot"
_AT = r"(?<![A-Za-z0-9._%+-])@"
_LIST_MARK = re.compile(r"^[\s>*_#-]*(?=@)")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class Member:
    id: BotId
    name: str
    words: tuple[str, ...] = ()
    sums_up: bool = False
    stopped: bool = False


@dataclass(frozen=True)
class Turn:
    bot: BotId
    why: Why


@dataclass(frozen=True)
class Choice:
    turns: tuple[Turn, ...]
    # switched off: they would have answered
    left_out: tuple[BotId, ...] = ()


def _pattern(name: str) -> str:
    return r"\s+".join(re.escape(part) for part in name.split())


def _plain(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def named(text: str, members: Sequence[Member]) -> list[BotId]:
    """The bots after an @, each once, in the order of the text. The longest name wins:
    "@Research Bot" isn't the bot "Research"."""
    known = {" ".join(_plain(m.name).split()).casefold(): m.id for m in members if m.name.strip()}
    if not known:
        return []
    longest = sorted((_plain(m.name) for m in members if m.name.strip()), key=len, reverse=True)
    names = "|".join(_pattern(name) for name in longest)
    found = re.findall(rf"{_AT}({names})(?!\w)", _plain(text), re.IGNORECASE)
    ids = [known.get(" ".join(name.split()).casefold()) for name in found]
    return list(dict.fromkeys(i for i in ids if i is not None))


def asked_by(answer: str, author: BotId, members: Sequence[Member]) -> list[BotId]:
    """The bots an answer hands over to: a line that begins with their name. A name inside
    a sentence is only a name, and code is no request."""
    asked: list[BotId] = []
    code = False
    for line in answer.splitlines():
        if _FENCE.match(line):
            code = not code
            continue
        if code or not (rest := _LIST_MARK.sub("", line)).startswith("@"):
            continue
        first = named(rest, members)[:1]
        if first and re.match(rf"@{_pattern(_name(first[0], members))}(?!\w)", _plain(rest), re.I):
            asked += first
    return [i for i in dict.fromkeys(asked) if i != author]


def _name(bot: BotId, members: Sequence[Member]) -> str:
    return next(_plain(m.name) for m in members if m.id == bot)


def matches(text: str, words: Sequence[str]) -> int:
    """How many of a bot's words stand in the message. Compared as Knowledge compares them:
    without accents, the plural -s or the Arabic article."""
    said = keywords(text)
    count = 0
    for word in words:
        wanted = keywords(word)
        size = len(wanted)
        if size and any(said[i : i + size] == wanted for i in range(len(said) - size + 1)):
            count += 1
    return count


def _fitting(text: str, members: Sequence[Member]) -> list[Turn]:
    points = {m.id: matches(text, m.words) for m in members}
    # the one that sums up speaks at the end. It is one of the two only when its own words
    # stand in the message, or when there aren't two others
    others = [m for m in members if not m.sums_up or points[m.id]]
    if len([m for m in members if not m.sums_up]) < FITTING:
        others = list(members)
    if any(points[m.id] for m in others):
        others = [m for m in others if points[m.id]]
        why: Why = "fits"
    else:
        why = "order"
    place = {m.id: n for n, m in enumerate(members)}
    best = sorted(others, key=lambda m: (-points[m.id], place[m.id]))[:FITTING]
    turns = [Turn(m.id, why) for m in sorted(best, key=lambda m: (m.sums_up, place[m.id]))]
    if len(turns) == FITTING:
        turns += [Turn(m.id, "sums_up") for m in members if m.sums_up and m not in best]
    return turns


def _turns(text: str, members: Sequence[Member], mode: RoutingMode) -> list[Turn]:
    if by_name := named(text, members):
        return [Turn(i, "named") for i in by_name]
    if mode == "mentions":
        return []
    if mode == "everyone":
        last = [Turn(m.id, "sums_up") for m in members if m.sums_up]
        return [Turn(m.id, "everyone") for m in members if not m.sums_up] + last
    return _fitting(text, members)


def who_answers(text: str, members: Sequence[Member], mode: RoutingMode) -> Choice:
    """The turns for one message. A bot that is switched off is left out: named, nobody takes
    its place; without a name, the next one that fits does."""
    off = {m.id for m in members if m.stopped}
    all_of_them = _turns(text, members, mode)
    left_out = tuple(t.bot for t in all_of_them if t.bot in off)
    if named(text, members):
        return Choice(tuple(t for t in all_of_them if t.bot not in off), left_out)
    return Choice(tuple(_turns(text, [m for m in members if not m.stopped], mode)), left_out)


def after_asking(
    waiting: Sequence[Turn], asked: Sequence[BotId], stopped: Sequence[BotId] = ()
) -> list[Turn]:
    """The turns after an answer that asked other bots: these come next, each once."""
    first = [Turn(i, "asked") for i in asked if i not in stopped]
    taken = {t.bot for t in first}
    return [*first, *(t for t in waiting if t.bot not in taken)]
