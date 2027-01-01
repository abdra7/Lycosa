"""The Usage page's numbers, added up here and not in the app (ADR-079).

Each day is a day in the user's own time zone. The database does that part: it
knows every time zone, and Python on Windows doesn't. A cost that isn't known
stays unknown: it is never counted as nothing.
"""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import ColumnElement, DateTime, and_, case, func, literal, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import catalog, prices
from app.llm.spec import Billing
from app.models.llm import LLMUsage
from app.schemas.llm import (
    CostKind,
    UsageDay,
    UsageDayProvider,
    UsageModel,
    UsageProvider,
    UsageSummary,
    UsageTotals,
)

Days = Literal[7, 30, 90]
_DAY = "YYYY-MM-DD"
_PLANS = (Billing.PLAN_SIGN_IN, Billing.PLAN_KEY)
# Ollama passes these on to its own servers: gpt-oss:120b-cloud
_ON_OLLAMAS_SERVERS = re.compile(r"[:-]cloud$")


@dataclass
class _Sum:
    requests: int = 0
    tokens: int = 0
    estimated_tokens: int = 0
    priced_tokens: int = 0
    cost: float | None = None
    kinds: dict[CostKind, int] = field(default_factory=lambda: defaultdict(int))

    def add(self, row: Any, kind: CostKind, cost: float | None) -> None:
        self.requests += row.requests
        self.tokens += int(row.tokens)
        self.estimated_tokens += int(row.estimated)
        self.kinds[kind] += int(row.tokens)
        if cost is not None:
            self.cost = (self.cost or 0.0) + cost
            self.priced_tokens += int(row.tokens)

    @property
    def kind(self) -> CostKind:
        return max(self.kinds, key=lambda k: self.kinds[k]) if self.kinds else "unknown"

    def out(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "tokens": self.tokens,
            "estimated_tokens": self.estimated_tokens,
            "priced_tokens": self.priced_tokens,
            "cost": None if self.cost is None else round(self.cost, 8),
            "kind": self.kind,
        }


def _billing(provider: str) -> Billing | None:
    return catalog.spec(provider).billing if catalog.known(provider) else None


def name_of(provider: str) -> str:
    """Kimi (Moonshot AI) -> Kimi"""
    name = catalog.spec(provider).display_name if catalog.known(provider) else provider
    return re.sub(r"\s*\([^)]*\)", "", name).strip() or name


def _cost(row: Any) -> tuple[CostKind, float | None]:
    return where_from(
        row.provider,
        row.model,
        source=row.cost_source,
        currency=row.currency,
        billed=float(row.estimated_cost),
        listed=float(row.list_cost) if row.priced else None,
    )


def where_from(
    provider: str,
    model: str,
    *,
    source: str | None,
    currency: str | None,
    billed: float | None,
    listed: float | None,
) -> tuple[CostKind, float | None]:
    """Where the cost of a request comes from, and the cost in US dollars."""
    if source == "provider":
        return "reported", billed
    if source == "configured":
        return "own", billed if currency == "USD" else None
    billing = _billing(provider)
    if billing == Billing.LOCAL and not _ON_OLLAMAS_SERVERS.search(model):
        return "local", None
    if billing in _PLANS:
        return "plan", listed
    return ("unknown", None) if listed is None else ("list", listed)


async def _day(db: AsyncSession, time_zone: str, moment: datetime) -> date | None:
    """The day it is there, or None when the database doesn't know the time zone."""
    there = func.timezone(time_zone, literal(moment, DateTime(timezone=True)))
    try:
        async with db.begin_nested():
            return date.fromisoformat(await db.scalar(select(func.to_char(there, _DAY))) or "")
    except (DBAPIError, ValueError):
        return None


