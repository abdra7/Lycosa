"""The Usage page's numbers (ADR-079): each sum equals the rows of the database,
each day is a day where the user lives, and an unknown cost is never nothing. The
same tests run on SQLite and on a real PostgreSQL."""

import asyncio
import os
import random
import subprocess
import sys
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.llm import usage_summary
from app.models import LLMUsage, Role, User
from tests.postgres_helpers import new_database, postgres_server  # noqa: F401
from tests.test_llm_routing_chat_api import tokens  # noqa: F401

NOW = datetime(2026, 12, 29, 14, 30, tzinfo=UTC)
RIYADH, NEW_YORK = "Asia/Riyadh", "America/New_York"


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def db(request, db_session):
    if request.param == "sqlite":
        yield db_session
        return
    url = await new_database(request.getfixturevalue("postgres_server"))
    engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest_asyncio.fixture
async def me(db) -> uuid.UUID:
    return await someone(db, "me@test.local")


async def someone(db, email) -> uuid.UUID:
    role = await db.scalar(select(Role)) or Role(name="operator")
    user = User(email=email, password_hash="x", role=role, is_active=True)
    db.add(user)
    await db.commit()
    return user.id


def used(user, provider="gemini", model="gemini-3.1-flash-lite", at=NOW, **more) -> LLMUsage:
    values = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110, **more}
    return LLMUsage(
        request_id=uuid.uuid4().hex[:16],
        user_id=user,
        provider=provider,
        model=model,
        status=values.pop("status", "succeeded"),
        latency_ms=1,
        created_at=at,
        **values,
    )


async def summary(db, me, days=7, time_zone=RIYADH, now=NOW, **more):
    return await usage_summary.summarize(
        db, days=days, time_zone=time_zone, user_id=me, api_key_id=None, now=now, **more
    )


async def test_nothing_used_yet(db, me):
    page = await summary(db, me, days=30)
    assert (page.first_day, page.last_day) == (date(2026, 11, 30), date(2026, 12, 29))
    assert len(page.by_day) == 30 and not page.providers and not page.models
    assert page.totals.tokens == 0 and page.totals.requests == 0
    assert page.totals.cost is None and page.totals.billed is None
    assert page.details_since is None and page.prices_checked is not None


async def test_the_sums_equal_the_rows(db, me):
    chance = random.Random(7)
    kinds = [
        ("gemini", "gemini-3.1-flash-lite", {"list_cost": 0.25, "cached_tokens": 40}),
        ("openrouter", "a/b", {"estimated_cost": 0.5, "cost_source": "provider"}),
        ("ollama", "qwen3:8b", {"tokens_estimated": True}),
        ("groq", "nobody-knows", {}),
        ("claude_subscription", "default", {"answered_model": "claude-sonnet-5"}),
    ]
    rows = []
    for n in range(400):
        provider, model, more = kinds[n % len(kinds)]
        prompt, completion = chance.randrange(1, 90_000), chance.randrange(1, 9_000)
        counts = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        }
        if "cost_source" in more:
            more = {**more, "currency": "USD"}
        at = NOW - timedelta(minutes=chance.randrange(0, 60 * 24 * 29))
        rows.append(used(me, provider, model, at, **counts, **more))
    db.add_all(rows)
    await db.commit()

    page = await summary(db, me, days=30)
    everything = await db.scalar(select(func.sum(LLMUsage.total_tokens)))
    assert page.totals.tokens == everything == sum(r.total_tokens for r in rows)
    assert page.totals.requests == 400
    assert page.totals.input == sum(r.prompt_tokens for r in rows)
    assert page.totals.output == sum(r.completion_tokens for r in rows)
    assert page.totals.cost == pytest.approx(80 * 0.25 + 80 * 0.5)
    assert page.totals.billed == pytest.approx(80 * 0.5)
    assert page.totals.billed_by == ["OpenRouter"]
    for parts in (page.providers, page.models, page.by_day):
        assert sum(p.tokens for p in parts) == everything
        assert sum(p.requests for p in parts) == 400
        assert sum(p.cost or 0 for p in parts) == pytest.approx(page.totals.cost)
    assert sum(page.sources.values()) == everything
    assert sum(p.tokens for d in page.by_day for p in d.providers) == everything
    there = ZoneInfo(RIYADH)
    for day in page.by_day:
        of_day = [r for r in rows if r.created_at.astimezone(there).date() == day.day]
        assert day.tokens == sum(r.total_tokens for r in of_day)


