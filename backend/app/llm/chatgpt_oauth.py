"""Sign in with ChatGPT for open-source apps (ADR-045).

OpenAI officially lets open-source tools use a person's ChatGPT Plus/Pro plan
for Responses API calls through its "token sharing for open-source" OAuth
flow (developers.openai.com/siwc/token-sharing-open-source, checked
2026-12-25):

- First sign-in registers Lycosa dynamically (`client_id=dynamic_agent_client`
  plus an agent name and host id); the callback returns the issued client id,
  which every later sign-in, the token exchange and refreshes use.
- The host id must have one of OpenAI's forms (ADR-068). With any other, the
  authorize address answers 400 and no sign-in page opens.
- PKCE S256, fresh `state` and `nonce`, HTTP loopback redirect on 127.0.0.1
  only, `resource=https://api.openai.com/v1`, no client secret.
- The ID token is verified against OpenAI's JWKS (RS256, issuer, audience,
  expiry, nonce), and inference needs the `chatgpt.tokens.use.direct` scope.

The PKCE verifier, state and nonce never leave the controller: they travel
inside a sealed, user-bound, 10-minute flow token (same design as the
OpenRouter sign-in). Tokens are stored in the credential vault as one bundle
and refreshed by the controller; the desktop never receives them.

An access token lasts one hour. The refresh request has the documented fields
(the "Accounts and sessions" page).
"""

import base64
import hashlib
import json
import logging
import secrets
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import jwt

from app.llm.errors import LLMError
from app.llm.http import Connection, request_json
from app.llm.netpolicy import PUBLIC_ONLY
from app.llm.vault import get_cipher

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
REVOKE_URL = f"{ISSUER}/api/accounts/oauth/revoke"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REQUIRED_SCOPE = "chatgpt.tokens.use.direct"
DYNAMIC_CLIENT = "dynamic_agent_client"
AGENT_NAME = "Lycosa"
CALLBACK_PATH = "/auth/callback"
FLOW_TTL_SECONDS = 600
REFRESH_MARGIN_SECONDS = 120
_PURPOSE = "lycosa:oauth:chatgpt:v1"
_CLIENT_ID_MAX = 200
# this computer's clock may be a little behind or ahead of OpenAI's
CLOCK_LEEWAY_SECONDS = 30

logger = logging.getLogger("lycosa.llm")


class OAuthFlowError(Exception):
    pass


class OAuthUnavailableError(OAuthFlowError):
    """OpenAI's sign-in service didn't answer; the sign-in itself is still good."""


def _log_refusal(step: str, exc: LLMError) -> None:
    # the status and a documented code only: never a token, a code or an account
    logger.warning(
        "Sign in with ChatGPT: %s refused (http=%s, error=%s)",
        step,
        exc.status or "no answer",
        exc.provider_code or exc.code,
    )