async def summarize(
    db: AsyncSession,
    *,
    days: int,
    time_zone: str,
    user_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
    all_users: bool = False,
    now: datetime | None = None,
) -> UsageSummary:
    now = now or datetime.now(UTC)
    today = await _day(db, time_zone, now)
    if today is None:
        time_zone, today = "UTC", now.astimezone(UTC).date()
    first = today - timedelta(days=days - 1)

    mine: list[ColumnElement[bool]] = []
    if not all_users:
        mine.append(LLMUsage.user_id == user_id if user_id else LLMUsage.api_key_id == api_key_id)

    # from which request on the details of migration 0025 are there
    since = await db.scalar(
        select(func.min(LLMUsage.created_at)).where(
            *mine,
            or_(
                LLMUsage.cached_tokens.is_not(None),
                LLMUsage.reasoning_tokens.is_not(None),
                LLMUsage.list_cost.is_not(None),
            ),
        )
    )
    if since is not None and since.tzinfo is None:
        since = since.replace(tzinfo=UTC)  # SQLite
    details_since = await _day(db, time_zone, since) if since is not None else None

    u = LLMUsage
    prompt, completion = func.coalesce(u.prompt_tokens, 0), func.coalesce(u.completion_tokens, 0)
    tokens = func.coalesce(u.total_tokens, prompt + completion)
    # some providers count the thinking only in the total
    beside = and_(
        u.total_tokens.is_not(None),
        u.prompt_tokens.is_not(None),
        u.total_tokens - prompt > completion,
    )
    rows = (
        select(
            func.to_char(func.timezone(time_zone, u.created_at), _DAY).label("day"),
            u.provider,
            func.coalesce(u.answered_model, u.model).label("model"),
            u.status,
            u.cost_source,
            u.currency,
            u.list_cost.is_not(None).label("priced"),
            tokens.label("tokens"),
            case((u.tokens_estimated, tokens), else_=0).label("estimated"),
            prompt.label("input"),
            case((beside, u.total_tokens - prompt), else_=completion).label("output"),
            case((u.created_at >= since, prompt), else_=0).label("input_since")
            if since is not None
            else literal(0).label("input_since"),
            func.coalesce(u.cached_tokens, 0).label("cached"),
            func.coalesce(u.reasoning_tokens, 0).label("reasoning"),
            func.coalesce(u.estimated_cost, 0).label("estimated_cost"),
            func.coalesce(u.list_cost, 0).label("list_cost"),
            case(
                (
                    and_(
                        u.status == "succeeded",
                        u.prompt_tokens.is_(None),
                        u.completion_tokens.is_(None),
                        u.total_tokens.is_(None),
                    ),
                    1,
                ),
                else_=0,
            ).label("uncounted"),
        )
        # a little more than the period, for the index; the days decide
        .where(*mine, u.created_at >= now - timedelta(days=days + 2))
        .subquery()
    )
    groups = [
        rows.c.day,
        rows.c.provider,
        rows.c.model,
        rows.c.status,
        rows.c.cost_source,
        rows.c.currency,
        rows.c.priced,
    ]
    sums = [
        func.sum(rows.c[name]).label(name)
        for name in (
            "tokens",
            "estimated",
            "input",
            "output",
            "input_since",
            "cached",
            "reasoning",
            "estimated_cost",
            "list_cost",
            "uncounted",
        )
    ]
    found = (
        await db.execute(
            select(*groups, func.count().label("requests"), *sums)
            .where(rows.c.day.between(first.isoformat(), today.isoformat()))
            .group_by(*groups)
        )
    ).all()

    total, numbers = _Sum(), defaultdict[str, int](int)
    providers: dict[str, _Sum] = defaultdict(_Sum)
    models: dict[tuple[str, str], _Sum] = defaultdict(_Sum)
    by_day: dict[str, _Sum] = defaultdict(_Sum)
    by_day_provider: dict[str, dict[str, _Sum]] = defaultdict(lambda: defaultdict(_Sum))
    billed: float | None = None
    billed_by: dict[str, float] = {}
    other_currencies: dict[str, float] = defaultdict(float)
    for row in found:
        kind, cost = _cost(row)
        for one in (
            total,
            providers[row.provider],
            models[row.provider, row.model],
            by_day[row.day],
            by_day_provider[row.day][row.provider],
        ):
            one.add(row, kind, cost)
        for name in ("input", "output", "input_since", "cached", "reasoning", "uncounted"):
            numbers[name] += int(getattr(row, name))
        numbers[row.status] += row.requests
        if kind == "reported" and cost is not None:
            billed = (billed or 0.0) + cost
            billed_by[row.provider] = billed_by.get(row.provider, 0.0) + cost
        if row.cost_source == "configured" and row.currency != "USD":
            other_currencies[row.currency or "?"] += float(row.estimated_cost)

    def most(one: tuple[Any, _Sum]) -> tuple[int, int]:
        return -one[1].tokens, -one[1].requests

    return UsageSummary(
        days=days,
        time_zone=time_zone,
        first_day=first,
        last_day=today,
        totals=UsageTotals(
            **total.out(),
            failed=numbers["failed"],
            stopped=numbers["stopped"],
            uncounted=numbers["uncounted"],
            input=numbers["input"],
            output=numbers["output"],
            input_since=numbers["input_since"],
            cached=numbers["cached"],
            reasoning=numbers["reasoning"],
            billed=None if billed is None else round(billed, 8),
            billed_by=[name_of(p) for p in sorted(billed_by, key=lambda p: -billed_by[p])],
        ),
        providers=[
            UsageProvider(provider=p, name=name_of(p), **s.out())
            for p, s in sorted(providers.items(), key=most)
        ],
        models=[
            UsageModel(provider=p, name=name_of(p), model=m, **s.out())
            for (p, m), s in sorted(models.items(), key=most)
        ],
        by_day=[
            UsageDay(
                day=day,
                **by_day[day.isoformat()].out(),
                providers=[
                    UsageDayProvider(provider=p, tokens=s.tokens, cost=s.out()["cost"])
                    for p, s in sorted(by_day_provider[day.isoformat()].items(), key=most)
                ],
            )
            for day in (first + timedelta(days=n) for n in range(days))
        ],
        sources=dict(total.kinds),
        other_currencies={c: round(v, 8) for c, v in other_currencies.items()},
        details_since=details_since,
        prices_checked=prices.price_list().checked,
    )
