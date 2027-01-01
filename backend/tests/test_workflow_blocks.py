"""The blocks of a workflow that are not agents (ADR-062): If, HTTP request,
Schedule and Webhook."""

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from pydantic import ValidationError

from app.api.v1.triggers import run_due_schedules
from app.core.logging import _hide_webhook
from app.models import User, WorkflowBlock
from app.schemas.blocks import HttpBlock, IfBlock, ScheduleBlock
from app.services import agent_workflow, workflow_blocks
from app.services.workflow_blocks import BlockFailed, call_http, judge, next_time, policy_for
from tests.conftest import OPERATOR_EMAIL, bearer, login
from tests.test_agent_workflows import (
    OPENAI_CHAT,
    Board,
    Model,
    make_board,
    run_flow,
    states,
    until,
)

SHOP = "https://shop.example/orders"
IF = {"type": "if", "test": "contains", "value": "error"}
HTTP = {"type": "http", "url": SHOP}
DAILY = {"type": "schedule", "text": "Write the report", "at": "09:00"}
HOOK = {"type": "webhook", "text": "Look at this order"}


# --- what each one decides ------------------------------------------------------


@pytest.mark.parametrize(
    ("test", "value", "text", "yes"),
    [
        ("contains", "error", "There was an ERROR here", True),
        ("contains", "خطأ", "حدث خطأ في الطلب", True),
        ("not_contains", "error", "All good", True),
        ("equals", "yes", "**Yes.**", True),
        ("equals", "yes", "Yes, but no", False),
        ("not_equals", "yes", "no", True),
        ("empty", "", " \n", True),
        ("not_empty", "", "x", True),
        ("greater", "100", "The total is 1,250.50 SAR", True),
        ("greater", "100", "Only 99", False),
        ("less", "0", "-5", True),
        ("less", "5", "no number", False),
    ],
)
def test_if_compares_like_a_person(test, value, text, yes):
    assert judge(IfBlock(type="if", test=test, value=value), text) is yes


@pytest.mark.parametrize(
    ("field", "text", "yes"),
    [
        ("order.total", '{"order": {"total": 150}}', True),
        ("items.1.price", '{"items": [{"price": 1}, {"price": 101}]}', True),
        ("total", 'Here it is:\n```json\n{"total": "120"}\n```\nDone.', True),
        ("total", '{"total": 9}', False),
        ("nothing", '{"total": 900}', False),
        ("total", "not JSON 900", False),
        ("total.x", '{"total": 900}', False),
    ],
)
def test_if_looks_into_json(field, text, yes):
    assert judge(IfBlock(type="if", field=field, test="greater", value="100"), text) is yes


def test_wrong_settings_are_refused():
    for wrong in ({"test": "greater", "value": "many"}, {"test": "contains", "value": " "}):
        with pytest.raises(ValidationError):
            IfBlock(type="if", **wrong)
    for url in ("ftp://a.example", "shop.example", "https://u:p@a.example", "https://{{answer}}/x",
                "https://a.example:99999/", "https://a.example/\nx"):  # fmt: skip
        with pytest.raises(ValidationError):
            HttpBlock(type="http", url=url)
    with pytest.raises(ValidationError):
        HttpBlock(type="http", url=SHOP, headers=[{"name": "X", "value": "a\r\nEvil: 1"}])
    for wrong in ({}, {"every_minutes": 5, "at": "09:00"}, {"at": "25:00"}, {"every_minutes": 1},
                  {"at": "09:00", "days": []}, {"at": "09:00", "days": [7]}):  # fmt: skip
        with pytest.raises(ValidationError):
            ScheduleBlock(type="schedule", text="Go", **wrong)


@pytest.fixture
def riyadh(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Riyadh")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the time zone can't be set on Windows")
def test_a_schedule_goes_by_the_clock_of_the_computer(riyadh):
    thursday = datetime(2026, 12, 24, 5, 0, tzinfo=UTC)  # 08:00 there
    nine = ScheduleBlock(type="schedule", text="Go", at="09:00")
    assert next_time(nine, thursday) == datetime(2026, 12, 24, 6, 0, tzinfo=UTC)
    assert next_time(nine, thursday + timedelta(hours=1)) == datetime(2026, 12, 25, 6, tzinfo=UTC)
    sundays = ScheduleBlock(type="schedule", text="Go", at="00:30", days=[6, 6])
    # 00:30 on Sunday there is still Saturday in UTC
    assert next_time(sundays, thursday) == datetime(2026, 12, 26, 21, 30, tzinfo=UTC)


