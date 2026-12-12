"""Create or update users from a login."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.google import GoogleIdentity
from app.core.errors import ConflictError
from app.models import User

# Users created by the dev login carry this prefix instead of a real Google account ID.
DEV_SUB_PREFIX = "dev:"
_MAX_NAME = 200
_MAX_AVATAR_URL = 2048


def _clean_name(name: str | None) -> str | None:
    name = (name or "").strip()
    return name[:_MAX_NAME] or None


def _clean_avatar(url: str | None) -> str | None:
    if not url or len(url) > _MAX_AVATAR_URL or not url.startswith("https://"):
        return None
    return url


async def upsert_google_user(db: AsyncSession, identity: GoogleIdentity) -> User:
    """Find the user by Google account ID (stable) and refresh their profile.

    A user first created by the dev login with the same email is linked to the Google account.
    Any other account already holding the email is a conflict: we never merge two real accounts.
    """
    user = await db.scalar(select(User).where(User.google_sub == identity.sub))
    if user is None:
        user = await db.scalar(select(User).where(User.email == identity.email))
        if user is not None and not user.google_sub.startswith(DEV_SUB_PREFIX):
            raise ConflictError("Another account already uses this email address.")
    if user is None:
        user = User(google_sub=identity.sub, email=identity.email)
        db.add(user)
    else:
        if user.email != identity.email:
            clash = await db.scalar(
                select(User.id).where(User.email == identity.email, User.id != user.id)
            )
            if clash is not None:
                raise ConflictError("Another account already uses this email address.")
        user.google_sub = identity.sub
        user.email = identity.email
    # Google's name fills an empty profile only: a name the person set themselves is kept.
    user.name = user.name or _clean_name(identity.name)
    user.avatar_url = _clean_avatar(identity.picture)
    await db.flush()
    return user


async def get_or_create_dev_user(db: AsyncSession, email: str, name: str | None) -> User:
    email = email.strip().lower()
    user = await db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(google_sub=f"{DEV_SUB_PREFIX}{email}", email=email, name=_clean_name(name))
        db.add(user)
        await db.flush()
    elif name:
        user.name = _clean_name(name)
    return user