async def test_a_day_is_a_day_where_the_user_lives(db, me):
    late = datetime(2026, 12, 28, 21, 30, tzinfo=UTC)  # 00:30 in Riyadh, 16:30 in New York
    db.add(used(me, at=late))
    await db.commit()

    def day_of(page):
        return [d.day for d in page.by_day if d.tokens]

    assert day_of(await summary(db, me)) == [date(2026, 12, 29)]
    assert day_of(await summary(db, me, time_zone=NEW_YORK)) == [date(2026, 12, 28)]
    # New York changed its clock on 1 November 2026: 04:30 UTC was the day before
    # until then, and still is after it
    summer = datetime(2026, 11, 1, 3, 30, tzinfo=UTC)  # 23:30 on 31 October
    winter = datetime(2026, 11, 2, 4, 30, tzinfo=UTC)  # 23:30 on 1 November
    db.add_all([used(me, at=summer), used(me, at=winter)])
    await db.commit()
    page = await summary(db, me, days=90, time_zone=NEW_YORK)
    assert day_of(page)[:2] == [date(2026, 10, 31), date(2026, 11, 1)]


async def test_the_period_starts_at_midnight_there(db, me):
    first = datetime(2026, 12, 22, 21, tzinfo=UTC)  # 23 December, 00:00 in Riyadh
    db.add_all([used(me, at=first), used(me, at=first - timedelta(seconds=1))])
    await db.commit()
    page = await summary(db, me)
    assert page.first_day == date(2026, 12, 23) and page.by_day[0].requests == 1
    assert page.totals.requests == 1
    assert (await summary(db, me, days=30)).totals.requests == 2


async def test_a_time_zone_nobody_knows_becomes_utc_and_says_so(db, me):
    db.add(used(me))
    await db.commit()
    if db.bind.dialect.name == "sqlite":
        pytest.skip("SQLite has no time zones of its own")
    page = await summary(db, me, time_zone="Mars/Olympus")
    assert page.time_zone == "UTC" and page.totals.requests == 1


async def test_only_my_own_rows_and_everyone_only_when_asked(db, me):
    other = await someone(db, "other@test.local")
    db.add_all([used(me), used(other), used(other)])
    await db.commit()
    assert (await summary(db, me)).totals.requests == 1
    assert (await summary(db, me, all_users=True)).totals.requests == 3


async def test_where_a_cost_comes_from(db, me):
    usd = {"currency": "USD"}
    db.add_all(
        [
            used(me, "openrouter", "a/b", estimated_cost=0.2, cost_source="provider", **usd),
            used(me, "openrouter", "free", estimated_cost=0, cost_source="provider", **usd),
            used(me, "openai", "own", estimated_cost=0.3, cost_source="configured", **usd),
            used(me, "openai", "eur", estimated_cost=9, cost_source="configured", currency="EUR"),
            used(me, "gemini", "g", list_cost=0.4),
            used(me, "claude_subscription", "default", answered_model="claude-x", list_cost=0.5),
            used(me, "chatgpt", "gpt-old"),
            used(me, "ollama", "qwen3:8b", tokens_estimated=True),
            used(me, "ollama", "gpt-oss:120b-cloud"),
            used(me, "groq", "g"),
        ]
    )
    await db.commit()
    page = await summary(db, me)
    kinds = {(m.provider, m.model): (m.kind, m.cost) for m in page.models}
    assert kinds == {
        ("openrouter", "a/b"): ("reported", 0.2),
        ("openrouter", "free"): ("reported", 0),  # billed, and it was nothing
        ("openai", "own"): ("own", 0.3),
        ("openai", "eur"): ("own", None),
        ("gemini", "g"): ("list", 0.4),
        ("claude_subscription", "claude-x"): ("plan", 0.5),
        ("chatgpt", "gpt-old"): ("plan", None),
        ("ollama", "qwen3:8b"): ("local", None),
        ("ollama", "gpt-oss:120b-cloud"): ("unknown", None),
        ("groq", "g"): ("unknown", None),
    }
    assert page.totals.cost == pytest.approx(1.4) and page.totals.billed == pytest.approx(0.2)
    assert page.totals.priced_tokens == 5 * 110 and page.totals.tokens == 10 * 110
    assert page.other_currencies == {"EUR": 9}
    assert page.totals.estimated_tokens == 110
    names = {p.provider: p.name for p in page.providers}
    assert names["gemini"] == "Google Gemini" and names["chatgpt"] == "ChatGPT plan"


async def test_a_model_whose_cost_is_known_for_a_part_says_so(db, me):
    db.add_all([used(me, list_cost=0.4), used(me), used(me)])
    await db.commit()
    [model] = (await summary(db, me)).models
    assert (model.cost, model.tokens, model.priced_tokens) == (0.4, 330, 110)