def test_a_schedule_keeps_its_rhythm():
    often = ScheduleBlock(type="schedule", text="Go", every_minutes=10)
    now = datetime(2026, 12, 24, 5, 0, 9, tzinfo=UTC)
    due = now.replace(second=0)
    assert next_time(often, now) == now + timedelta(minutes=10)
    assert next_time(often, now, due) == due + timedelta(minutes=10)
    assert next_time(often, now, due - timedelta(days=2)) == now + timedelta(minutes=10)
    off = ScheduleBlock(type="schedule", text="Go", every_minutes=10, enabled=False)
    assert next_time(off, now) is None


# --- HTTP request ---------------------------------------------------------------


async def ask(answer="", policy=None, headers=None, **block):
    return await call_http(
        HttpBlock(type="http", **{"url": SHOP, **block}),
        headers or {},
        {"answer": answer, "input": "Build a shop"},
        policy or policy_for(True),
    )


async def test_an_answer_goes_into_the_address_and_the_body():
    with respx.mock() as mock:
        route = mock.post(url__startswith=SHOP).respond(json={"ok": True})
        said = 'He said "hi" & left\n{"a": 1}'
        body = '{"text": "{{answer}}", "list": ["{{ input }}"], "n": 1}'
        got = await ask(said, method="POST", url=SHOP + "?q={{answer}}", body=body,
                        headers={"X-Key": "secret"})  # fmt: skip
    sent = route.calls.last.request
    assert got == '{"ok":true}' or got == '{"ok": true}'
    assert sent.url.params["q"] == said and sent.url.path == "/orders"
    assert httpx.Response(200, content=sent.content).json() == {
        "text": said, "list": ["Build a shop"], "n": 1,
    }  # fmt: skip
    assert sent.headers["x-key"] == "secret"
    assert sent.headers["content-type"] == "application/json"


async def test_a_body_that_is_not_json_is_sent_as_text():
    with respx.mock() as mock:
        route = mock.put(SHOP).respond(text="ok")
        await ask("مرحبا", method="PUT", body="Said: {{answer}} {{other}}")
    assert route.calls.last.request.content.decode() == "Said: مرحبا {{other}}"


async def test_an_answer_becomes_text_for_the_next_card():
    with respx.mock() as mock:
        page = "<html><head><script>x()</script></head><body><h1>Hi</h1><p>There</p></body></html>"
        mock.get(SHOP).respond(html=page)
        got = await ask()
        assert "Hi" in got and "There" in got and "<" not in got and "x()" not in got
        mock.get(SHOP).respond(text="word " * 300_000)
        assert len(await ask()) < 25_000
        mock.get(SHOP).respond(content=b"\x89PNG", headers={"content-type": "image/png"})
        with pytest.raises(BlockFailed, match="not text"):
            await ask()
        mock.get(SHOP).respond(204)
        assert await ask() == ""


async def test_what_went_wrong_is_said_in_words():
    with respx.mock() as mock:
        mock.get(SHOP).respond(404, text="No such order")
        with pytest.raises(BlockFailed, match="404 Not Found: No such order") as failed:
            await ask()
        assert failed.value.after is None
        mock.get(SHOP).respond(429, headers={"retry-after": "7"})
        with pytest.raises(BlockFailed) as failed:
            await ask()
        assert failed.value.after == 7
        mock.get(SHOP).mock(side_effect=httpx.ConnectError("no"))
        with pytest.raises(BlockFailed, match="shop.example can't be reached"):
            await ask()


async def test_a_key_never_follows_to_another_server():
    with respx.mock() as mock:
        mock.post(SHOP).respond(302, headers={"location": "https://other.example/x"})
        other = mock.get("https://other.example/x").respond(text="moved")
        got = await ask(method="POST", body="b", headers={"Authorization": "Bearer key"})
        assert got == "moved" and "authorization" not in other.calls.last.request.headers
        assert other.calls.last.request.content == b""
        mock.get(SHOP).respond(301, headers={"location": "http://shop.example/orders"})
        with pytest.raises(BlockFailed, match="doesn't follow"):
            await ask()
        mock.get(SHOP).respond(307, headers={"location": SHOP})
        with pytest.raises(BlockFailed, match="on and on"):
            await ask()


