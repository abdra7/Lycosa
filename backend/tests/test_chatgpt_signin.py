"""Sign in with ChatGPT (ADR-045): official open-source token sharing.

Covers the authorization URL (dynamic registration, PKCE S256, loopback on
127.0.0.1 only), callback validation (state, issued client id), ID-token
verification (signature, issuer, audience, expiry, nonce), the required
`chatgpt.tokens.use.direct` scope, vault storage of the token bundle,
refresh with rotation, personal-only accounts, and revocation on delete. No
live OpenAI endpoint is contacted.
"""

import json
import re
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from app.llm import accounts, chatgpt_oauth, vault
from app.llm.accounts import AccountError, Actor, create_account, update_account
from app.llm.errors import CredentialUnavailableError, ProviderUnavailableError
from app.llm.spec import AuthMethod
from app.models import LLMProviderAccount
from tests.conftest import OPERATOR_EMAIL, bearer, login

CALLBACK = "http://127.0.0.1:1455/auth/callback"
ISSUED = "oaiapp_lycosa_issued_0001"
ACCESS = "access-token-0001"
REFRESH = "refresh-token-0001"
# OpenAI answers any other form with 400 invalid_authorize_request, before its
# sign-in page opens (seen live on 2026-12-25 with "lycosa-<16 hex digits>")
OPENAI_HOST_ID = re.compile(
    r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def jwks(signing_key):
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))
    return {"keys": [{**public, "kid": "k1", "alg": "RS256", "use": "sig"}]}


def id_token(
    signing_key,
    *,
    nonce,
    aud=ISSUED,
    iss=chatgpt_oauth.ISSUER,
    exp_in=600,
    kid="k1",
    issued_in=0,
):
    now = int(time.time())
    return jwt.encode(
        {
            "iss": iss,
            "aud": aud,
            "sub": "user-abc",
            "nonce": nonce,
            "iat": now + issued_in,
            "exp": now + exp_in,
            "email": "plan@example.com",
        },
        signing_key,
        algorithm="RS256",
        headers={"kid": kid},
    )


def token_response(signing_key, nonce, *, scope=chatgpt_oauth.SCOPE, **claims):
    return {
        "access_token": ACCESS,
        "refresh_token": REFRESH,
        "id_token": id_token(signing_key, nonce=nonce, **claims),
        "token_type": "Bearer",
        "expires_in": 3600,
        "scope": scope,
    }


@pytest.fixture
async def operator(client, users):
    return bearer(await login(client, OPERATOR_EMAIL))


async def begin(client, headers, callback=CALLBACK):
    response = await client.post(
        "/api/v1/llm/oauth/chatgpt/start", headers=headers, json={"callback_url": callback}
    )
    return response


def params_of(body):
    return {k: v[0] for k, v in parse_qs(urlsplit(body["authorization_url"]).query).items()}


@pytest.mark.parametrize(
    "callback",
    [
        "http://localhost:1455/auth/callback",  # OpenAI: do not use localhost
        "http://127.0.0.1:1455/callback",  # wrong path
        "http://127.0.0.1/auth/callback",  # no port
        "https://127.0.0.1:1455/auth/callback",
        "http://192.168.1.4:1455/auth/callback",
        "http://127.0.0.1:1455/auth/callback?x=1",
    ],
)
async def test_callback_must_be_the_documented_loopback(client, operator, callback):
    assert (await begin(client, operator, callback)).status_code == 422


