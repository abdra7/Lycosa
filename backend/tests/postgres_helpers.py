"""A real PostgreSQL for the tests whose SQL SQLite can't judge: its time zones,
its sums, its migrations. LYCOSA_TEST_POSTGRES names one (a URL whose user may make
databases); else an installed one is started for the test run, and without one these
tests are skipped."""

import glob
import os
import shutil
import socket
import subprocess
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine


def _programs() -> Path | None:
    if found := shutil.which("initdb"):
        return Path(found).resolve().parent
    installed = sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"))
    return Path(installed[-1]).parent if installed else None


@pytest.fixture(scope="session")
def postgres_server() -> Iterator[str]:
    if named := os.environ.get("LYCOSA_TEST_POSTGRES"):
        yield named
        return
    programs = _programs()
    if programs is None or os.name == "nt":
        pytest.skip("no PostgreSQL here")
    # PostgreSQL refuses to run as root
    root = os.geteuid() == 0
    if root and shutil.which("runuser") is None:
        pytest.skip("PostgreSQL can't be started as root here")
    user = ["runuser", "-u", "postgres", "--"] if root else []
    folder = Path(tempfile.mkdtemp(prefix="lyc-pg-"))
    if root:
        shutil.chown(folder, "postgres")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]

    def run(program: str, *args: str) -> None:
        command = [*user, str(programs / program), "-D", str(folder / "data"), *args]
        # to a file: the server would keep a pipe open, and the test would wait for it
        with open(folder.with_suffix(".log"), "ab") as log:
            subprocess.run(command, check=True, cwd="/", stdout=log, stderr=log, timeout=120)

    run("initdb", "-U", "lycosa", "-A", "trust", "-E", "UTF8", "--locale=C")
    options = f"-c listen_addresses=127.0.0.1 -c unix_socket_directories={folder} -p {port}"
    run("pg_ctl", "-w", "-o", options, "start")
    try:
        yield f"postgresql+asyncpg://lycosa@127.0.0.1:{port}/postgres"
    finally:
        run("pg_ctl", "-m", "immediate", "stop")
        shutil.rmtree(folder, ignore_errors=True)
        folder.with_suffix(".log").unlink(missing_ok=True)


async def new_database(server: str) -> str:
    """The address of an empty database of its own."""
    name = f"t_{uuid.uuid4().hex[:12]}"
    engine = create_async_engine(server, isolation_level="AUTOCOMMIT")
    async with engine.connect() as connection:
        await connection.execute(text(f"CREATE DATABASE {name}"))
    await engine.dispose()
    return make_url(server).set(database=name).render_as_string(hide_password=False)
