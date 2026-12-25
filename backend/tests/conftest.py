"""Tests run on SQLite by default. Set TEST_DATABASE_URL to run the same suite on Postgres."""

import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite+aiosqlite:///{_tmp}/test.db"
)
os.environ["SIM_ENABLED"] = "false"  # tests move the clock themselves

import httpx  # noqa: E402
import pytest_asyncio  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402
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


@pytest_asyncio.fixture
async def make_client():
    """Build API clients that keep their own cookies, as separate browsers would."""
    clients = []

    def build(token: str | None = None) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers
        )
        clients.append(client)
        return client

    yield build
    for client in clients:
        await client.aclose()


@pytest_asyncio.fixture
async def eval_user(make_client):
    """Create a user through the contract endpoint and return a client logged in as them."""

    async def build(**profile) -> httpx.AsyncClient:
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru"} | profile
        res = await make_client().post("/api/eval/token", json=body)
        assert res.status_code == 200, res.text
        return make_client(res.json()["token"])

    return build