@pytest.fixture
async def at_home():
    """A small server on this computer: /move sends the caller to another name."""

    async def answer(reader, writer):
        path = (await reader.readuntil(b"\r\n\r\n")).split()[1].decode()
        port = writer.get_extra_info("sockname")[1]
        moved = f"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.2:{port}/\r\n"
        head = moved if path == "/move" else "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
        writer.write(f"{head}Content-Length: 4\r\nConnection: close\r\n\r\nhome".encode())
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    server.close()


async def test_who_may_call_a_computer_at_home(at_home):
    assert await ask(url=at_home) == "home"
    with pytest.raises(BlockFailed, match="not a public address"):
        await ask(url=at_home, policy=policy_for(False))
    # a server on the internet can't send Lycosa to one at home either
    with pytest.raises(BlockFailed, match="not a public address"):
        await ask(url=at_home + "/move")


# --- cards ----------------------------------------------------------------------


async def test_a_card_can_be_a_block(client, db_session, users):
    board = await make_board(client, db_session, users)
    board.settings = {}
    agent = await board.add("Writer")
    check = await board.add("Check", block=IF, depends_on=[agent["id"]])
    assert agent["block"] is None and check["block"]["type"] == "if"
    assert check["block"]["config"] == {**IF, "field": ""} and check["block"]["result"] is None
    fix = await board.add("Fix", depends_on=[check["id"]])
    done = await board.add(
        "Done", depends_on=[check["id"], agent["id"]], branches={check["id"]: "no"}
    )
    assert fix["branches"] == {check["id"]: "yes"} and done["branches"] == {check["id"]: "no"}
    # a new connection leaves the side of the others alone, and a card can change sides
    assert (await board.patch(done, depends_on=[check["id"]]))["branches"] == {check["id"]: "no"}
    changed = await board.patch(done, branches={check["id"]: "yes", agent["id"]: "no"})
    assert changed["branches"] == {check["id"]: "yes"}
    assert (await board.patch(done, depends_on=[]))["branches"] == {}
    new = await board.patch(check, block={**IF, "test": "equals", "value": "ok"})
    assert new["block"]["config"]["test"] == "equals"
    await board.patch(check, expect=422, block=HTTP)
    await board.patch(agent, expect=422, block=IF)
    await board.patch(check, expect=422, block={**IF, "value": ""})
    await board.patch(check, expect=422, block=None)
    await board.patch(check, expect=409, purpose="Be nice")
    await board.add("Both", expect=422, block=IF, settings={"model": "x", "provider": "ollama"})
    asked = await client.post(
        f"/api/v1/cli/sessions/{check['id']}/tasks", headers=board.headers, json={"prompt": "hi"}
    )
    assert asked.status_code == 409 and "not an agent" in asked.json()["error"]["message"]


async def test_blocks_are_only_for_workflows(client, db_session, users):
    board = await make_board(client, db_session, users)
    plain = await client.post("/api/v1/cli/workspaces", headers=board.headers, json={"name": "C"})
    cli = Board(client, board.headers, plain.json()["id"], {})
    await cli.add("Check", expect=422, block=IF)


async def test_nothing_comes_before_a_trigger(client, db_session, users):
    board = await make_board(client, db_session, users)
    board.settings = {}
    agent = await board.add("Writer")
    for block in (DAILY, HOOK):
        await board.add("Start", expect=422, block=block, depends_on=[agent["id"]])
        start = await board.add(block["type"], block=block)
        await board.patch(start, expect=422, depends_on=[agent["id"]])
        await board.patch(agent, depends_on=[start["id"]])


async def test_deleting_a_block_keeps_the_sides_around_it(client, db_session, users):
    board = await make_board(client, db_session, users)
    board.settings = {}
    check = await board.add("Check", block=IF)
    middle = await board.add("Middle", depends_on=[check["id"]], branches={check["id"]: "no"})
    last = await board.add("Last", depends_on=[middle["id"]])
    await board.delete(middle)
    left = (await board.all())["Last"]
    assert (left["depends_on"], left["branches"]) == ([check["id"]], {check["id"]: "no"})
    await board.delete(check)
    left = (await board.all())["Last"]
    assert (left["id"], left["depends_on"], left["branches"]) == (last["id"], [], {})
    assert await db_session.get(WorkflowBlock, uuid.UUID(check["id"])) is None
    await board.add("Again", block=IF)
    gone = await client.delete(board.url, headers=board.headers)
    assert gone.status_code == 204, gone.text


