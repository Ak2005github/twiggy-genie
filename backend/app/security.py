import asyncio
import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import db
from .config import get_settings
from .db import get_session
from .errors import DomainError
from .models import AuthToken, User, utcnow

SESSION_COOKIE = "twiggy_session"
_hasher = PasswordHasher()
# Checked when the email is unknown, so timing does not reveal which emails exist.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(stored: str | None, password: str) -> bool:
    def check() -> bool:
        try:
            return _hasher.verify(stored or _DUMMY_HASH, password) and stored is not None
        except (VerifyMismatchError, InvalidHashError):
            return False

    return await asyncio.to_thread(check)


def _digest(token: str) -> str:
    # Tokens are 256 random bits, so a plain fast hash is enough.
    return hashlib.sha256(token.encode()).hexdigest()


async def issue_token(
    session: AsyncSession, user: User, kind: str, ttl: timedelta | None = None
) -> str:
    token = f"twg_{secrets.token_urlsafe(32)}"
    ttl = ttl or timedelta(days=get_settings().token_ttl_days)
    session.add(
        AuthToken(token_hash=_digest(token), user_id=user.id, kind=kind, expires_at=utcnow() + ttl)
    )
    await session.flush()
    return token


async def revoke_token(session: AsyncSession, token: str) -> None:
    await session.execute(delete(AuthToken).where(AuthToken.token_hash == _digest(token)))


async def user_for_token(session: AsyncSession, token: str) -> User | None:
    return await session.scalar(
        select(User)
        .join(AuthToken, AuthToken.user_id == User.id)
        .where(AuthToken.token_hash == _digest(token), AuthToken.expires_at > utcnow())
    )


def bearer_token(header: str | None) -> str | None:
    scheme, _, value = (header or "").partition(" ")
    return value.strip() or None if scheme.lower() == "bearer" else None


def token_from_request(request: Request) -> str | None:
    header = bearer_token(request.headers.get("authorization"))
    return header or request.cookies.get(SESSION_COOKIE)


async def current_user(request: Request, session: AsyncSession = Depends(get_session)) -> User:
    token = token_from_request(request)
    user = await user_for_token(session, token) if token else None
    if user is None:
        raise DomainError("UNAUTHENTICATED", "Log in, or send a valid bearer token.", 401)
    return user


async def current_user_id(request: Request) -> str:
    """For streams. A dependency session would hold a database connection until they end."""
    async with db.SessionLocal() as session:
        return (await current_user(request, session)).id
