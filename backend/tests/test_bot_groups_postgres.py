"""The parts of a group of bots that only a real PostgreSQL can judge: its locks, and the
migration (ADR-087). The tests of test_bot_groups.py that depend on locks run here again."""

import asyncio
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.base import Base
from app.models import BotGroupMessage, BotGroupRun
from tests.postgres_helpers import new_database, postgres_server  # noqa: F401
from tests.test_bot_groups import (  # noqa: F401
    GROUPS,
    WRITE,
    computer,
    lab,
    models,
    test_a_chat_of_a_group_has_one_door,
    test_a_deleted_bot_goes_from_the_group_and_its_words_stay,
    test_a_restart_ends_the_run_and_closes_its_question,
    test_a_run_whose_lease_lapsed_is_ended_once,
    test_a_working_group_isnt_changed_or_deleted,
    test_bots_join_and_leave_and_what_was_said_stays,
    test_knowledge_is_searched_with_the_users_message_alone,
    test_stop_between_two_turns_lets_no_turn_slip_through,
    test_stop_closes_an_open_question,
    test_stop_during_a_plain_answer,
    test_stop_while_a_bot_with_tools_thinks_and_while_a_tool_runs,
    test_the_numbers_have_no_gap_and_no_double,
    test_two_fitting_bots_answer_and_the_last_one_sums_up,
    test_what_a_bot_read_in_the_folder_stays_home,
)
from tests.test_group_plans import (  # noqa: F401
    MONDAY,
    of_workflows,
    planned,
    test_a_second_plan_of_that_name_gets_another_one,
    test_before_the_yes_there_is_nothing_and_after_it_one_of_each,
    test_the_card_says_all_and_the_workflow_is_exactly_that,
    test_the_consent_of_the_bot_is_never_copied,
    test_two_bots_that_call_each_other_without_end,
)


@pytest_asyncio.fixture
async def db_engine(postgres_server):  # noqa: F811
    engine = create_async_engine(await new_database(postgres_server), pool_size=20)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


async def test_many_messages_and_stops_at_the_same_moment(lab, models, db_session):  # noqa: F811
    """However they fall, the numbers have no gap, one run works at a time, and what was
    stopped says nothing more."""
    for name in ("One", "Two", "Three"):
        await lab.bot(name)
    group = await lab.group("One", "Two", "Three", sums_up="Three")
    url = f"{GROUPS}/{group}"
    accepted = 0
    for turn in range(12):
        calls = [
            lab.client.post(f"{url}/messages", headers=lab.headers, json={"text": f"{turn}.{n}"})
            for n in range(4)
        ]
        done = await asyncio.gather(
            *calls, lab.client.post(f"{url}/stop", headers=lab.headers), lab.page(group)
        )
        assert {r.status_code for r in done[:4]} <= {202, 409}, [r.text for r in done[:4]]
        accepted += sum(r.status_code == 202 for r in done[:4])
        assert done[4].status_code == 200, done[4].text
    await lab.call("POST", f"{url}/stop")
    assert accepted
    rows = (
        await db_session.execute(
            select(BotGroupMessage.message_id, BotGroupMessage.kind, BotGroupMessage.run_id)
            .where(BotGroupMessage.group_id == uuid.UUID(group))
            .order_by(BotGroupMessage.message_id)
        )
    ).all()
    assert [r.message_id for r in rows] == list(range(1, len(rows) + 1))
    assert sum(r.kind == "user" for r in rows) == accepted
    runs = (await db_session.scalars(select(BotGroupRun))).all()
    assert len(runs) == accepted and {r.status for r in runs} <= {"succeeded", "stopped"}
    for run in runs:  # after "Stopped." nothing of that run follows
        lines = [r.kind for r in rows if r.run_id == run.id]
        if run.status == "stopped":
            assert lines[-1] == "note" and lines.count("note") == 1
        else:
            assert lines == ["user", "bot", "bot", "bot"]


async def test_a_yes_and_a_stop_at_the_same_moment(lab, models, computer):  # noqa: F811
    """Either the action runs with its yes, or it doesn't run. Never after the Stop."""
    from tests.test_agent_sessions import reply

    await lab.bot("Files", mode="agent")
    await lab.bot("Two")
    group = await lab.group("Files", "Two")
    for _ in range(6):
        call = (f"w{uuid.uuid4().hex[:6]}", *WRITE[1:])
        models.replies["Files"] = [reply("", [call]), reply("Done.")]
        await lab.send(group, "Write", finish=False)
        question = await lab.question(group)
        path = f"/api/v1/agent/sessions/{question['session_id']}/approvals"
        approval = question["event"]["payload"]["approval_id"]
        yes, stopped = await asyncio.gather(
            lab.client.post(
                f"{path}/{approval}", headers=lab.headers, json={"decision": "approve"}
            ),
            lab.client.post(f"{GROUPS}/{group}/stop", headers=lab.headers),
        )
        assert yes.status_code in (200, 409) and stopped.status_code == 200, stopped.text
        ran = len(computer.did)
        assert ran == 0 or yes.status_code == 200
        await asyncio.sleep(0.1)
        assert len(computer.did) == ran
        assert (await lab.page(group))["group"]["run"]["status"] == "stopped"
        computer.did.clear()


