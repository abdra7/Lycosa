"""What tokens cost at a provider's public price (ADR-079).

For the Usage page only, and never a bill: it is kept apart from a cost that the
provider reported, and no limit of an agent counts it. The prices are in
config/llm_prices.yml. A model that isn't there has no price, and nobody guesses one.
"""

import logging
import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.llm.types import Usage

logger = logging.getLogger("lycosa.llm")

_FILE = Path(__file__).parents[2] / "config" / "llm_prices.yml"
_DATED = re.compile(r"-(\d{8}|\d{4}-\d{2}-\d{2})$")
_VARIANT = re.compile(r"\[[^\]]*\]$")  # Claude Code: claude-sonnet-5[1m]


@dataclass(frozen=True)
class Prices:
    input: float
    output: float
    cached: float
    cache_write: float


@dataclass(frozen=True)
class ModelPrices:
    base: Prices
    above: tuple[tuple[int, Prices], ...] = ()
    later: tuple[tuple[date, Prices], ...] = ()
    peak: tuple[float, tuple[tuple[int, int], ...], tuple[int, int]] | None = None

    def at(self, moment: datetime, input_tokens: int) -> tuple[Prices, float]:
        """The prices for a request, and what to multiply them with."""
        prices = self.base
        for day, changed in self.later:
            if moment.date() >= day:
                prices = changed
        for limit, longer in self.above:
            if input_tokens > limit:
                prices = longer
        if self.peak is None:
            return prices, 1.0
        times, hours, (first, last) = self.peak
        busy = first <= moment.isoweekday() <= last and any(
            start <= moment.hour < end for start, end in hours
        )
        return prices, times if busy else 1.0


def _prices(entry: dict[str, Any]) -> Prices:
    given = float(entry["input"])
    found = Prices(
        input=given,
        output=float(entry["output"]),
        cached=float(entry.get("cached", given)),
        cache_write=float(entry.get("cache_write", given)),
    )
    for value in (found.input, found.output, found.cached, found.cache_write):
        if not math.isfinite(value) or value < 0:
            raise ValueError("a price is a number from 0 up")
    return found


def _model(entry: dict[str, Any]) -> ModelPrices:
    peak = entry.get("peak")
    return ModelPrices(
        base=_prices(entry),
        above=tuple(sorted((int(n), _prices(p)) for n, p in (entry.get("above") or {}).items())),
        later=tuple(sorted((day, _prices(p)) for day, p in (entry.get("later") or {}).items())),
        peak=(
            (
                float(peak["times"]),
                tuple((int(a), int(b)) for a, b in peak["hours"]),
                (int(peak["days"][0]), int(peak["days"][1])),
            )
            if peak
            else None
        ),
    )


@dataclass(frozen=True)
class PriceList:
    checked: date | None
    models: dict[tuple[str, str], ModelPrices]
    same_as: dict[str, str]


@lru_cache
def price_list() -> PriceList:
    try:
        data = yaml.safe_load(_FILE.read_text(encoding="utf-8"))
        return PriceList(
            checked=data["checked"],
            models={
                (provider, str(model).lower()): _model(entry)
                for provider, listed in data["providers"].items()
                for model, entry in listed["models"].items()
            },
            same_as=dict(data.get("same_as") or {}),
        )
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError, AttributeError):
        logger.exception("the list of public prices can't be read; costs stay unknown")
        return PriceList(checked=None, models={}, same_as={})


def find(provider: str, model: str) -> ModelPrices | None:
    listed = price_list()
    provider = listed.same_as.get(provider, provider)
    name = _VARIANT.sub("", model.strip().lower().removeprefix("models/"))
    return listed.models.get((provider, name)) or listed.models.get(
        (provider, _DATED.sub("", name))
    )


def cost(provider: str, model: str, usage: Usage, moment: datetime | None = None) -> float | None:
    """US dollars at the public price, or None when it isn't known."""
    if usage.list_cost is not None:
        return usage.list_cost  # the provider's own program worked it out
    if usage.estimated or usage.prompt_tokens is None:
        return None  # a guess never becomes a cost (ADR-066)
    # some providers count the thinking only in the total
    output = (
        max(usage.completion_tokens or 0, usage.total_tokens - usage.prompt_tokens)
        if usage.total_tokens is not None
        else usage.completion_tokens
    )
    known = find(provider, usage.answered_model or model)
    if known is None or output is None:
        return None
    prices, times = known.at(moment or datetime.now(UTC), usage.prompt_tokens)
    cached = min(usage.cached_tokens or 0, usage.prompt_tokens)
    written = min(usage.cache_write_tokens or 0, usage.prompt_tokens - cached)
    total = (
        (usage.prompt_tokens - cached - written) * prices.input
        + cached * prices.cached
        + written * prices.cache_write
        + output * prices.output
    )
    return round(total * times / 1_000_000, 8)
