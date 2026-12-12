"""Login, logout and the current user."""

from __future__ import annotations

import secrets
import uuid
from urllib.parse import urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.auth.google import GoogleAuthError, GoogleOAuth, LoginState
from app.auth.sessions import (
    clear_session_cookie,
    create_session,
    delete_session,
    set_session_cookie,
)
from app.auth.users import get_or_create_dev_user, upsert_google_user
from app.core.errors import AppError, ConflictError, NotFoundError, ServiceUnavailableError
from app.core.types import Email
from app.models import User

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

OAUTH_COOKIE = "ec_oauth"
OAUTH_COOKIE_PATH = "/api/v1/auth/google"
OAUTH_COOKIE_MAX_AGE_S = 600


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    avatar_url: str | None
    organization: str | None = None
    job_title: str | None = None

    @classmethod
    def of(cls, user: User) -> UserOut:
        return cls(
            id=user.id,
            email=user.email,
            name=user.name,
            avatar_url=user.avatar_url,
            organization=user.organization,
            job_title=user.job_title,
        )


def blank_to_none(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


class ProfileUpdate(BaseModel):
    """The person's own profile; fields left out are kept, an empty string clears."""

    name: str | None = Field(default=None, max_length=200)
    organization: str | None = Field(default=None, max_length=120)
    job_title: str | None = Field(default=None, max_length=80)

    @field_validator("name", "organization", "job_title")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return None if value is None else value.strip()


class DevLogin(BaseModel):
    email: Email
    name: str | None = Field(default=None, max_length=200)


class ProvidersOut(BaseModel):
    """Which sign-in methods this server offers (the login page shows only these)."""

    google: bool
    dev_login: bool


def _google(request: Request) -> GoogleOAuth:
    google: GoogleOAuth = request.app.state.google_oauth
    if not google.configured:
        raise ServiceUnavailableError("Google sign-in is not configured on this server.")
    return google


@router.get("/providers", response_model=ProvidersOut)
async def providers(request: Request, settings: AppSettings) -> ProvidersOut:
    google: GoogleOAuth = request.app.state.google_oauth
    return ProvidersOut(google=google.configured, dev_login=settings.dev_login_enabled)


@router.get("/google/login", status_code=status.HTTP_302_FOUND)
async def google_login(request: Request, settings: AppSettings) -> RedirectResponse:
    google = _google(request)
    login = LoginState.new()
    response = RedirectResponse(google.authorization_url(login), status_code=302)
    response.set_cookie(
        OAUTH_COOKIE,
        login.to_cookie(),
        max_age=OAUTH_COOKIE_MAX_AGE_S,
        path=OAUTH_COOKIE_PATH,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",  # must survive the top-level redirect back from Google
    )
    return response


@router.get("/google/callback", status_code=status.HTTP_302_FOUND)
async def google_callback(
    request: Request,
    db: DbSession,
    settings: AppSettings,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Finish a Google sign-in.

    With a frontend (``POST_LOGIN_REDIRECT_URL`` is an absolute URL) a failure sends the browser
    back to ``/login?error=<code>`` there, instead of showing raw JSON. Only a fixed code goes in
    the URL, never a message, so nobody can make the login page display text of their choosing.
    """
    try:
        google = _google(request)
        login = LoginState.from_cookie(request.cookies.get(OAUTH_COOKIE))
        if error:
            raise GoogleAuthError("Sign-in was cancelled or refused at Google.", code="cancelled")
        if login is None:
            raise GoogleAuthError("The sign-in expired. Please start again.", code="expired")
        if not code or not state or not secrets.compare_digest(state, login.state):
            raise GoogleAuthError(
                "The sign-in request does not match. Please start again.", code="expired"
            )

        identity = await google.exchange_code(code, login)
        user = await upsert_google_user(db, identity)
        token = await create_session(db, user.id, settings)
        await db.commit()
    except AppError as exc:
        login_page = _login_page(settings.post_login_redirect_url)
        if login_page is None:
            raise
        await db.rollback()
        reason = exc.code if isinstance(exc, GoogleAuthError) else _reason_for(exc)
        response = RedirectResponse(f"{login_page}?{urlencode({'error': reason})}", status_code=302)
        response.delete_cookie(OAUTH_COOKIE, path=OAUTH_COOKIE_PATH)
        return response

    response = RedirectResponse(settings.post_login_redirect_url, status_code=302)
    response.delete_cookie(OAUTH_COOKIE, path=OAUTH_COOKIE_PATH)
    set_session_cookie(response, token, settings)
    return response


def _login_page(post_login_redirect_url: str) -> str | None:
    """The frontend's login page, or None when there is no separate frontend (API only)."""
    parts = urlsplit(post_login_redirect_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return urlunsplit((parts.scheme, parts.netloc, "/login", "", ""))


def _reason_for(exc: AppError) -> str:
    if isinstance(exc, ConflictError):
        return "account_conflict"  # the email belongs to another Google account
    if isinstance(exc, ServiceUnavailableError):
        return "unavailable"
    return "failed"


@router.post("/dev-login", response_model=UserOut)
async def dev_login(
    body: DevLogin, response: Response, db: DbSession, settings: AppSettings
) -> UserOut:
    """Password-less login for local development and automated tests. Never in production."""
    if not settings.dev_login_enabled:
        raise NotFoundError()
    user = await get_or_create_dev_user(db, body.email, body.name)
    token = await create_session(db, user.id, settings)
    await db.commit()
    set_session_cookie(response, token, settings)
    return UserOut.of(user)


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.of(user)


@router.patch("/me", response_model=UserOut)
async def update_me(body: ProfileUpdate, user: CurrentUser, db: DbSession) -> UserOut:
    """Set your name, organization and job title (shown to the members of your workspaces)."""
    row = await db.scalar(select(User).where(User.id == user.id))
    if row is None:  # pragma: no cover - the session's user exists
        raise NotFoundError()
    if body.name is not None:
        row.name = blank_to_none(body.name)
    if body.organization is not None:
        row.organization = blank_to_none(body.organization)
    if body.job_title is not None:
        row.job_title = blank_to_none(body.job_title)
    await db.commit()
    await db.refresh(row)
    return UserOut.of(row)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, db: DbSession, settings: AppSettings) -> Response:
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        await delete_session(db, token)
        await db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response, settings)
    return response