@pytest.mark.parametrize("rival", ["approve", "discard"])
async def test_two_clicks_on_a_plan_at_the_same_moment(planned, lab, db_session, rival):  # noqa: F811
    """One workflow with one run, or none; never two, and never one that was discarded."""
    url, plan = await planned()
    path = f"{url}/actions/{plan['id']}"
    body = {"schedule": MONDAY}
    first, second = await asyncio.gather(
        lab.client.post(f"{path}/approve", headers=lab.headers, json=body),
        lab.client.post(f"{path}/{rival}", headers=lab.headers, json=body),
    )
    state = (await lab.call("GET", url))["plans"]["2"]["state"]
    if rival == "approve":
        assert (first.status_code, second.status_code, state) == (200, 200, "approved")
    else:
        assert sorted((first.status_code, second.status_code)) == [200, 409]
    many = 1 if state == "approved" else 0
    assert await of_workflows(db_session) == (many, many, many)


# --- the migration ----------------------------------------------------------------------


@pytest.fixture
def migrate(postgres_server):  # noqa: F811
    async def run(url, *args):
        done = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "alembic", *args],
            cwd=Path(__file__).parents[1],
            env={**os.environ, "DATABASE_URL": url},
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stderr

    return run


async def test_up_down_and_up_with_a_bot_and_its_chats(postgres_server, migrate):  # noqa: F811
    """From 0.10.1 and 0.10.2 (both 0025) to 0026 and back: a bot's own chats stay, and the
    ones behind a group go with it, or an older version would list them as his."""
    url = await new_database(postgres_server)
    await migrate(url, "upgrade", "0025")
    engine = create_async_engine(url)
    bot, own, hidden, group = (uuid.uuid4() for _ in range(4))
    names = {"bot": bot, "own": own, "hidden": hidden, "grp": group}

    async def sql(*lines):
        async with engine.begin() as connection:
            for line in lines:
                used = {k: v for k, v in names.items() if f":{k}" in line}
                await connection.execute(text(line), used)

    async def count(table):
        async with engine.connect() as connection:
            return await connection.scalar(text(f"SELECT count(*) FROM {table}"))

    chat = (
        "INSERT INTO cli_sessions (id, workspace_id, name, archived, settings) VALUES "
        "(:{0}, :bot, 'chat', false, '{{}}')"
    )
    await sql(
        "INSERT INTO cli_workspaces (id, owner_type, owner_id, name, normalized_name, kind) "
        "VALUES (:bot, 'user', :bot, 'Helper', 'bot:helper', 'bot')",
        "INSERT INTO bots (workspace_id, description, instructions, settings, stopped) VALUES "
        "(:bot, '', '', '{}', false)",
        chat.format("own"),
    )
    before = {t: await count(t) for t in ("bots", "cli_sessions", "cli_workspaces")}
    await engine.dispose()
    await migrate(url, "upgrade", "head")
    assert {t: await count(t) for t in before} == before
    await sql(
        chat.format("hidden"),
        "INSERT INTO bot_groups (id, owner_type, owner_id, name, routing_mode, max_hops, "
        "may_ask_each_other, share_folder_content, next_seq) VALUES "
        "(:grp, 'user', :bot, 'Report', 'fitting', 3, false, false, 2)",
        "INSERT INTO bot_group_members (group_id, bot_id, session_id, place, words, sums_up, "
        "last_given, knows_folder) VALUES (:grp, :bot, :hidden, 0, '[]', false, 0, false)",
        "INSERT INTO bot_group_messages (group_id, message_id, kind, text, from_folder) "
        "VALUES (:grp, 1, 'user', 'Hello', false)",
    )
    # the tables of the migration are the ones of the models, with the same names
    async with engine.connect() as connection:

        def differences(sync):
            context = MigrationContext.configure(sync, opts={"compare_type": True})
            found = compare_metadata(context, Base.metadata)
            return [d for d in found if "bot_group" in repr(d)]

        assert await connection.run_sync(differences) == []
    await engine.dispose()
    await migrate(url, "downgrade", "0025")
    assert {t: await count(t) for t in before} == before
    await engine.dispose()
    await migrate(url, "upgrade", "head")
    assert {t: await count(t) for t in before} == before and await count("bot_groups") == 0
    await engine.dispose()


async def test_deleting_a_bot_in_the_database_takes_its_seat_along(lab, db_session):  # noqa: F811
    await lab.bot("One")
    await lab.bot("Two")
    group = await lab.group("One", "Two")
    await lab.call("DELETE", f"/api/v1/bots/{lab.bots['One']}", 204)
    assert await db_session.scalar(select(func.count()).select_from(BotGroupRun)) == 0
    assert [m["name"] for m in (await lab.page(group))["group"]["members"]] == ["Two"]
