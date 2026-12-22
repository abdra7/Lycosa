"""Credentials (Sprint 17 Phase E): billing and sign-in labels, the credential
lifecycle (replace in place, delete removes the vault entry), a typed
invalid-key error that names the account and its fix, vault failures that
never fall back to plaintext, canary leak tests and cross-provider isolation.
Every provider call is mocked with respx."""

import json
import logging
import uuid

import httpx
import pytest
import respx
from sqlalchemy import select, text

from app.agent_runtime import runtime
from app.core.config import get_settings
from app.db.base import Base
from app.llm import accounts, discovery, gateway, vault
from app.models import AuditLog, LLMCredential, LLMProviderAccount
from tests.conftest import ADMIN_EMAIL, OPERATOR_EMAIL, bearer, login, make_node
from tests.llm_helpers import make_account, make_route, openai_completion

OPENAI_CHAT = "https://api.openai.com/v1/chat/completions"
OPENAI_MODELS = "https://api.openai.com/v1/models"
GROQ_CHAT = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = "https://api.groq.com/openai/v1/models"
# a canary: a value that must never appear anywhere but the provider's own
# Authorization header
CANARY = "sk-canary-7f3a9c1e5b2d4f60a8e1c3b5d7f9a1c3"
CANARY_B = "gsk-canary-b-0e2c4a6b8d0f1e3c5a7b9d1f3e5c7a9b"


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(gateway, "sleep", no_sleep)
    discovery.invalidate()
    yield
    discovery.invalidate()


@pytest.fixture
async def tokens(client, users):
    return {
        "admin": bearer(await login(client, ADMIN_EMAIL)),
        "operator": bearer(await login(client, OPERATOR_EMAIL)),
    }


class FakeKeyring:
    """The OS vault's interface, in memory; `fail` makes one call refuse."""

    def __init__(self) -> None:
        self.stored: dict[tuple[str, str], str] = {}
        self.fail: set[str] = set()

    def _check(self, op: str) -> None:
        if op in self.fail:
            raise RuntimeError("vault locked")

    def set_password(self, service, user, value):
        self._check("set")
        self.stored[(service, user)] = value

    def get_password(self, service, user):
        self._check("get")
        return self.stored.get((service, user))

    def delete_password(self, service, user):
        from keyring.errors import PasswordDeleteError

        self._check("delete")
        if (service, user) not in self.stored:
            raise PasswordDeleteError("not found")
        del self.stored[(service, user)]


@pytest.fixture
def keyring_store(monkeypatch):
    from app.services import provider_secrets

    fake = FakeKeyring()
    monkeypatch.setattr(provider_secrets, "_vault", lambda: fake)
    monkeypatch.setattr(get_settings(), "llm_credential_store", "keyring")
    return fake