@dataclass
class TokenBundle:
    client_id: str
    access_token: str
    refresh_token: str
    expires_at: int
    scope: str
    sub: str
    v: int = 1

    def dumps(self) -> str:
        # base64url JSON: the vault stores printable ASCII without spaces
        raw = json.dumps(asdict(self), separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def loads(cls, raw: str) -> "TokenBundle":
        try:
            data = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
            return cls(
                client_id=str(data["client_id"]),
                access_token=str(data["access_token"]),
                refresh_token=str(data["refresh_token"]),
                expires_at=int(data["expires_at"]),
                scope=str(data["scope"]),
                sub=str(data["sub"]),
            )
        except (ValueError, KeyError, TypeError):
            raise OAuthFlowError("Stored ChatGPT sign-in is unreadable; sign in again") from None

    def needs_refresh(self, now: float | None = None) -> bool:
        return (now or time.time()) >= self.expires_at - REFRESH_MARGIN_SECONDS

    def still_works(self, now: float | None = None) -> bool:
        return (now or time.time()) < self.expires_at - 5


def _conn() -> Connection:
    return Connection(provider="chatgpt", base_url=ISSUER, policy=PUBLIC_ONLY, timeout=30.0)


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def host_id() -> str:
    """A stable id for this Lycosa controller installation, in the
    `urn:uuid:<version 4>` form that OpenAI accepts for `ext_agent_host_id`.
    It comes from the vault key's public id, so it needs no storage of its
    own, and it doesn't show that id."""
    seed = hashlib.sha256(f"lycosa:chatgpt:host:{get_cipher().key_id}".encode()).digest()
    return uuid.UUID(bytes=seed[:16], version=4).urn


def validate_callback(url: str) -> str:
    """OpenAI accepts only http://127.0.0.1:<port>/auth/callback (not localhost)."""
    parts = urlsplit(url)
    if (
        parts.scheme != "http"
        or parts.hostname != "127.0.0.1"
        or not parts.port
        or parts.path != CALLBACK_PATH
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise OAuthFlowError(f"callback_url must be http://127.0.0.1:<port>{CALLBACK_PATH}")
    return url


def _valid_client_id(value: str | None) -> bool:
    return (
        value is not None
        and 0 < len(value) <= _CLIENT_ID_MAX
        and value.isprintable()
        and " " not in value
    )


def start(
    user_id: uuid.UUID, callback_url: str, known_client_id: str | None = None
) -> tuple[str, str]:
    """The authorization URL to open, and the sealed flow to complete it with.
    `known_client_id` is the id OpenAI issued at an earlier sign-in, if any."""
    validate_callback(callback_url)
    if known_client_id is not None and not _valid_client_id(known_client_id):
        known_client_id = None
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    flow = get_cipher().seal(
        json.dumps(
            {
                "v": verifier,
                "s": state,
                "n": nonce,
                "u": str(user_id),
                "r": callback_url,
                "c": known_client_id,
                "exp": int(time.time()) + FLOW_TTL_SECONDS,
            }
        ).encode(),
        _PURPOSE,
    )
    params: dict[str, str] = {
        "client_id": known_client_id or DYNAMIC_CLIENT,
        "ext_agent_host_id": host_id(),
        "response_type": "code",
        "redirect_uri": callback_url,
        "scope": SCOPE,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": _challenge(verifier),
    }
    if known_client_id is None:
        params["agent_name_hint"] = AGENT_NAME
    return f"{AUTHORIZE_URL}?{urlencode(params)}", flow


def _open_flow(flow: str, user_id: uuid.UUID) -> dict[str, Any]:
    try:
        data = json.loads(get_cipher().unseal(flow, _PURPOSE))
    except ValueError:
        raise OAuthFlowError("Sign-in flow is invalid; start again") from None
    if data.get("u") != str(user_id):
        raise OAuthFlowError("Sign-in flow belongs to another user")
    if int(data.get("exp", 0)) < time.time():
        raise OAuthFlowError("Sign-in flow expired; start again")
    return data


async def _verify_id_token(id_token: str, client_id: str, nonce: str) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError:
        raise OAuthFlowError("OpenAI returned an invalid ID token") from None
    try:
        jwks = await request_json(_conn(), "GET", JWKS_URL, max_bytes=256 * 1024)
    except LLMError as exc:
        raise OAuthFlowError("Could not fetch OpenAI's signing keys") from exc
    keys = jwks.get("keys") if isinstance(jwks, dict) else None
    match = next(
        (k for k in keys or [] if isinstance(k, dict) and k.get("kid") == header.get("kid")),
        None,
    )
    if match is None:
        raise OAuthFlowError("OpenAI's ID token is signed with an unknown key")
    try:
        claims = jwt.decode(
            id_token,
            jwt.PyJWK(match, algorithm="RS256").key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=ISSUER,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except jwt.ImmatureSignatureError:
        raise OAuthFlowError(
            "OpenAI's sign-in is dated in the future: set this computer's clock, then try again"
        ) from None
    except jwt.PyJWTError:
        raise OAuthFlowError("OpenAI's ID token failed verification") from None
    if claims.get("nonce") != nonce:
        raise OAuthFlowError("OpenAI's ID token does not match this sign-in")
    return claims


def _bundle_from(data: Any, client_id: str, sub: str, *, granted: str | None = None) -> TokenBundle:
    """`granted` is the scope of the sign-in being refreshed: an answer may
    leave the scope out when it didn't change."""
    if not isinstance(data, dict):
        raise OAuthFlowError("OpenAI returned an unexpected token response")
    access = data.get("access_token")
    refresh = data.get("refresh_token")
    expires_in = data.get("expires_in")
    scope = data.get("scope", granted)
    if not (
        isinstance(access, str)
        and access
        and isinstance(refresh, str)
        and refresh
        and isinstance(expires_in, int)
        and not isinstance(expires_in, bool)
        and expires_in > 0
        and isinstance(scope, str)
    ):
        raise OAuthFlowError("OpenAI returned an incomplete token response")
    if REQUIRED_SCOPE not in scope.split():
        raise OAuthFlowError(
            "This ChatGPT account did not let Lycosa use its plan. It needs a paid plan such as "
            "Plus or Pro, and plan usage must be allowed on OpenAI's page"
        )
    return TokenBundle(
        client_id=client_id,
        access_token=access,
        refresh_token=refresh,
        expires_at=int(time.time()) + expires_in,
        scope=scope,
        sub=sub,
    )


async def complete(
    flow: str, *, code: str, state: str, client_id: str | None, user_id: uuid.UUID
) -> TokenBundle:
    """Validate the callback, exchange the code and verify the ID token."""
    data = _open_flow(flow, user_id)
    if not secrets.compare_digest(state or "", data["s"]):
        raise OAuthFlowError("Sign-in state does not match; start again")
    known = data.get("c")
    if known:
        if client_id and client_id != known:
            raise OAuthFlowError("Sign-in returned a different client; start again")
        issued = known
    else:
        if not _valid_client_id(client_id) or client_id == DYNAMIC_CLIENT:
            raise OAuthFlowError("OpenAI did not issue a client id for Lycosa")
        issued = client_id
    if not code or len(code) > 4096:
        raise OAuthFlowError("Sign-in code is missing")
    try:
        token = await request_json(
            _conn(),
            "POST",
            TOKEN_URL,
            headers={"Accept": "application/json"},
            form_body={
                "grant_type": "authorization_code",
                "client_id": issued,
                "code": code,
                "code_verifier": data["v"],
                "redirect_uri": data["r"],
                "resource": RESOURCE,
            },
            max_bytes=64 * 1024,
        )
    except LLMError as exc:
        _log_refusal("the sign-in code", exc)
        if exc.retryable:
            raise OAuthUnavailableError(
                "OpenAI's sign-in service did not answer; try again in a moment"
            ) from exc
        raise OAuthFlowError(
            "OpenAI did not accept the sign-in code; start again. If it happens again, check "
            "that this ChatGPT account has a paid plan such as Plus or Pro"
        ) from exc
    id_token = token.get("id_token") if isinstance(token, dict) else None
    if not isinstance(id_token, str):
        raise OAuthFlowError("OpenAI returned no ID token")
    claims = await _verify_id_token(id_token, issued, data["n"])
    return _bundle_from(token, issued, str(claims["sub"]))


async def refresh(bundle: TokenBundle) -> TokenBundle:
    """Rotate the tokens: the access token, expiry, scopes and refresh token
    are replaced together."""
    try:
        token = await request_json(
            _conn(),
            "POST",
            TOKEN_URL,
            headers={"Accept": "application/json"},
            form_body={
                "grant_type": "refresh_token",
                "client_id": bundle.client_id,
                "refresh_token": bundle.refresh_token,
                "resource": RESOURCE,
            },
            max_bytes=64 * 1024,
        )
    except LLMError as exc:
        _log_refusal("the refresh", exc)
        if exc.retryable:
            raise OAuthUnavailableError(
                "OpenAI's sign-in service did not answer; try again in a moment"
            ) from exc
        raise OAuthFlowError("ChatGPT sign-in expired; sign in again") from exc
    return _bundle_from(token, bundle.client_id, bundle.sub, granted=bundle.scope)


async def revoke(bundle: TokenBundle) -> None:
    """Best effort: revoke the refresh token when the account is removed."""
    try:
        await request_json(
            _conn(),
            "POST",
            REVOKE_URL,
            form_body={
                "token": bundle.refresh_token,
                "token_type_hint": "refresh_token",
                "client_id": bundle.client_id,
            },
            max_bytes=16 * 1024,
        )
    except LLMError:
        pass