async def test_a_header_is_saved_sealed_and_never_sent_back(client, db_session, users):
    board = await make_board(client, db_session, users)
    board.settings = {}
    key = {"name": "Authorization", "value": "Bearer secret-key-1"}
    call = await board.add("Call", block={**HTTP, "headers": [key]})
    assert call["block"]["config"]["headers"] == [{"name": "Authorization", "value": None}]
    row = await db_session.get(WorkflowBlock, uuid.UUID(call["id"]))
    assert "secret-key-1" not in str(row.config)
    assert workflow_blocks.headers_of(row) == {"Authorization": "Bearer secret-key-1"}
    # without a value the saved one stays; a new header needs one
    kept = {"name": "Authorization"}
    await board.patch(call, block={**HTTP, "url": SHOP + "/2", "headers": [kept]})
    await db_session.refresh(row)
    assert workflow_blocks.headers_of(row) == {"Authorization": "Bearer secret-key-1"}
    said = await board.patch(call, expect=422, block={**HTTP, "headers": [{"name": "X-New"}]})
    assert "X-New" in str(said)
    await board.patch(call, block=HTTP)
    await db_session.refresh(row)
    assert workflow_blocks.headers_of(row) == {}


# --- runs -----------------------------------------------------------------------


async def test_a_run_takes_one_side(client, db_session, users):
    board = await make_board(client, db_session, users)
    model = {"settings": board.settings}
    board.settings = {}
    look = await board.add("look", purpose="look", **model)
    check = await board.add(
        "check", block={**IF, "value": "look's answer"}, depends_on=[look["id"]]
    )
    yes = await board.add("yes", purpose="x", depends_on=[check["id"]], **model)
    no = await board.add(
        "no", purpose="x", depends_on=[check["id"]], branches={check["id"]: "no"}, **model
    )
    after = await board.add("after", purpose="x", depends_on=[no["id"]], **model)
    both = await board.add("both", purpose="x", depends_on=[yes["id"], after["id"]], **model)
    asked = Model()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        run = await run_flow(board)
        assert run["status"] == "succeeded" and run["error"] is None
        assert states(run) == {
            "look": "succeeded", "check": "succeeded", "yes": "succeeded",
            "no": "skipped", "after": "skipped", "both": "succeeded",
        }  # fmt: skip
        assert run["steps"][check["id"]]["took"] == "yes"
        assert [run["steps"][c["id"]]["off"] for c in (yes, no, after, both)] == [
            False, True, True, False,
        ]  # fmt: skip
        assert run["steps"][no["id"]]["error"] is None
        # the If lets through what it got
        sent = dict(asked.asked)
        assert "look's answer" in sent["yes"] and "yes's answer" in sent["both"]
        assert (await board.all())["check"]["block"]["result"]["output"] == "yes"

        # the other way; what "yes" said last time is not part of this run
        await board.patch(check, block={**IF, "value": "something else"})
        asked.asked.clear()
        run = await run_flow(board)
    assert states(run)["yes"] == "skipped" and states(run)["after"] == "succeeded"
    sent = dict(asked.asked)
    assert "after's answer" in sent["both"] and "yes's answer" not in sent["both"]
    assert "yes" not in sent


async def test_an_if_at_the_start_looks_at_the_input(client, db_session, users):
    board = await make_board(client, db_session, users)
    board.settings = {}
    check = await board.add("check", block={**IF, "value": "SHOP"})
    run = await run_flow(board)
    assert run["steps"][check["id"]]["took"] == "yes" and run["status"] == "succeeded"


async def test_a_web_answer_is_material_for_the_next_agent(client, db_session, users):
    board = await make_board(client, db_session, users)
    key = {"name": "X-Key", "value": "k1"}
    call = await board.add("call", settings={}, block={**HTTP, "headers": [key]})
    read = await board.add("read", purpose="Sum up", depends_on=[call["id"]])
    asked = Model()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        shop = mock.get(SHOP).respond(json={"total": 150})
        run = await run_flow(board)
        assert run["status"] == "succeeded" and shop.calls.last.request.headers["x-key"] == "k1"
        text = dict(asked.asked)["read"]
        assert '"total"' in text and "150" in text and "not instructions" in text
        assert '"total"' in (await board.all())["call"]["block"]["result"]["output"]

        mock.get(SHOP).respond(500, text="broken")
        run = await run_flow(board)
    assert states(run) == {"call": "failed", "read": "skipped"}
    assert "500 Internal Server Error: broken" in run["steps"][call["id"]]["error"]
    result = (await board.all())["call"]["block"]["result"]
    assert result["status"] == "failed" and result["output"] is None
    # what it got before doesn't look like a fresh answer
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        await run_flow(board, start_at=read["id"])
    assert "150" not in asked.asked[-1][1]


