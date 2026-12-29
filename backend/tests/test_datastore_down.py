"""A database or vector store that is away is a 503 that names it, not the 500
of a fault in Lycosa (issue #9)."""

import asyncio

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import session as db
from app.main import app
from app.services.knowledge import store
from tests.conftest import OPERATOR_EMAIL, bearer, login
from tests.test_knowledge_ingest import create_collection

LOGIN = {"email": "a@test.local", "password": "whatever-it-is"}


async def _closed_port() -> int:
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    return port


@pytest_asyncio.fixture
async def no_database(client):
    """The app with the engine that it really makes, for a PostgreSQL that isn't there."""
    engine = db.make_engine(f"postgresql+asyncpg://lycosa@127.0.0.1:{await _closed_port()}/lycosa")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def without():
        async with sessions() as session:
            yield session

    app.dependency_overrides[db.get_db] = without
    db.set_sessionmaker_override(sessions)
    yield client
    await engine.dispose()


async def test_a_database_that_is_away_is_named(no_database: AsyncClient) -> None:
    answer = await no_database.post("/api/v1/auth/login", json=LOGIN)
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "database_unavailable")
    message = answer.json()["error"]["message"]
    assert "database" in message
    assert "127.0.0.1" not in message  # nothing about where it is


async def test_a_database_that_goes_away_in_the_middle(
    client: AsyncClient, users: dict, monkeypatch
) -> None:
    def broken(gone: bool):
        async def execute(self, *args, **kwargs):
            raise DBAPIError("SELECT secret", {}, Exception("x"), connection_invalidated=gone)

        return execute

    monkeypatch.setattr(AsyncSession, "execute", broken(True))
    assert (await client.post("/api/v1/auth/login", json=LOGIN)).status_code == 503
    # a wrong statement is still a fault of ours
    monkeypatch.setattr(AsyncSession, "execute", broken(False))
    with pytest.raises(DBAPIError):
        await client.post("/api/v1/auth/login", json=LOGIN)


async def test_a_vector_store_that_is_away_is_named(client: AsyncClient, users: dict) -> None:
    from qdrant_client import AsyncQdrantClient

    token = await login(client, OPERATOR_EMAIL)
    await create_collection(client, token, name="docs")
    url = f"http://127.0.0.1:{await _closed_port()}"
    away = AsyncQdrantClient(url=url, check_compatibility=False)
    store.set_qdrant(away)
    try:
        answer = await client.post(
            "/api/v1/knowledge/retrieve", json={"query": "x"}, headers=bearer(token)
        )
    finally:
        store.set_qdrant(None)
        await away.close()
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "vector_store_unavailable")
    assert "127.0.0.1" not in answer.json()["error"]["message"]