async def test_first_sign_in_registers_dynamically_with_pkce(client, operator):
    response = await begin(client, operator)
    assert response.status_code == 200, response.text
    body = response.json()
    url = urlsplit(body["authorization_url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == chatgpt_oauth.AUTHORIZE_URL
    p = params_of(body)
    assert p["client_id"] == "dynamic_agent_client"
    assert p["agent_name_hint"] == "Lycosa"
    assert OPENAI_HOST_ID.fullmatch(p["ext_agent_host_id"]), p["ext_agent_host_id"]
    assert p["redirect_uri"] == CALLBACK
    assert p["response_type"] == "code"
    assert p["scope"] == chatgpt_oauth.SCOPE
    assert p["resource"] == "https://api.openai.com/v1"
    assert p["code_challenge_method"] == "S256"
    assert p["state"] and p["nonce"]
    flow = json.loads(vault.get_cipher().unseal(body["flow"], chatgpt_oauth._PURPOSE))
    assert flow["v"] not in body["authorization_url"]  # the verifier never leaves
    assert p["code_challenge"] == chatgpt_oauth._challenge(flow["v"])


async def test_the_host_id_stays_the_same_and_says_nothing_about_the_key(client, operator):
    first = params_of((await begin(client, operator)).json())["ext_agent_host_id"]
    second = params_of((await begin(client, operator)).json())["ext_agent_host_id"]
    assert first == second  # OpenAI: the same value for the same host
    assert vault.get_cipher().key_id not in first.replace("-", "")


async def _complete(client, operator, mock, signing_key, jwks, **overrides):
    started = (await begin(client, operator)).json()
    p = params_of(started)
    mock.get(chatgpt_oauth.JWKS_URL).mock(return_value=httpx.Response(200, json=jwks))
    token = mock.post(chatgpt_oauth.TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json=token_response(
                signing_key, overrides.pop("nonce", p["nonce"]), **overrides.pop("claims", {})
            ),
        )
    )
    body = {
        "flow": started["flow"],
        "code": "auth-code-1",
        "state": overrides.pop("state", p["state"]),
        "client_id": overrides.pop("client_id", ISSUED),
        **overrides,
    }
    response = await client.post("/api/v1/llm/oauth/chatgpt/complete", headers=operator, json=body)
    return response, token


async def test_complete_verifies_and_stores_a_personal_plan(
    client, operator, users, db_session, signing_key, jwks
):
    with respx.mock(assert_all_called=False) as mock:
        response, token = await _complete(client, operator, mock, signing_key, jwks)
    assert response.status_code == 201, response.text
    account = response.json()
    assert account["provider"] == "chatgpt"
    assert account["scope"] == "personal"
    assert account["auth_method"] == AuthMethod.OAUTH_SUBSCRIPTION.value
    assert ACCESS not in response.text and REFRESH not in response.text
    form = parse_qs(token.calls.last.request.content.decode())
    assert form["grant_type"] == ["authorization_code"]
    assert form["client_id"] == [ISSUED]  # never dynamic_agent_client at exchange
    assert form["redirect_uri"] == [CALLBACK]
    assert form["resource"] == ["https://api.openai.com/v1"]
    assert "code_verifier" in form
    row = await db_session.get(LLMProviderAccount, uuid.UUID(account["id"]))
    bundle = chatgpt_oauth.TokenBundle.loads(await vault.load_credential(db_session, row))
    assert (bundle.client_id, bundle.access_token, bundle.refresh_token, bundle.sub) == (
        ISSUED,
        ACCESS,
        REFRESH,
        "user-abc",
    )


@pytest.mark.parametrize(
    ("case", "overrides"),
    [
        ("state", {"state": "forged-state"}),
        ("nonce", {"nonce": "another-nonce"}),
        ("audience", {"claims": {"aud": "some-other-client"}}),
        ("issuer", {"claims": {"iss": "https://evil.example"}}),
        ("expired", {"claims": {"exp_in": -60}}),
        ("unknown key", {"claims": {"kid": "nope"}}),
        ("no plan scope", {"claims": {"scope": "openid profile email offline_access"}}),
        ("dynamic id echoed", {"client_id": "dynamic_agent_client"}),
        ("no client id", {"client_id": None}),
    ],
)
async def test_bad_callbacks_and_tokens_are_refused(
    client, operator, db_session, signing_key, jwks, case, overrides
):
    if "claims" in overrides and "scope" in overrides["claims"]:
        overrides = {"claims": {}, "scope_override": overrides["claims"]["scope"]}
    scope = overrides.pop("scope_override", None)
    with respx.mock(assert_all_called=False) as mock:
        if scope is not None:
            started = (await begin(client, operator)).json()
            p = params_of(started)
            mock.get(chatgpt_oauth.JWKS_URL).mock(return_value=httpx.Response(200, json=jwks))
            mock.post(chatgpt_oauth.TOKEN_URL).mock(
                return_value=httpx.Response(
                    200, json=token_response(signing_key, p["nonce"], scope=scope)
                )
            )
            response = await client.post(
                "/api/v1/llm/oauth/chatgpt/complete",
                headers=operator,
                json={
                    "flow": started["flow"],
                    "code": "c",
                    "state": p["state"],
                    "client_id": ISSUED,
                },
            )
            token = None
        else:
            response, token = await _complete(
                client, operator, mock, signing_key, jwks, **overrides
            )
    assert response.status_code == 422, (case, response.text)
    if case == "state":
        assert not token.called  # never exchange a code for a forged state
    stored = (
        (
            await db_session.execute(
                select(LLMProviderAccount).where(LLMProviderAccount.provider == "chatgpt")
            )
        )
        .scalars()
        .all()
    )
    assert stored == []


async def test_returning_sign_in_reuses_the_issued_client(
    client, operator, users, signing_key, jwks
):
    with respx.mock(assert_all_called=False) as mock:
        first, _ = await _complete(client, operator, mock, signing_key, jwks)
    assert first.status_code == 201
    again = (await begin(client, operator)).json()
    p = params_of(again)
    assert p["client_id"] == ISSUED
    assert "agent_name_hint" not in p
    with respx.mock(assert_all_called=False) as mock:
        mock.post(chatgpt_oauth.TOKEN_URL).mock(return_value=httpx.Response(500))
        response = await client.post(
            "/api/v1/llm/oauth/chatgpt/complete",
            headers=operator,
            json={
                "flow": again["flow"],
                "code": "c",
                "state": p["state"],
                "client_id": "oaiapp_someone_else",
                "label": "Second",
            },
        )
    assert response.status_code == 422  # a different client id is rejected


def _bundle(*, expires_in=3600, refresh=REFRESH):
    return chatgpt_oauth.TokenBundle(
        client_id=ISSUED,
        access_token=ACCESS,
        refresh_token=refresh,
        expires_at=int(time.time()) + expires_in,
        scope=chatgpt_oauth.SCOPE,
        sub="user-abc",
    )


async def _plan_account(db_session, users, bundle):
    actor = Actor(role="operator", user_id=users["operator"].id)
    account = await create_account(
        db_session,
        actor,
        provider="chatgpt",
        label="Plan",
        scope="personal",
        api_key=bundle.dumps(),
        auth_method=AuthMethod.OAUTH_SUBSCRIPTION,
    )
    await db_session.commit()
    return account


async def test_valid_token_is_used_without_refresh(db_session, users):
    account = await _plan_account(db_session, users, _bundle())
    with respx.mock(assert_all_called=False) as mock:
        refresh = mock.post(chatgpt_oauth.TOKEN_URL)
        conn = await accounts.connection_for(db_session, account)
    assert conn.credential == ACCESS
    assert not refresh.called


async def test_expiring_token_is_refreshed_and_rotation_stored(client, db_session, users):
    account = await _plan_account(db_session, users, _bundle(expires_in=30))
    accounts._latest_bundles.pop(account.id, None)
    with respx.mock(assert_all_called=False) as mock:
        refresh = mock.post(chatgpt_oauth.TOKEN_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "access-2",
                    "refresh_token": "refresh-2",
                    "expires_in": 3600,
                    "scope": chatgpt_oauth.SCOPE,
                },
            )
        )
        conn = await accounts.connection_for(db_session, account)
        again = await accounts.connection_for(db_session, account)
    assert conn.credential == again.credential == "access-2"
    assert refresh.call_count == 1  # the rotated bundle is reused, not refreshed again
    form = parse_qs(refresh.calls.last.request.content.decode())
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == [REFRESH]
    assert form["client_id"] == [ISSUED]
    from app.db.session import get_runtime_sessionmaker

    async with get_runtime_sessionmaker()() as fresh:  # what other workers will read
        row = await fresh.get(LLMProviderAccount, account.id)
        stored = chatgpt_oauth.TokenBundle.loads(await vault.load_credential(fresh, row))
    assert (stored.access_token, stored.refresh_token) == ("access-2", "refresh-2")


