from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Any

import asyncpg
from sqlalchemy import Dialect, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings


class DatabaseUnavailableError(ConnectionError):
    """No connection to the database: it is off, starting, or full."""


def make_engine(url: str) -> AsyncEngine:
    engine = create_async_engine(url, pool_pre_ping=True)

    @event.listens_for(engine.sync_engine, "do_connect")
    def _connect(dialect: Dialect, record: Any, args: Any, options: Any) -> Any:
        # only here is it certain that a refused connection is the database's, and
        # not the one of a provider or of another computer
        try:
            return dialect.connect(*args, **options)
        except (
            OSError,
            TimeoutError,
            asyncpg.CannotConnectNowError,
            asyncpg.TooManyConnectionsError,
        ) as exc:
            raise DatabaseUnavailableError("no connection to the database") from exc

    return engine


@lru_cache
def get_engine() -> AsyncEngine:
    return make_engine(get_settings().database_url)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    """Per-request database session dependency."""
    async with get_runtime_sessionmaker()() as session:
        yield session


# Seam for code that needs sessions outside the request scope (parallel
# workflow branches, background sweeps). Tests install their own factory.
_sessionmaker_override: async_sessionmaker[AsyncSession] | None = None


def get_runtime_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return _sessionmaker_override if _sessionmaker_override is not None else get_sessionmaker()


def set_sessionmaker_override(factory: async_sessionmaker[AsyncSession] | None) -> None:
    global _sessionmaker_override
    _sessionmaker_override = factory
