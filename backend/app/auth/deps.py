"""FastAPI dependencies for the signed-in user."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.sessions import user_for_token
from app.core.config import Settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.db.session import get_db_session
from app.models import User

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

DbSession = Annotated[AsyncSession, Depends(get_db_session)]


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


AppSettings = Annotated[Settings, Depends(get_settings_dep)]


def _origin_allowed(request: Request, settings: Settings) -> bool:
    """Defence in depth against cross-site requests that carry the session cookie.

    Browsers send ``Origin`` on cross-site and on state-changing requests. Requests without it
    (server-to-server, tests) cannot carry a victim's cookie, so they are not a CSRF risk.
    """
    origin = request.headers.get("origin")
    if origin is None:
        return True
    origin = origin.rstrip("/")
    own = urlsplit(str(request.base_url))
    return origin in settings.cors_origins or origin == f"{own.scheme}://{own.netloc}"


async def get_current_user(request: Request, db: DbSession, settings: AppSettings) -> User:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        raise UnauthorizedError("Please sign in.")
    user = await user_for_token(db, token)
    if user is None:
        raise UnauthorizedError("Your session has expired. Please sign in again.")
    if request.method in UNSAFE_METHODS and not _origin_allowed(request, settings):
        raise ForbiddenError("Cross-site request refused.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