async def test_failed_refresh_asks_to_sign_in_again(db_session, users):
    account = await _plan_account(db_session, users, _bundle(expires_in=0))
    accounts._latest_bundles.pop(account.id, None)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(chatgpt_oauth.TOKEN_URL).mock(
            return_value=httpx.Response(400, json={"error": "invalid_grant"})
        )
        with pytest.raises(CredentialUnavailableError, match="sign in again"):
            await accounts.connection_for(db_session, account)
    assert account.status == "error"


async def test_a_refresh_without_a_scope_keeps_the_granted_one(client, db_session, users):
    """RFC 6749 lets the answer leave out a scope that didn't change; OpenAI's
    own kit expects that."""
    account = await _plan_account(db_session, users, _bundle(expires_in=30))
    accounts._latest_bundles.pop(account.id, None)
    answer = {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 3600}
    with respx.mock(assert_all_called=False) as mock:
        mock.post(chatgpt_oauth.TOKEN_URL).mock(return_value=httpx.Response(200, json=answer))
        conn = await accounts.connection_for(db_session, account)
    assert conn.credential == "access-2"
    assert accounts._latest_bundles[account.id].scope == chatgpt_oauth.SCOPE


@pytest.mark.parametrize(
    "failure", [httpx.Response(503), httpx.Response(429), httpx.ConnectError("no network")]
)
async def test_a_refresh_that_fails_for_a_moment_keeps_the_sign_in(db_session, users, failure):
    account = await _plan_account(db_session, users, _bundle(expires_in=0))
    accounts._latest_bundles.pop(account.id, None)
    how = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
    with respx.mock(assert_all_called=False) as mock:
        mock.post(chatgpt_oauth.TOKEN_URL).mock(**how)
        with pytest.raises(ProviderUnavailableError):
            await accounts.connection_for(db_session, account)
    assert account.status == "active"


