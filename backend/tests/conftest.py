import asyncio
import functools
import shutil
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.core.security import generate_api_key, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import ApiKey, Role, User
from app.models.user import ALL_ROLES, ROLE_ADMIN, ROLE_NODE, ROLE_OPERATOR

ADMIN_EMAIL = "admin@test.local"
OPERATOR_EMAIL = "operator@test.local"
PASSWORD = "test-password-123"


def _as_postgres(connection, _record) -> None:
    """Two functions that Lycosa's real database has and SQLite doesn't."""

    def timezone(name: str, moment: str) -> str:
        utc = datetime.fromisoformat(moment).replace(tzinfo=UTC)
        return utc.astimezone(ZoneInfo(name)).replace(tzinfo=None).isoformat(" ")

    connection.create_function("timezone", 2, timezone)
    connection.create_function("to_char", 2, lambda moment, _format: moment[:10])


@pytest.fixture(scope="session")
def empty_database(tmp_path_factory) -> Path:
    """The schema, built once; every test starts from its own copy."""
    path = tmp_path_factory.mktemp("schema") / "empty.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        # a reader never blocks a writer, as in PostgreSQL. Else a stopped agent's
        # half-read answer locked the database for the next commit
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
    engine.dispose()
    return path


@pytest_asyncio.fixture
async def db_engine(tmp_path, empty_database: Path) -> AsyncIterator[AsyncEngine]:
    # file-based (not :memory:) so parallel workflow branches can open
    # their own connections against the same database
    shutil.copyfile(empty_database, tmp_path / "test.db")
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/test.db",
        connect_args={"timeout": 15},
    )
    event.listen(engine.sync_engine, "connect", _as_postgres)
    yield engine
    await _end_background_work()
    await engine.dispose()


async def _end_background_work() -> None:
    """What a test left running, such as a workflow, comes to its end here. Cut off
    in the middle it keeps its connection, and a later test can wait forever for it."""
    while left := asyncio.all_tasks() - {asyncio.current_task()}:
        _, stuck = await asyncio.wait(left, timeout=2)
        for task in stuck:
            task.cancel()


@pytest_asyncio.fixture
async def sessionmaker_(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(db_engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(
    sessionmaker_: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with sessionmaker_() as session:
        yield session


@pytest_asyncio.fixture
async def roles(db_session: AsyncSession) -> dict[str, Role]:
    out: dict[str, Role] = {}
    for name in ALL_ROLES:
        role = Role(name=name)
        db_session.add(role)
        out[name] = role
    await db_session.commit()
    return out


@functools.cache
def _password_hash() -> str:
    return hash_password(PASSWORD)  # hash once; argon2 is deliberately slow


@pytest_asyncio.fixture
async def users(db_session: AsyncSession, roles: dict[str, Role]) -> dict[str, User]:
    password_hash = _password_hash()
    admin = User(
        email=ADMIN_EMAIL, password_hash=password_hash, role_id=roles[ROLE_ADMIN].id, is_active=True
    )
    operator = User(
        email=OPERATOR_EMAIL,
        password_hash=password_hash,
        role_id=roles[ROLE_OPERATOR].id,
        is_active=True,
    )
    db_session.add_all([admin, operator])
    await db_session.commit()
    return {ROLE_ADMIN: admin, ROLE_OPERATOR: operator}


@pytest.fixture(autouse=True)
def _rate_limit_off():
    """The limiter is in-process state shared across the suite; keep it off
    except in the dedicated gateway test, which re-enables it explicitly."""
    settings = get_settings()
    original = settings.rate_limit_enabled
    settings.rate_limit_enabled = False
    yield
    settings.rate_limit_enabled = original


@pytest.fixture(autouse=True)
def _box_is_this_computer():
    """Agents use tools only on the controller's own computer (ADR-067). The
    tests' computer with tools is called "box"; test_same_computer.py tests the
    rule itself."""
    settings = get_settings()
    original = settings.same_computer_hosts
    settings.same_computer_hosts = "box"
    yield
    settings.same_computer_hosts = original


@pytest.fixture(autouse=True)
def _reset_login_guard():
    """The /auth/login brute-force throttle keeps process-wide failure buckets;
    clear them between tests so failed-login cases don't accumulate across the
    shared 127.0.0.1 bucket (the login-guard test manages its own settings)."""
    from app.core.loginguard import reset_login_guard

    reset_login_guard()
    yield
    reset_login_guard()


@pytest_asyncio.fixture
async def node_api_key(db_session: AsyncSession, roles: dict[str, Role]) -> tuple[str, ApiKey]:
    """A node-role API key: (full_key, record)."""
    full_key, prefix, key_hash = generate_api_key()
    record = ApiKey(
        key_prefix=prefix, key_hash=key_hash, name="test-node", role_id=roles[ROLE_NODE].id
    )
    db_session.add(record)
    await db_session.commit()
    return full_key, record


@pytest_asyncio.fixture
async def client(
    sessionmaker_: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with sessionmaker_() as session:
            yield session

    from app.db.session import set_sessionmaker_override

    app.dependency_overrides[get_db] = override_get_db
    set_sessionmaker_override(sessionmaker_)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
    set_sessionmaker_override(None)


@pytest_asyncio.fixture
async def qdrant():
    """In-memory Qdrant: real vector-search code paths, no server."""
    from qdrant_client import AsyncQdrantClient

    from app.services.knowledge import store

    client = AsyncQdrantClient(":memory:")
    store.set_qdrant(client)
    yield client
    store.set_qdrant(None)
    await client.close()


_URL_FROM_NAME = "__derive_from_name__"


async def make_node(
    db_session: AsyncSession,
    name: str,
    *,
    status: str = "online",
    role: str | None = None,
    recommended_role: str | None = None,
    agent_url: str | None = _URL_FROM_NAME,
    agent_token: str | None = "test-agent-token-0123456789abcdef",
    ram_gb: float = 32,
    gpu_vram_gb: float | None = None,
    metrics: dict | None = None,
    models: list[str] | None = None,
):
    """Directly seed a Node row (bypasses registration) for scheduler tests."""
    from app.models import Node

    node = Node(
        name=name,
        status=status,
        role=role,
        recommended_role=recommended_role,
        agent_url=f"http://{name}:8010" if agent_url == _URL_FROM_NAME else agent_url,
        agent_token=agent_token,
        ram_gb=ram_gb,
        gpu_vram_gb=gpu_vram_gb,
        metrics=metrics,
        hardware_profile={"runtimes": [{"name": "ollama", "models": models or ["llama3:8b"]}]},
    )
    db_session.add(node)
    await db_session.commit()
    await db_session.refresh(node)
    return node


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


__all__ = ["ROLE_ADMIN", "ROLE_NODE", "ROLE_OPERATOR", "bearer", "login"]


@pytest.fixture(autouse=True)
def pictures_folder(tmp_path, monkeypatch):
    """The pictures of the agents' web pages (ADR-086) and of messages (ADR-090) never go into
    the real data folder."""
    from app.agent_runtime import gallery
    from app.services import message_pictures

    monkeypatch.setattr(gallery, "root", lambda: tmp_path / "pictures")
    monkeypatch.setattr(message_pictures, "root", lambda: tmp_path / "message-pictures")