async def connect(client, headers, key=CANARY, **body):
    payload = {"provider": "openai", "label": "Mine", "api_key": key, **body}
    response = await client.post("/api/v1/llm/accounts", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def chat_body(account_id, stream=False, model="gpt-x"):
    return {
        "account_id": str(account_id),
        "model": model,
        "messages": [{"role": "user", "content": "hello"}],
        "stream": stream,
    }


# --- billing and sign-in labels -----------------------------------------------------


async def test_every_provider_says_who_bills_it_and_how_it_signs_in(client, tokens):
    providers = {
        p["id"]: p
        for p in (await client.get("/api/v1/llm/providers", headers=tokens["operator"])).json()
    }
    assert all(p["billing_label"] for p in providers.values())
    assert providers["groq"]["billing_label"] == "API key, billed by the provider"
    assert providers["zai_coding"]["billing_label"] == "Plan key (your subscription)"
    assert providers["alibaba_coding_plan"]["billing"] == "plan_key"
    assert providers["chatgpt"]["billing_label"] == "Plan sign-in (your subscription)"
    assert providers["claude_subscription"]["billing"] == "plan_sign_in"
    assert providers["ollama"]["billing_label"] == "Runs on your computer"
    assert providers["openai_compatible"]["billing"] == "own_endpoint"
    for free in ("gemini", "openrouter", "opencode_zen"):
        assert providers[free]["free_may_train"] is True
        assert providers[free]["free_may_train_label"] == "Free, may train on your data"
    assert providers["groq"]["free_may_train"] is False
    assert providers["groq"]["free_may_train_label"] is None


async def test_accounts_carry_their_billing_and_credential_state(client, tokens, users, db_session):
    cloud = await connect(client, tokens["operator"])
    assert cloud["billing_label"] == "API key, billed by the provider"
    assert cloud["credential_status"] == "untested"
    assert cloud["credential_fix"] == "update_key"

    here = await make_account(
        db_session,
        "ollama",
        owner=users["operator"].id,
        base_url="http://127.0.0.1:11434",
        key=None,
        is_local=True,
    )
    lan = await make_account(
        db_session,
        "ollama",
        owner=users["operator"].id,
        base_url="http://192.168.1.20:11434",
        key=None,
        is_local=True,
    )
    listed = {
        a["id"]: a
        for a in (await client.get("/api/v1/llm/accounts", headers=tokens["operator"])).json()
    }
    assert listed[str(here.id)]["billing_label"] == "Runs on your computer"
    assert listed[str(lan.id)]["billing_label"] == "Runs on your network"
    assert listed[str(here.id)]["credential_status"] == "not_needed"
    assert listed[str(here.id)]["credential_fix"] is None


def test_the_fix_follows_how_the_account_signs_in():
    def account(method):
        return LLMProviderAccount(provider="openai", auth_method=method, base_url="https://x")

    assert accounts.credential_fix(account("api_key")) == "update_key"
    assert accounts.credential_fix(account("oauth_pkce")) == "update_key"  # OpenRouter sign-in
    assert accounts.credential_fix(account("oauth_subscription")) == "sign_in_again"
    assert accounts.credential_fix(account("node_sign_in")) is None
    assert accounts.credential_fix(account("none")) is None
    assert accounts.credential_status(account("api_key"), has_key=False) == "missing"


# --- lifecycle ----------------------------------------------------------------------


async def test_replacing_a_key_overwrites_it_in_place(client, tokens, db_session):
    account = await connect(client, tokens["operator"], key="sk-old-key-0123456789abcdef")
    before = (await db_session.execute(select(LLMCredential))).scalar_one()
    row_id, old_ciphertext = before.id, before.ciphertext

    response = await client.patch(
        f"/api/v1/llm/accounts/{account['id']}",
        headers=tokens["operator"],
        json={"api_key": CANARY},
    )
    assert response.status_code == 200, response.text
    assert CANARY not in response.text
    db_session.expire_all()
    rows = (await db_session.execute(select(LLMCredential))).scalars().all()
    assert len(rows) == 1 and rows[0].id == row_id  # the same row, rewritten
    assert rows[0].ciphertext != old_ciphertext
    stored = await db_session.get(LLMProviderAccount, uuid.UUID(account["id"]))
    assert await vault.load_credential(db_session, stored) == CANARY
    changed = [
        a.detail
        for a in (await db_session.execute(select(AuditLog))).scalars()
        if a.action == "llm.account.update"
    ]
    assert changed and "credential" in changed[-1]["changed"]
    assert CANARY not in json.dumps(changed)


async def test_replacing_a_key_in_the_os_vault_overwrites_the_entry(client, tokens, keyring_store):
    account = await connect(client, tokens["operator"], key="sk-old-key-0123456789abcdef")
    await client.patch(
        f"/api/v1/llm/accounts/{account['id']}",
        headers=tokens["operator"],
        json={"api_key": CANARY},
    )
    assert keyring_store.stored == {(vault.KEYRING_SERVICE, account["id"]): CANARY}


async def test_deleting_an_account_removes_its_os_vault_entry(client, tokens, keyring_store):
    account = await connect(client, tokens["operator"])
    assert keyring_store.stored
    response = await client.delete(
        f"/api/v1/llm/accounts/{account['id']}", headers=tokens["operator"]
    )
    assert response.status_code == 204
    assert keyring_store.stored == {}


async def test_a_vault_that_refuses_to_delete_keeps_the_account(
    client, tokens, keyring_store, db_session
):
    account = await connect(client, tokens["operator"])
    keyring_store.fail.add("delete")
    response = await client.delete(
        f"/api/v1/llm/accounts/{account['id']}", headers=tokens["operator"]
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "credential_unavailable"
    # nothing half-done: the account and its key are both still there
    assert keyring_store.stored
    db_session.expire_all()
    assert await db_session.get(LLMProviderAccount, uuid.UUID(account["id"])) is not None
    keyring_store.fail.clear()
    retry = await client.delete(f"/api/v1/llm/accounts/{account['id']}", headers=tokens["operator"])
    assert retry.status_code == 204 and keyring_store.stored == {}


async def test_moving_from_the_os_vault_to_the_database_leaves_nothing_behind(
    client, tokens, keyring_store, db_session
):
    account = await connect(client, tokens["operator"], key="sk-old-key-0123456789abcdef")
    get_settings().llm_credential_store = "db"
    await client.patch(
        f"/api/v1/llm/accounts/{account['id']}",
        headers=tokens["operator"],
        json={"api_key": CANARY},
    )
    assert keyring_store.stored == {}
    db_session.expire_all()
    row = (await db_session.execute(select(LLMCredential))).scalar_one()
    assert row.store == "db" and CANARY.encode() not in row.ciphertext


# --- vault failures never fall back to plaintext ------------------------------------


async def test_an_unavailable_vault_refuses_to_connect(client, tokens, monkeypatch, db_session):
    from app.services import provider_secrets

    def broken():
        raise provider_secrets.SecretStoreUnavailable("no vault")

    monkeypatch.setattr(provider_secrets, "_vault", broken)
    monkeypatch.setattr(get_settings(), "llm_credential_store", "keyring")
    response = await client.post(
        "/api/v1/llm/accounts",
        headers=tokens["operator"],
        json={"provider": "openai", "label": "Mine", "api_key": CANARY},
    )
    assert response.status_code == 409
    body = response.json()["error"]
    assert body["code"] == "credential_unavailable"
    assert "vault" in body["message"] and CANARY not in response.text
    db_session.expire_all()
    assert (await db_session.execute(select(LLMCredential))).first() is None
    assert (await db_session.execute(select(LLMProviderAccount))).first() is None
    assert CANARY not in await _database_text(db_session)


async def test_a_vault_that_fails_on_write_keeps_nothing(client, tokens, keyring_store, db_session):
    keyring_store.fail.add("set")
    response = await client.post(
        "/api/v1/llm/accounts",
        headers=tokens["operator"],
        json={"provider": "openai", "label": "Mine", "api_key": CANARY},
    )
    assert response.status_code == 409
    assert keyring_store.stored == {}
    assert CANARY not in await _database_text(db_session)


@respx.mock
async def test_a_vault_that_fails_on_read_is_a_typed_error_with_its_fix(
    client, tokens, keyring_store
):
    account = await connect(client, tokens["operator"])
    route = respx.post(OPENAI_CHAT).mock(return_value=httpx.Response(200, json=openai_completion()))
    keyring_store.fail.add("get")
    response = await client.post(
        "/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(account["id"])
    )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "credential_unavailable"
    assert error["account_id"] == account["id"] and error["fix"] == "update_key"
    assert not route.called  # no call without the key, and never with a fallback


async def test_an_undecryptable_key_names_its_account(client, tokens, users, db_session):
    account = await make_account(db_session, "openai", owner=users["operator"].id, key=CANARY)
    row = (await db_session.execute(select(LLMCredential))).scalar_one()
    row.key_id = "0" * 16  # encrypted under another controller key
    await db_session.commit()
    response = await client.post(
        "/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(account.id)
    )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "credential_unavailable" and error["fix"] == "update_key"
    listed = (
        await client.get(f"/api/v1/llm/accounts/{account.id}", headers=tokens["operator"])
    ).json()
    assert listed["credential_status"] == "invalid"


# --- an invalid or expired key: typed error, account marked, Update key fixes it ----


@respx.mock
async def test_a_rejected_key_is_typed_marked_and_fixed_by_a_new_key(client, tokens):
    account = await connect(client, tokens["operator"])
    route = respx.post(OPENAI_CHAT).mock(
        return_value=httpx.Response(401, json={"error": {"message": "Incorrect API key"}})
    )
    response = await client.post(
        "/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(account["id"])
    )
    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "provider_auth_failed"
    assert error["account_id"] == account["id"] and error["fix"] == "update_key"

    marked = (
        await client.get(f"/api/v1/llm/accounts/{account['id']}", headers=tokens["operator"])
    ).json()
    assert marked["credential_status"] == "invalid"
    assert "rejected the credential" in marked["last_test_detail"]

    updated = await client.patch(
        f"/api/v1/llm/accounts/{account['id']}",
        headers=tokens["operator"],
        json={"api_key": "sk-new-key-0123456789abcdef"},
    )
    assert updated.json()["credential_status"] == "untested"  # the old outcome is forgotten
    route.mock(return_value=httpx.Response(200, json=openai_completion("hi")))
    ok = await client.post(
        "/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(account["id"])
    )
    assert ok.status_code == 200
    assert route.calls.last.request.headers["Authorization"] == "Bearer sk-new-key-0123456789abcdef"
    after = (
        await client.get(f"/api/v1/llm/accounts/{account['id']}", headers=tokens["operator"])
    ).json()
    assert after["credential_status"] == "ok"


@respx.mock
async def test_listing_models_with_a_rejected_key_carries_the_fix(client, tokens):
    """Live test 2026-12-22: Chat asks for the models first, so with a wrong
    key this is the call that fails; it said neither which account nor how."""
    account = await connect(client, tokens["operator"])
    route = respx.get("https://api.openai.com/v1/models").mock(return_value=httpx.Response(401))
    url = f"/api/v1/llm/accounts/{account['id']}"
    response = await client.get(f"{url}/models", headers=tokens["operator"])
    assert response.status_code == 502
    error = response.json()["error"]
    assert error["account_id"] == account["id"] and error["fix"] == "update_key"
    marked = (await client.get(url, headers=tokens["operator"])).json()
    assert marked["credential_status"] == "invalid"

    # a provider that is down says nothing about the key
    route.mock(return_value=httpx.Response(200, json={"data": []}))
    await client.patch(url, headers=tokens["operator"], json={"api_key": "sk-new-0123456789abcdef"})
    route.mock(side_effect=httpx.ConnectError("down"))
    response = await client.get(f"{url}/models?refresh=true", headers=tokens["operator"])
    assert "fix" not in response.json()["error"]
    marked = (await client.get(url, headers=tokens["operator"])).json()
    assert marked["credential_status"] == "untested"


@respx.mock
async def test_a_rejected_key_while_streaming_names_the_account(client, tokens):
    account = await connect(client, tokens["operator"])
    respx.post(OPENAI_CHAT).mock(return_value=httpx.Response(401))
    async with client.stream(
        "POST",
        "/api/v1/llm/chat",
        headers=tokens["operator"],
        json=chat_body(account["id"], stream=True),
    ) as response:
        raw = (await response.aread()).decode()
    assert raw.startswith("event: error")
    frame = json.loads(raw.split("data: ", 1)[1])
    assert frame == {
        "code": "provider_auth_failed",
        "message": frame["message"],
        "account_id": account["id"],
        "fix": "update_key",
    }


@respx.mock
async def test_test_connection_marks_a_rejected_key_but_not_an_empty_balance(client, tokens):
    account = await connect(client, tokens["operator"])
    respx.get(OPENAI_MODELS).mock(return_value=httpx.Response(401))
    await client.post(f"/api/v1/llm/accounts/{account['id']}/test", headers=tokens["operator"])
    got = (
        await client.get(f"/api/v1/llm/accounts/{account['id']}", headers=tokens["operator"])
    ).json()
    assert got["credential_status"] == "invalid"

    respx.get(OPENAI_MODELS).mock(return_value=httpx.Response(402))
    await client.post(f"/api/v1/llm/accounts/{account['id']}/test", headers=tokens["operator"])
    got = (
        await client.get(f"/api/v1/llm/accounts/{account['id']}", headers=tokens["operator"])
    ).json()
    assert got["credential_status"] == "untested"  # the key works; the balance doesn't


@respx.mock
async def test_a_route_falls_back_past_a_rejected_key_and_still_marks_it(
    client, tokens, users, db_session
):
    bad = await make_account(db_session, "openai", owner=users["operator"].id, key=CANARY)
    good = await make_account(db_session, "groq", owner=users["operator"].id, key=CANARY_B)
    await make_route(db_session, "default", [(bad, "gpt-x"), (good, "llama")], users["operator"].id)
    respx.post(OPENAI_CHAT).mock(return_value=httpx.Response(401))
    respx.post(GROQ_CHAT).mock(return_value=httpx.Response(200, json=openai_completion("ok")))
    response = await client.post(
        "/api/v1/llm/chat",
        headers=tokens["operator"],
        json={"purpose": "default", "messages": [{"role": "user", "content": "x"}]},
    )
    assert response.status_code == 200
    listed = {
        a["id"]: a
        for a in (await client.get("/api/v1/llm/accounts", headers=tokens["operator"])).json()
    }
    assert listed[str(bad.id)]["credential_status"] == "invalid"
    assert listed[str(good.id)]["credential_status"] == "ok"


@respx.mock
async def test_a_cli_task_failure_carries_the_fix(client, tokens, users, db_session):
    account = await make_account(db_session, "openai", owner=users["operator"].id, key=CANARY)
    respx.post(OPENAI_CHAT).mock(return_value=httpx.Response(401))
    response = await client.post(
        "/api/v1/tasks",
        headers=tokens["operator"],
        json={"prompt": "x", "llm_account_id": str(account.id), "model": "m"},
    )
    task = response.json()
    assert task["status"] == "failed" and "rejected the credential" in task["error"]
    assert task["result"] == {
        "error_code": "provider_auth_failed",
        "account_id": str(account.id),
        "fix": "update_key",
    }
    assert CANARY not in response.text


# --- the agent: a rejected key ends the turn with the fix; no key in its data ------

AGENT = "http://box:8010"
WS = "/home/me/lab"
TOOLS = {
    "workspaces": [WS],
    "tools": [
        {"id": "read_file", "risk": "read", "description": "read", "parameters": {"type": "object"}}
    ],
    "commands": {"available": False},
}


async def _agent_session(client, headers, node, account, mock):
    workspace = await client.post("/api/v1/cli/workspaces", headers=headers, json={"name": "Lab"})
    mock.get(f"{AGENT}/tools").mock(return_value=httpx.Response(200, json=TOOLS))
    created = await client.post(
        f"/api/v1/cli/workspaces/{workspace.json()['id']}/sessions",
        headers=headers,
        json={
            "name": "Lab",
            "settings": {
                "llm_account_id": str(account.id),
                "model": "gpt-x",
                "agent": {
                    "mode": "plan",
                    "node_id": str(node.id),
                    "workspace": WS,
                    "cloud_consent": True,
                },
            },
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    return body["id"], body["agent"]["session_id"]


async def _agent_turn(client, headers, cli_id, agent_id, prompt="read notes.txt"):
    sent = await client.post(
        f"/api/v1/cli/sessions/{cli_id}/agent/messages", headers=headers, json={"prompt": prompt}
    )
    assert sent.status_code == 202, sent.text
    await runtime.wait(uuid.UUID(agent_id))
    return (await client.get(f"/api/v1/agent/sessions/{agent_id}/events", headers=headers)).json()


async def test_a_rejected_key_ends_the_agent_turn_with_the_fix(client, tokens, users, db_session):
    node = await make_node(db_session, "box")
    account = await make_account(db_session, "openai", owner=users["operator"].id, key=CANARY)
    with respx.mock(assert_all_called=False) as mock:
        cli_id, agent_id = await _agent_session(client, tokens["operator"], node, account, mock)
        mock.post(OPENAI_CHAT).mock(return_value=httpx.Response(401))
        events = await _agent_turn(client, tokens["operator"], cli_id, agent_id)
    error = events[-1]
    assert error["kind"] == "error"
    assert error["payload"]["account_id"] == str(account.id)
    assert error["payload"]["fix"] == "update_key"


# --- canary leak tests ------------------------------------------------------------


async def _database_text(db_session) -> str:
    """Every row of every table, as text."""
    chunks = []
    for table in Base.metadata.sorted_tables:
        rows = (await db_session.execute(text(f'SELECT * FROM "{table.name}"'))).all()
        chunks.extend(repr(tuple(row)) for row in rows)
    return "\n".join(chunks)


async def test_a_canary_key_never_leaves_its_authorization_header(
    client, tokens, users, db_session, caplog
):
    """Store a canary, use it everywhere a key travels, and look for it in
    every place it must not be: API responses, logs, audit, usage, agent
    events and prompts, tool calls to the node, task rows, provider bodies."""
    caplog.set_level(logging.DEBUG)
    headers = tokens["operator"]
    node = await make_node(db_session, "box")
    responses: list[str] = []
    with respx.mock(assert_all_called=False) as mock:
        account = await connect(client, headers)
        responses.append(json.dumps(account))
        account_id = account["id"]
        # the provider echoes the key back (some do, in errors and in output)
        echo = {"error": {"message": f"Incorrect API key provided: {CANARY}"}}
        mock.get(OPENAI_MODELS).mock(return_value=httpx.Response(401, json=echo))
        for path in ("", "/models?refresh=true"):
            responses.append(
                (await client.get(f"/api/v1/llm/accounts/{account_id}{path}", headers=headers)).text
            )
        responses.append(
            (await client.post(f"/api/v1/llm/accounts/{account_id}/test", headers=headers)).text
        )
        responses.append((await client.get("/api/v1/llm/accounts", headers=headers)).text)

        chat = mock.post(OPENAI_CHAT)
        chat.mock(return_value=httpx.Response(401, json=echo))
        rejected = await client.post(
            "/api/v1/llm/chat", headers=headers, json=chat_body(account_id)
        )
        responses.append(rejected.text)
        chat.mock(return_value=httpx.Response(200, json=openai_completion(f"your key is {CANARY}")))
        answer = await client.post("/api/v1/llm/chat", headers=headers, json=chat_body(account_id))
        assert "[REDACTED]" in answer.text
        responses.append(answer.text)
        chat.mock(
            return_value=httpx.Response(
                200,
                content=(
                    b'data: {"choices":[{"index":0,"delta":{"content":"key '
                    + CANARY.encode()
                    + b'"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
                ),
            )
        )
        async with client.stream(
            "POST", "/api/v1/llm/chat", headers=headers, json=chat_body(account_id, stream=True)
        ) as streamed:
            responses.append((await streamed.aread()).decode())
        responses.append(
            (
                await client.post(
                    "/api/v1/tasks",
                    headers=headers,
                    json={"prompt": "x", "llm_account_id": account_id, "model": "m"},
                )
            ).text
        )

        # an agent turn: the model reads a file, then answers echoing the key
        stored = await db_session.get(LLMProviderAccount, uuid.UUID(account_id))
        cli_id, agent_id = await _agent_session(client, headers, node, stored, mock)
        tool_call = {
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": json.dumps({"path": "notes.txt"}),
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        }
        chat.mock(
            side_effect=[
                httpx.Response(200, json=tool_call),
                httpx.Response(200, json=openai_completion(f"done {CANARY}")),
            ]
        )
        execute = mock.post(f"{AGENT}/tools/execute").mock(
            return_value=httpx.Response(
                200,
                json={
                    "call_id": "c1",
                    "tool": "read_file",
                    "status": "succeeded",
                    "result": {"content": "notes"},
                },
            )
        )
        events = await _agent_turn(client, headers, cli_id, agent_id)
        responses.append(json.dumps(events))
        assert execute.called

        provider_calls = list(mock.calls)

    leaks = [r for r in responses if CANARY in r]
    assert not leaks, leaks[0][:300]
    assert CANARY not in caplog.text
    assert CANARY not in await _database_text(db_session)
    for call in provider_calls:
        request = call.request
        assert CANARY.encode() not in request.content, request.url  # prompts, tool calls
        auth = request.headers.get("Authorization", "")
        if CANARY in auth:
            assert request.url.host == "api.openai.com"  # its own provider only
        assert CANARY not in str(request.url)
        assert CANARY not in request.headers.get("X-Agent-Token", "")


# --- cross-provider isolation -------------------------------------------------------


@respx.mock
async def test_a_key_is_only_ever_sent_to_its_own_provider(client, tokens, users, db_session):
    openai = await make_account(db_session, "openai", owner=users["operator"].id, key=CANARY)
    groq = await make_account(db_session, "groq", owner=users["operator"].id, key=CANARY_B)
    openai_route = respx.post(OPENAI_CHAT).mock(
        return_value=httpx.Response(200, json=openai_completion())
    )
    groq_route = respx.post(GROQ_CHAT).mock(
        return_value=httpx.Response(200, json=openai_completion())
    )
    await client.post("/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(openai.id))
    await client.post("/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(groq.id))
    assert openai_route.calls.last.request.headers["Authorization"] == f"Bearer {CANARY}"
    assert groq_route.calls.last.request.headers["Authorization"] == f"Bearer {CANARY_B}"
    assert len(openai_route.calls) == 1 and len(groq_route.calls) == 1


@respx.mock
async def test_a_redirect_to_another_provider_never_carries_the_key(
    client, tokens, users, db_session
):
    account = await make_account(db_session, "openai", owner=users["operator"].id, key=CANARY)
    respx.post(OPENAI_CHAT).mock(return_value=httpx.Response(307, headers={"Location": GROQ_CHAT}))
    elsewhere = respx.post(GROQ_CHAT).mock(
        return_value=httpx.Response(200, json=openai_completion())
    )
    response = await client.post(
        "/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(account.id)
    )
    assert response.status_code >= 400
    assert not elsewhere.called


async def test_a_personal_key_is_never_used_for_someone_else(client, tokens, users, db_session):
    admins = await make_account(db_session, "openai", owner=users["admin"].id, key=CANARY)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(OPENAI_CHAT).mock(
            return_value=httpx.Response(200, json=openai_completion())
        )
        response = await client.post(
            "/api/v1/llm/chat", headers=tokens["operator"], json=chat_body(admins.id)
        )
    assert response.status_code == 404 and not route.called
    # admins see the account, never its key, and cannot replace it
    replaced = await client.patch(
        f"/api/v1/llm/accounts/{admins.id}",
        headers=tokens["admin"],
        json={"api_key": "sk-admin-try-0123456789abcd"},
    )
    assert replaced.status_code == 200  # their own account
    other = await make_account(db_session, "openai", owner=users["operator"].id, key=CANARY_B)
    denied = await client.patch(
        f"/api/v1/llm/accounts/{other.id}",
        headers=tokens["admin"],
        json={"api_key": "sk-admin-try-0123456789abcd"},
    )
    assert denied.status_code == 403