async def test_a_token_that_still_works_is_used_when_the_refresh_is_refused(db_session, users):
    account = await _plan_account(db_session, users, _bundle(expires_in=60))
    accounts._latest_bundles.pop(account.id, None)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(chatgpt_oauth.TOKEN_URL).mock(
            return_value=httpx.Response(400, json={"error": "invalid_grant"})
        )
        conn = await accounts.connection_for(db_session, account)
    assert conn.credential == ACCESS
    assert account.status == "active"


async def test_a_refused_code_is_logged_by_its_reason_only(
    client, operator, signing_key, jwks, caplog
):
    started = (await begin(client, operator)).json()
    p = params_of(started)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(chatgpt_oauth.TOKEN_URL).mock(
            return_value=httpx.Response(
                400, json={"error": "invalid_grant", "error_description": "code auth-code-1 is bad"}
            )
        )
        response = await client.post(
            "/api/v1/llm/oauth/chatgpt/complete",
            headers=operator,
            json={
                "flow": started["flow"],
                "code": "auth-code-1",
                "state": p["state"],
                "client_id": ISSUED,
            },
        )
    assert response.status_code == 422
    said = " ".join(r.getMessage() for r in caplog.records if r.name == "lycosa.llm")
    assert "400" in said and "invalid_grant" in said
    assert "auth-code-1" not in said and ISSUED not in said


async def test_a_clock_a_few_seconds_behind_does_not_end_the_sign_in(
    client, operator, users, signing_key, jwks
):
    with respx.mock(assert_all_called=False) as mock:
        response, _ = await _complete(
            client, operator, mock, signing_key, jwks, claims={"issued_in": 10}
        )
    assert response.status_code == 201, response.text


@pytest.mark.parametrize(
    ("answer", "rejected"),
    [
        (httpx.Response(401, json={"error": {"message": "expired"}}), True),
        (
            httpx.Response(403, json={"error": {"code": "subscription_sharing_user_not_eligible"}}),
            False,
        ),
    ],
)
async def test_a_plan_that_may_not_be_used_is_not_a_bad_sign_in(
    client, operator, db_session, users, answer, rejected
):
    account = await _plan_account(db_session, users, _bundle())
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://api.openai.com/v1/models").mock(return_value=answer)
        response = await client.post(f"/api/v1/llm/accounts/{account.id}/test", headers=operator)
    body = response.json()
    assert (body["status"], body["credential_rejected"]) == ("unauthorized", rejected)
    assert ("Plus or Pro" in body["detail"]) is not rejected


async def test_plans_are_personal_and_never_take_an_api_key(db_session, users):
    admin = Actor(role="admin", user_id=users["admin"].id)
    with pytest.raises(AccountError, match="personal"):
        await create_account(
            db_session,
            admin,
            provider="chatgpt",
            label="Shared",
            scope="deployment",
            api_key=_bundle().dumps(),
            auth_method=AuthMethod.OAUTH_SUBSCRIPTION,
        )
    with pytest.raises(AccountError):
        await create_account(
            db_session,
            admin,
            provider="chatgpt",
            label="Keyed",
            scope="personal",
            api_key="sk-plain-api-key",
        )
    account = await _plan_account(db_session, users, _bundle())
    actor = Actor(role="operator", user_id=users["operator"].id)
    with pytest.raises(AccountError, match="does not use an API key"):
        await update_account(db_session, actor, account, api_key="sk-replace")


async def test_delete_revokes_the_refresh_token(client, operator, db_session, users):
    account = await _plan_account(db_session, users, _bundle())
    with respx.mock(assert_all_called=False) as mock:
        revoke = mock.post(chatgpt_oauth.REVOKE_URL).mock(return_value=httpx.Response(200))
        response = await client.delete(f"/api/v1/llm/accounts/{account.id}", headers=operator)
    assert response.status_code == 204, response.text
    assert revoke.called
    form = parse_qs(revoke.calls.last.request.content.decode())
    assert form["token"] == [REFRESH] and form["client_id"] == [ISSUED]
