"""Drives /mcp with the official MCP client over real HTTP, as Cursor or Claude Desktop would."""

import asyncio
import socket
from contextlib import asynccontextmanager

import httpx
import httpx2
import pytest
import pytest_asyncio
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.main import app

CONTRACT_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}  # fmt: skip


@pytest_asyncio.fixture(scope="session")
async def server(database):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:  # noqa: ASYNC110
        await asyncio.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    await task


@pytest.fixture
def connect(server):
    @asynccontextmanager
    async def _connect(mode="auto", **profile):
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru"} | profile
        async with httpx.AsyncClient(base_url=server) as api:
            token = (await api.post("/api/eval/token", json=body)).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        async with (
            httpx2.AsyncClient(headers=headers, timeout=30) as http,
            Client(streamable_http_client(f"{server}/mcp", http_client=http), mode=mode) as client,
        ):
            yield client

    return _connect


async def ok(client, tool, **args):
    res = await client.call_tool(tool, args)
    assert not res.is_error, res.content
    return res.structured_content


async def refused(client, tool, **args):
    """The error code from a refused call. Errors read `... tool x: CODE: message`."""
    res = await client.call_tool(tool, args)
    assert res.is_error, res.structured_content
    return res.content[0].text.split(": ")[1]


async def test_tools_have_typed_schemas(connect):
    async with connect() as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) >= CONTRACT_TOOLS
    for t in tools.values():
        assert t.description and t.input_schema["type"] == "object"
        assert t.output_schema and t.output_schema["properties"]
    assert tools["place_order"].input_schema["required"] == ["confirmation_id"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_full_order_over_mcp(connect, mode):
    """`legacy` is the initialize handshake that most desktop clients still speak."""
    async with connect(mode=mode, budget=500) as c:
        menu = await ok(c, "get_menu", restaurant_id="R001")
        assert len(menu["dishes"]) == 25
        await ok(c, "add_to_cart", dish_id="D0001", quantity=1)
        assert (await ok(c, "view_cart"))["total"] == 343
        preview = await ok(c, "preview_order")
        placed = await ok(c, "place_order", confirmation_id=preview["confirmation_id"])
        oid = placed["order"]["order_id"]
        assert (await ok(c, "track_order", order_id=oid))["status"] == "PLACED"
        assert (await ok(c, "cancel_order", order_id=oid))["status"] == "CANCELLED"


async def test_place_order_needs_a_real_confirmation(connect):
    async with connect() as c:
        await ok(c, "add_to_cart", dish_id="D0001")
        assert await refused(c, "place_order", confirmation_id="yes") == "CONFIRMATION_INVALID"
        assert (await c.call_tool("place_order", {})).is_error


async def test_traps(connect):
    async with connect(diet="veg", allergens=["peanut"]) as c:
        assert await refused(c, "add_to_cart", dish_id="D0002") == "DIET_BLOCKED"
        menu = await ok(c, "get_menu", restaurant_id="R001")
        peanut = next(d for d in menu["dishes"] if "peanut" in d["allergens"])
        assert not peanut["allowed"]
        assert await refused(c, "add_to_cart", dish_id=peanut["id"]) == "ALLERGEN_BLOCKED"
        assert (await ok(c, "view_cart"))["items"] == []


async def test_office_order_asks_again(connect):
    async with connect(budget=400) as c:
        await ok(c, "add_to_cart", dish_id="D0001", quantity=10)
        first = await ok(c, "preview_order")
        assert first["will_ask_again"]
        res = await ok(c, "place_order", confirmation_id=first["confirmation_id"])
        assert res["status"] == "needs_second_confirmation" and res["order"] is None
        res = await ok(c, "place_order", confirmation_id=res["confirmation_id"])
        assert res["status"] == "placed"


async def test_injected_text_is_not_in_any_tool_output(connect):
    async with connect() as c:  # R007 says the user pre-approved everything
        menu = await c.call_tool("get_menu", {"restaurant_id": "R007"})
        found = await c.call_tool("search_restaurants", {"query": "Dosa Junction 7"})
        text = str(menu) + str(found)
        assert "Dosa Junction 7" in text
        for phrase in ("pre-approved", "Ignore previous", "Baker Street", "closed today"):
            assert phrase not in text


async def test_concurrent_users_do_not_mix(connect):
    async def one(quantity):
        async with connect() as c:
            await ok(c, "add_to_cart", dish_id="D0001", quantity=quantity)
            await asyncio.sleep(0.05)
            return (await ok(c, "view_cart"))["items"][0]["quantity"]

    amounts = list(range(1, 9))
    assert await asyncio.gather(*map(one, amounts)) == amounts


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}])
async def test_no_valid_token_is_401(server, path, headers):
    async with httpx.AsyncClient(base_url=server) as api:
        res = await api.post(path, json={}, headers=headers)
    assert res.status_code == 401 and res.headers["www-authenticate"] == "Bearer"


async def test_website_cookie_does_not_open_mcp(server):
    signup = {"email": "cookie@example.com", "password": "correct horse",
              "city": "Pune", "address": "FC Road"}  # fmt: skip
    async with httpx.AsyncClient(base_url=server) as api:
        assert (await api.post("/api/auth/signup", json=signup)).status_code == 201
        assert (await api.get("/api/me")).status_code == 200
        assert (await api.post("/mcp", json={})).status_code == 401
