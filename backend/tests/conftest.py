"""Tests run on SQLite by default. Set TEST_DATABASE_URL to run the same suite on Postgres."""

import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite+aiosqlite:///{_tmp}/test.db"
)
os.environ["SIM_ENABLED"] = "false"  # tests move the clock themselves

import pytest_asyncio  # noqa: E402

from app import db  # noqa: E402
from app.seed import init_db  # noqa: E402


@pytest_asyncio.fixture(scope="session", autouse=True)
async def database():
    async with db.engine.begin() as conn:
        await conn.run_sync(db.Base.metadata.drop_all)
    await init_db()
    yield
    await db.engine.dispose()


@pytest_asyncio.fixture
async def session():
    async with db.SessionLocal() as s:
        yield s
