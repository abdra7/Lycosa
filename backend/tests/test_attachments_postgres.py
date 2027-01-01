"""The migrations of Sprint 25 on a real PostgreSQL: pasted texts (0027), waiting messages (0028),
pictures (0029), what a model remembers (0030)."""

import uuid

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.base import Base
from app.models import BotGroupMessage
from app.models.attachment import Attachment
from tests.postgres_helpers import new_database, postgres_server  # noqa: F401
from tests.test_bot_groups_postgres import migrate  # noqa: F401

TABLES = ("attachments", "waiting_messages", "cli_sessions", "cli_workspaces")
LONG = "سطر من السجل 08:14 ERROR\n" * 8_000  # 200,000 characters, and more bytes


async def test_up_down_and_up_with_a_message(postgres_server, migrate):  # noqa: F811
    """From 0.10.3 to 0.10.5 (all 0026) to the newest and back: what was said stays, and an
    older message has no pasted texts."""
    url = await new_database(postgres_server)
    await migrate(url, "upgrade", "0026")
    engine = create_async_engine(url)
    group = uuid.uuid4()
    async with engine.begin() as connection:
        for line in (
            "INSERT INTO bot_groups (id, owner_type, owner_id, name, routing_mode, max_hops, "
            "may_ask_each_other, share_folder_content, next_seq) VALUES "
            "(:g, 'user', :g, 'Report', 'fitting', 3, false, false, 2)",
            "INSERT INTO bot_group_messages (group_id, message_id, kind, text, from_folder) "
            "VALUES (:g, 1, 'user', 'Hello', false)",
        ):
            await connection.execute(text(line), {"g": group})
    await engine.dispose()
    await migrate(url, "upgrade", "head")
    async with AsyncSession(engine) as db:
        said = await db.scalar(select(BotGroupMessage))
        assert (said.text, said.attachments) == ("Hello", None)
        db.add(
            Attachment(
                owner_type="user",
                owner_id=group,
                place_id=group,
                name="pasted-text-1.txt",
                chars=len(LONG),
                lines=LONG.count("\n") + 1,
                text=LONG,
            )
        )
        await db.commit()
    async with AsyncSession(engine) as db:
        assert await db.scalar(select(Attachment.text)) == LONG

    def differences(sync):
        context = MigrationContext.configure(sync, opts={"compare_type": True})
        return [
            d for d in compare_metadata(context, Base.metadata) if any(t in repr(d) for t in TABLES)
        ]

    # the table and the columns of the migration are the ones of the models
    async with engine.connect() as connection:
        assert await connection.run_sync(differences) == []
    await engine.dispose()
    for way, to in (("downgrade", "0026"), ("upgrade", "head")):
        await migrate(url, way, to)
        async with engine.connect() as connection:
            assert await connection.scalar(text("SELECT text FROM bot_group_messages")) == "Hello"
        await engine.dispose()