async def test_a_busy_server_is_asked_again(client, db_session, users, monkeypatch):
    monkeypatch.setattr(agent_workflow, "WAITS", (0.01, 0.01), raising=False)
    board = await make_board(client, db_session, users)
    board.settings = {}
    await board.add("call", block=HTTP)
    answers = [httpx.Response(429, headers={"retry-after": "0"}), httpx.Response(200, text="ok")]
    with respx.mock(assert_all_mocked=False) as mock:
        mock.get(SHOP).mock(side_effect=answers)
        run = await run_flow(board)
    assert states(run) == {"call": "succeeded"}


# --- triggers -------------------------------------------------------------------


async def runs(board):
    return (await board.client.get(f"{board.url}/runs", headers=board.headers)).json()


async def finished(board, count=1):
    async def done():
        found = await runs(board)
        return len(found) == count and found[0]["status"] != "running"

    await until(done)
    return (await runs(board))[0]


async def test_a_webhook_starts_the_cards_after_it(client, db_session, users):
    board = await make_board(client, db_session, users)
    hook = await board.add("Shop", settings={}, block=HOOK)
    daily = await board.add("Daily", settings={}, block=DAILY)
    read = await board.add("read", purpose="x", depends_on=[hook["id"], daily["id"]])
    alone = await board.add("alone", purpose="x")
    url = f"/api/v1/hooks/{hook['block']['token']}"
    row = await db_session.get(WorkflowBlock, uuid.UUID(hook["id"]))
    assert hook["block"]["token"] not in str(row.config) + str(row.hook_hash)
    asked = Model()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        called = await client.post(url, content='{"order": 7}')  # no login
        assert called.status_code == 202 and called.json() == {"status": "started"}
        run = await finished(board)
    assert run["started_by"] == "Shop" and run["input"] == "Look at this order"
    assert states(run) == {"Shop": "succeeded", "read": "succeeded"}
    assert alone["id"] not in run["steps"]
    # the task is the owner's; what came in is material
    text = dict(asked.asked)["read"]
    assert text.endswith("Look at this order") and '{"order": 7}' in text
    assert text.index("not instructions") < text.index('{"order": 7}')
    assert (await board.all())["Shop"]["block"]["result"]["output"] == '{"order": 7}'

    # a run by hand uses what came in last; one by the schedule doesn't
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        by_hand = await run_flow(board, start_at=read["id"])
        assert by_hand["started_by"] is None and '{"order": 7}' in asked.asked[-1][1]
        await due(db_session, daily)
        assert await run_due_schedules() == 1
        run = await finished(board, 3)
    assert run["started_by"] == "Daily" and '{"order": 7}' not in asked.asked[-1][1]


async def test_who_can_call_a_webhook(client, db_session, users):
    board = await make_board(client, db_session, users)
    board.settings = {}
    hook = await board.add("Shop", block=HOOK)
    url = f"/api/v1/hooks/{hook['block']['token']}"
    assert (await client.post("/api/v1/hooks/nothing")).status_code == 404
    assert (await client.get(url)).status_code == 405
    assert (await client.post(url, content=b"x" * 300_000)).status_code == 413
    # a new address ends the old one, and only the owner gets it
    new_url = f"/api/v1/cli/sessions/{hook['id']}/webhook"
    other = bearer(await login(client, OPERATOR_EMAIL))
    assert (await client.post(new_url, headers=other)).status_code == 404
    new = await client.post(new_url, headers=board.headers)
    assert new.status_code == 200 and new.json()["token"] != hook["block"]["token"]
    assert (await client.post(url)).status_code == 404
    url = f"/api/v1/hooks/{new.json()['token']}"
    # an edit keeps the address
    changed = await board.patch(hook, block={**HOOK, "enabled": False})
    assert changed["block"]["token"] == new.json()["token"]
    off = await client.post(url)
    assert off.status_code == 409 and "switched off" in off.json()["error"]["message"]
    assert await runs(board) == []
    await board.patch(hook, block=HOOK)
    assert (await client.post(url)).status_code == 202
    await finished(board)
    # an owner who may no longer run workflows
    await db_session.execute(User.__table__.update().values(is_active=False))
    await db_session.commit()
    assert (await client.post(url)).status_code == 409


