"""Google Sign-In (OpenID Connect authorization code flow with PKCE).

The flow:
1. ``/auth/google/login`` creates a random ``state``, ``nonce`` and PKCE verifier, keeps them in a
   short-lived httpOnly cookie, and redirects the browser to Google.
2. Google redirects back to ``/auth/google/callback`` with ``code`` and ``state``. The state must
   match the cookie (stops login CSRF).
3. The code is exchanged server-to-server for an ID token, which is verified here: Google's
   signature, issuer, audience (our client ID), expiry, nonce, and a verified email.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.core.config import Settings
from app.core.errors import UnauthorizedError

AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"  # noqa: S105 (a URL, not a password)
JWKS_URI = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CLOCK_SKEW_S = 60

# Resolves the public key that signed a JWT (Google's key set in production, a test key in tests).
KeyResolver = Callable[[str], Any]


class GoogleAuthError(UnauthorizedError):
    title = "Google sign-in failed"

    def __init__(self, detail: str | None = None, *, code: str = "failed") -> None:
        super().__init__(detail)
        self.code = code  # short reason for the login page: cancelled, expired or failed


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: str | None
    picture: str | None


@dataclass(frozen=True)
class LoginState:
    """Values that must survive the round trip through Google (kept in an httpOnly cookie)."""

    state: str
    nonce: str
    code_verifier: str

    @classmethod
    def new(cls) -> LoginState:
        return cls(
            state=secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            code_verifier=secrets.token_urlsafe(64),  # 86 chars; RFC 7636 allows 43-128
        )

    def to_cookie(self) -> str:
        # token_urlsafe never produces ".", so it is a safe separator.
        return f"{self.state}.{self.nonce}.{self.code_verifier}"

    @classmethod
    def from_cookie(cls, value: str | None) -> LoginState | None:
        parts = (value or "").split(".")
        if len(parts) != 3 or not all(parts):
            return None
        return cls(*parts)


def pkce_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _google_key_resolver() -> KeyResolver:
    client = jwt.PyJWKClient(JWKS_URI, cache_keys=True, lifespan=3600, timeout=10)
    return lambda token: client.get_signing_key_from_jwt(token).key


class GoogleOAuth:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self.client_id = settings.google_client_id
        self._client_secret = settings.google_client_secret
        self.redirect_uri = settings.google_redirect_uri
        self._transport = transport
        self._key_resolver = key_resolver

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self._client_secret.get_secret_value())

    def authorization_url(self, login: LoginState) -> str:
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": login.state,
            "nonce": login.nonce,
            "code_challenge": pkce_challenge(login.code_verifier),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"{AUTHORIZATION_ENDPOINT}?{urlencode(params)}"

    async def exchange_code(self, code: str, login: LoginState) -> GoogleIdentity:
        """Exchange the authorization code and return the verified identity."""
        data = {
            "code": code,
            "client_id": self.client_id,
            "client_secret": self._client_secret.get_secret_value(),
            "redirect_uri": self.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": login.code_verifier,
        }
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=10) as client:
                response = await client.post(TOKEN_ENDPOINT, data=data)
        except httpx.HTTPError as exc:
            raise GoogleAuthError("Could not reach Google. Please try again.") from exc
        if response.status_code != 200:
            raise GoogleAuthError("Google rejected the sign-in. Please try again.")
        id_token = response.json().get("id_token")
        if not isinstance(id_token, str):
            raise GoogleAuthError("Google did not return an identity token.")
        return await self.verify_id_token(id_token, nonce=login.nonce)

    async def verify_id_token(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        if self._key_resolver is None:
            self._key_resolver = _google_key_resolver()
        try:
            # Fetching Google's key set is blocking I/O (cached after the first call).
            key = await asyncio.to_thread(self._key_resolver, id_token)
            claims = jwt.decode(
                id_token,
                key,
                algorithms=["RS256"],
                audience=self.client_id,
                leeway=CLOCK_SKEW_S,
                options={"require": ["iss", "aud", "exp", "iat", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise GoogleAuthError("The identity token from Google is not valid.") from exc

        if claims.get("iss") not in ISSUERS:
            raise GoogleAuthError("The identity token was not issued by Google.")
        if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
            raise GoogleAuthError("The identity token does not belong to this sign-in.")
        email = claims.get("email")
        if not email or claims.get("email_verified") is not True:
            raise GoogleAuthError("Your Google account has no verified email address.")
        return GoogleIdentity(
            sub=str(claims["sub"]),
            email=str(email).lower(),
            name=claims.get("name"),
            picture=claims.get("picture"),
        )
