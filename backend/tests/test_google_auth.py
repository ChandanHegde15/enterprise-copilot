"""Google Sign-In: PKCE, ID-token verification and the token exchange (Google is mocked)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.auth.google import (
    TOKEN_ENDPOINT,
    GoogleAuthError,
    GoogleIdentity,
    GoogleOAuth,
    LoginState,
    pkce_challenge,
)
from app.main import create_app
from tests.conftest import make_production_settings, make_settings

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_id_token(key: Any = SIGNING_KEY, **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "1234567890",
        "email": "Alice@Example.com",
        "email_verified": True,
        "name": "Alice",
        "picture": "https://lh3.googleusercontent.com/a/photo",
        "nonce": "the-nonce",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256")


def google_client(
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
) -> GoogleOAuth:
    settings = make_settings(google_client_id=CLIENT_ID, google_client_secret="secret")
    transport = httpx.MockTransport(handler) if handler else None
    return GoogleOAuth(
        settings, transport=transport, key_resolver=lambda _token: SIGNING_KEY.public_key()
    )


def test_pkce_challenge_matches_rfc7636_example() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_login_state_cookie_round_trip_and_rejects_garbage() -> None:
    login = LoginState.new()
    assert LoginState.from_cookie(login.to_cookie()) == login
    assert len({login.state, login.nonce, login.code_verifier}) == 3
    for bad in (None, "", "a.b", "a..c", "a.b.c.d"):
        assert LoginState.from_cookie(bad) is None


def test_authorization_url_carries_state_nonce_and_pkce() -> None:
    login = LoginState.new()
    url = google_client().authorization_url(login)
    parts = urlsplit(url)
    params = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert parts.netloc == "accounts.google.com"
    assert params["client_id"] == CLIENT_ID
    assert params["redirect_uri"] == "http://127.0.0.1:8000/api/v1/auth/google/callback"
    assert params["scope"] == "openid email profile"
    assert params["state"] == login.state
    assert params["nonce"] == login.nonce
    assert params["code_challenge"] == pkce_challenge(login.code_verifier)
    assert params["code_challenge_method"] == "S256"
    assert login.code_verifier not in url  # the verifier never leaves the server


async def test_valid_id_token_gives_identity_with_lowercase_email() -> None:
    identity = await google_client().verify_id_token(make_id_token(), nonce="the-nonce")
    assert identity == GoogleIdentity(
        sub="1234567890",
        email="alice@example.com",
        name="Alice",
        picture="https://lh3.googleusercontent.com/a/photo",
    )


@pytest.mark.parametrize(
    ("token_kwargs", "reason"),
    [
        ({"aud": "someone-elses-client"}, "audience"),
        ({"iss": "https://evil.example.com"}, "issuer"),
        ({"exp": int(time.time()) - 3600}, "expired"),
        ({"nonce": "another-nonce"}, "nonce"),
        ({"nonce": None}, "missing nonce"),
        ({"email_verified": False}, "unverified email"),
        ({"email": None}, "no email"),
        ({"key": OTHER_KEY}, "wrong signature"),
    ],
)
async def test_invalid_id_tokens_are_rejected(token_kwargs: dict[str, Any], reason: str) -> None:
    token = make_id_token(**token_kwargs)
    with pytest.raises(GoogleAuthError):
        await google_client().verify_id_token(token, nonce="the-nonce")


async def test_unsigned_token_is_rejected() -> None:
    token = jwt.encode({"sub": "x", "aud": CLIENT_ID}, key=None, algorithm="none")
    with pytest.raises(GoogleAuthError):
        await google_client().verify_id_token(token, nonce="the-nonce")


async def test_exchange_code_sends_verifier_and_verifies_token() -> None:
    login = LoginState("st", "the-nonce", "v" * 64)
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == TOKEN_ENDPOINT
        seen.update({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        return httpx.Response(200, json={"id_token": make_id_token(), "access_token": "x"})

    identity = await google_client(handler).exchange_code("the-code", login)
    assert identity.sub == "1234567890"
    assert seen["code"] == "the-code"
    assert seen["code_verifier"] == "v" * 64
    assert seen["grant_type"] == "authorization_code"
    assert seen["redirect_uri"] == "http://127.0.0.1:8000/api/v1/auth/google/callback"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(400, json={"error": "invalid_grant"}),
        httpx.Response(200, json={"access_token": "x"}),
    ],
)
async def test_exchange_code_failures_raise(response: httpx.Response) -> None:
    with pytest.raises(GoogleAuthError):
        await google_client(lambda _r: response).exchange_code("c", LoginState("s", "n", "v"))


async def test_exchange_code_network_error_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(GoogleAuthError, match="reach Google"):
        await google_client(handler).exchange_code("c", LoginState("s", "n", "v"))


# ------------------------------------------------------------------ endpoints (no database)


def test_google_login_not_configured_returns_503(client: TestClient) -> None:
    response = client.get("/api/v1/auth/google/login", follow_redirects=False)
    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"


def test_google_login_redirects_and_sets_state_cookie() -> None:
    settings = make_settings(google_client_id=CLIENT_ID, google_client_secret="secret")
    with TestClient(create_app(settings)) as api:
        response = api.get("/api/v1/auth/google/login", follow_redirects=False)
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert location.netloc == "accounts.google.com"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("ec_oauth=")
    assert "HttpOnly" in cookie
    assert "Path=/api/v1/auth/google" in cookie
    login = LoginState.from_cookie(response.cookies["ec_oauth"])
    assert login is not None
    assert parse_qs(location.query)["state"] == [login.state]


def test_callback_without_state_cookie_is_refused() -> None:
    settings = make_settings(google_client_id=CLIENT_ID, google_client_secret="secret")
    with TestClient(create_app(settings), raise_server_exceptions=False) as api:
        response = api.get("/api/v1/auth/google/callback?code=c&state=s")
    assert response.status_code == 401
    assert response.json()["title"] == "Google sign-in failed"


def test_callback_with_error_from_google_is_refused() -> None:
    settings = make_settings(google_client_id=CLIENT_ID, google_client_secret="secret")
    with TestClient(create_app(settings), raise_server_exceptions=False) as api:
        response = api.get("/api/v1/auth/google/callback?error=access_denied")
    assert response.status_code == 401


def test_me_requires_login(client: TestClient) -> None:
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    body = response.json()
    assert body["status"] == 401
    assert json.dumps(body).count("secret") == 0


def test_workspaces_require_login(client: TestClient) -> None:
    assert client.get("/api/v1/workspaces").status_code == 401
    assert client.post("/api/v1/workspaces", json={"name": "x"}).status_code == 401


def test_dev_login_refused_in_production() -> None:
    with TestClient(create_app(make_production_settings()), raise_server_exceptions=False) as api:
        response = api.post("/api/v1/auth/dev-login", json={"email": "a@example.com"})
    assert response.status_code == 404


def test_session_cookie_flags_in_production() -> None:
    from fastapi import Response

    from app.auth.sessions import set_session_cookie

    response = Response()
    set_session_cookie(response, "tok", make_production_settings())
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=lax" in cookie


def test_providers_reflect_configuration(client: TestClient) -> None:
    assert client.get("/api/v1/auth/providers").json() == {"google": False, "dev_login": True}
    settings = make_settings(google_client_id=CLIENT_ID, google_client_secret="secret")
    with TestClient(create_app(settings)) as api:
        assert api.get("/api/v1/auth/providers").json() == {"google": True, "dev_login": True}
    with TestClient(create_app(make_production_settings()), raise_server_exceptions=False) as api:
        assert api.get("/api/v1/auth/providers").json() == {"google": True, "dev_login": False}


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        ("error=access_denied", "cancelled"),
        ("code=c&state=s", "expired"),  # no state cookie: the sign-in expired
    ],
)
def test_failed_callback_returns_to_the_login_page_with_a_reason(query: str, reason: str) -> None:
    settings = make_settings(
        google_client_id=CLIENT_ID,
        google_client_secret="secret",
        post_login_redirect_url="https://copilot.example.app/",
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as api:
        response = api.get(f"/api/v1/auth/google/callback?{query}", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"https://copilot.example.app/login?error={reason}"
    assert "ec_session" not in response.cookies