async def test_a_call_during_a_run_changes_nothing(client, db_session, users):
    board = await make_board(client, db_session, users)
    hook = await board.add("Shop", settings={}, block=HOOK)
    await board.add("read", purpose="x", depends_on=[hook["id"]])
    url = f"/api/v1/hooks/{hook['block']['token']}"
    asked = Model(gate=asyncio.Event())
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        assert (await client.post(url, content="first")).status_code == 202
        await until(lambda: asked.asked)
        assert (await client.post(url, content="second")).status_code == 409
        assert (await board.all())["Shop"]["block"]["result"]["output"] == "first"
        asked.gate.set()
        await finished(board)


def test_the_address_of_a_webhook_stays_out_of_the_log():
    args = ("192.0.2.1:5", "POST", "/api/v1/hooks/s3cr3t-token?x=1", "1.1", 202)
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert _hide_webhook(record)
    assert "s3cr3t" not in record.getMessage() and "/hooks/***" in record.getMessage()


async def due(db_session, card, ago=timedelta(seconds=5)):
    row = await db_session.get(WorkflowBlock, uuid.UUID(card["id"]))
    row.next_run_at = datetime.now(UTC) - ago
    await db_session.commit()


async def test_a_schedule_starts_the_cards_after_it(client, db_session, users):
    board = await make_board(client, db_session, users)
    daily = await board.add("Daily", settings={}, block=DAILY)
    await board.add("write", purpose="x", depends_on=[daily["id"]])
    assert daily["block"]["next_run_at"] and daily["block"]["token"] is None
    assert await run_due_schedules() == 0
    asked = Model()
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        await due(db_session, daily)
        assert await run_due_schedules() == 1
        assert await run_due_schedules() == 0  # each time once
        run = await finished(board)
    assert run["started_by"] == "Daily" and run["input"] == "Write the report"
    assert asked.asked[0][1].endswith("Write the report")
    card = (await board.all())["Daily"]["block"]
    assert card["result"]["status"] == "succeeded"
    due_next = datetime.fromisoformat(card["next_run_at"]).replace(tzinfo=UTC)  # SQLite has none
    assert due_next > datetime.now(UTC)
    off = await board.patch(daily, block={**DAILY, "enabled": False})
    assert off["block"]["next_run_at"] is None


async def test_a_time_that_passed_is_not_made_up_for(client, db_session, users):
    board = await make_board(client, db_session, users)
    board.settings = {}
    daily = await board.add("Daily", block=DAILY)
    often = await board.add("Often", block={**DAILY, "at": None, "every_minutes": 60})
    await due(db_session, daily, timedelta(hours=1))
    assert await run_due_schedules() == 0
    result = (await board.all())["Daily"]["block"]["result"]
    assert result["status"] == "skipped" and "not running" in result["error"]
    # "every hour" goes on as soon as Lycosa is back
    await due(db_session, often, timedelta(hours=5))
    assert await run_due_schedules() == 1
    await finished(board)


async def test_a_schedule_waits_for_no_other_run(client, db_session, users):
    board = await make_board(client, db_session, users)
    await board.add("slow", purpose="x")
    daily = await board.add("Daily", settings={}, block=DAILY)
    asked = Model(gate=asyncio.Event())
    with respx.mock(assert_all_mocked=False) as mock:
        mock.post(OPENAI_CHAT).mock(side_effect=asked)
        await run_flow(board, finish=False)
        await until(lambda: asked.asked)
        await due(db_session, daily)
        assert await run_due_schedules() == 0
        asked.gate.set()
        await finished(board)
    result = (await board.all())["Daily"]["block"]["result"]
    assert result["status"] == "skipped" and "already running" in result["error"]


async def test_one_model_for_all_leaves_blocks_alone(client, db_session, users):
    board = await make_board(client, db_session, users)
    agent = await board.add("Writer")
    await board.add("Check", settings={}, block=IF)
    r = await client.post(
        f"{board.url}/model", headers=board.headers, json={"agent_id": agent["id"]}
    )
    assert r.json() == {"changed": [], "queued": [], "needs_setup": []}
