"""What one answer used and cost, for the line below it (ADR-088).

The same words as the Usage page (ADR-079): a cost that isn't known is unknown, and never
nothing. A public price is said as one: it is no bill.
"""

from typing import Any

from app.llm import prices
from app.llm.types import Usage
from app.llm.usage import pricing_table
from app.llm.usage_summary import where_from


def of_answer(
    provider: str, model: str, usage: Usage | None, cost: float | None, source: str | None
) -> dict[str, Any]:
    usage = usage or Usage()
    kind, dollars = where_from(
        provider,
        model,
        source=source,
        currency="USD" if source == "provider" else pricing_table()["currency"],
        billed=cost,
        listed=prices.cost(provider, model, usage),
    )
    asked, answered = usage.prompt_tokens, usage.completion_tokens
    if usage.total_tokens is not None and asked is not None:
        # some providers count the thinking only in the total
        answered = max(answered or 0, usage.total_tokens - asked)
    return {
        "model": usage.answered_model or model,
        "prompt_tokens": asked,
        "completion_tokens": answered,
        "estimated": usage.estimated,
        "kind": kind,
        "cost": dollars,
    }


def held(usage: Usage) -> int | None:
    """How full the model's memory was with its last answer: what it was asked with, and what it
    wrote. Each call sends the whole conversation, so the last one says it alone."""
    if usage.prompt_tokens is None:
        return None
    return max(usage.prompt_tokens + (usage.completion_tokens or 0), usage.total_tokens or 0)


def together(before: dict[str, Any] | None, now: dict[str, Any]) -> dict[str, Any]:
    """An agent asks its model several times for one answer. What one step doesn't say isn't
    known of the sum either."""
    if not before:
        return now

    def added(name: str) -> Any:
        a, b = before[name], now[name]
        return None if a is None or b is None else a + b

    unknown = "unknown" in (before["kind"], now["kind"])
    return {
        "model": now["model"],
        "prompt_tokens": added("prompt_tokens"),
        "completion_tokens": added("completion_tokens"),
        "estimated": before["estimated"] or now["estimated"],
        "kind": "unknown" if unknown else now["kind"],
        "cost": None if unknown else added("cost"),
    }