async def test_failed_and_stopped_requests_are_counted_apart(db, me):
    nothing = {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    db.add_all(
        [
            used(me),
            used(me, status="failed", **nothing),
            used(me, status="stopped", **nothing),
            used(me, status="stopped", **nothing),
            used(me, **nothing),
        ]
    )
    await db.commit()
    t = (await summary(db, me)).totals
    assert (t.requests, t.failed, t.stopped, t.uncounted, t.tokens) == (5, 1, 2, 1, 110)


async def test_thinking_that_only_the_total_counts_is_output(db, me):
    db.add(used(me, prompt_tokens=100, completion_tokens=10, total_tokens=150, reasoning_tokens=40))
    await db.commit()
    t = (await summary(db, me)).totals
    assert (t.input, t.output, t.reasoning, t.tokens) == (100, 50, 40, 150)


async def test_the_cache_is_a_part_of_the_input_since_it_is_counted(db, me):
    """Earlier rows don't say what came from the cache: they would make it look small."""
    begin = datetime(2026, 12, 27, 9, tzinfo=UTC)
    db.add_all(
        [
            used(me, at=begin - timedelta(days=2), prompt_tokens=5000),
            used(me, at=begin, prompt_tokens=1000, cached_tokens=800),
            used(me, at=begin + timedelta(hours=1), prompt_tokens=200),
        ]
    )
    await db.commit()
    page = await summary(db, me)
    assert page.details_since == date(2026, 12, 27)
    assert (page.totals.cached, page.totals.input_since) == (800, 1200)
    assert page.totals.input == 6200


# --- the route --------------------------------------------------------------------


async def test_the_route(client, tokens, users, db_session):  # noqa: F811
    db_session.add(used(users["operator"].id, at=datetime.now(UTC)))
    await db_session.commit()
    path, headers = "/api/v1/llm/usage/summary", tokens["operator"]
    page = await client.get(path, headers=headers, params={"days": 7, "time_zone": RIYADH})
    assert page.status_code == 200, page.text
    assert page.json()["totals"]["tokens"] == 110 and page.json()["time_zone"] == RIYADH
    assert len(page.json()["by_day"]) == 7
    assert len((await client.get(path, headers=headers)).json()["by_day"]) == 30
    # another user's rows: an administrator has to ask for them, an operator can't
    everyone = {"all_users": "true"}
    admin = await client.get(path, headers=tokens["admin"])
    assert admin.json()["totals"]["requests"] == 0
    admin = await client.get(path, headers=tokens["admin"], params=everyone)
    assert admin.json()["totals"]["requests"] == 1
    db_session.add(used(users["admin"].id, at=datetime.now(UTC)))
    await db_session.commit()
    mine = await client.get(path, headers=headers, params=everyone)
    assert mine.json()["totals"]["requests"] == 1


@pytest.mark.parametrize("params", [{"days": 8}, {"days": "x"}, {"time_zone": "a'; drop"}])
async def test_the_route_refuses_what_it_does_not_know(client, tokens, params):  # noqa: F811
    path = "/api/v1/llm/usage/summary"
    assert (await client.get(path, headers=tokens["operator"], params=params)).status_code == 422
    assert (await client.get(path)).status_code == 401


# --- the migration ----------------------------------------------------------------


async def test_an_update_keeps_every_row(postgres_server):  # noqa: F811
    """From 0.10.0 (0024) to 0025 with rows in it, and back."""
    url = await new_database(postgres_server)

    def alembic(*args):
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=Path(__file__).parents[1],
            env={**os.environ, "DATABASE_URL": url},
            capture_output=True,
            text=True,
            check=False,
        )

    async def migrate(*args):
        done = await asyncio.to_thread(alembic, *args)
        assert done.returncode == 0, done.stderr

    await migrate("upgrade", "0024")
    engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO llm_usage (id, request_id, provider, model, status, attempts,"
                " fallback_index, stream, prompt_tokens, completion_tokens, total_tokens,"
                " latency_ms, estimated_cost, cost_source, currency) VALUES (gen_random_uuid(),"
                " 'r', 'openrouter', 'm', 'succeeded', 1, 0, false, 10, 5, 15, 7, 0.5,"
                " 'provider', 'USD')"
            )
        )
    await migrate("upgrade", "head")
    async with engine.connect() as connection:
        [row] = (await connection.execute(text("SELECT * FROM llm_usage"))).mappings().all()
    assert (row["total_tokens"], float(row["estimated_cost"])) == (15, 0.5)
    for new in ("cached_tokens", "reasoning_tokens", "answered_model", "list_cost"):
        assert row[new] is None
    await engine.dispose()  # its connection remembers the columns
    await migrate("downgrade", "0024")
    async with engine.connect() as connection:
        [row] = (await connection.execute(text("SELECT * FROM llm_usage"))).mappings().all()
    assert row["total_tokens"] == 15 and "list_cost" not in row
    await engine.dispose()
