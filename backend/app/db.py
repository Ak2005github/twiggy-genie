from collections.abc import AsyncIterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from .config import get_settings


class Base(DeclarativeBase):
    pass


def normalise_url(url: str) -> tuple[str, dict]:
    """Accept the URL a Postgres host hands out and return what asyncpg needs.

    Neon and Supabase give `postgresql://...?sslmode=require`. asyncpg does not know
    `sslmode` or `channel_binding`, and their poolers break its statement cache.
    """
    if url.startswith("sqlite"):
        return url, {}
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    sslmode = query.pop("sslmode", None)
    query.pop("channel_binding", None)
    query.setdefault("prepared_statement_cache_size", "0")
    connect_args: dict = {"statement_cache_size": 0}
    if sslmode and sslmode != "disable":
        connect_args["ssl"] = "require"
    clean = urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(query), ""))
    return clean, connect_args


def make_engine(url: str) -> AsyncEngine:
    clean, connect_args = normalise_url(url)
    engine = create_async_engine(clean, connect_args=connect_args, pool_pre_ping=True)
    if clean.startswith("sqlite"):

        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragmas(conn, _):
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

    return engine


engine = make_engine(get_settings().database_url)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
