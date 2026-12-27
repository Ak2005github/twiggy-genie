"""The web chat endpoint, end to end apart from the model."""

import asyncio
import json
from datetime import datetime

import httpx
import pytest
from openai import RateLimitError
from test_genie import ScriptedLLM, fill_and_preview, say

from app.genie import service
from app.services.suggestions import IST, slot_for


@pytest.fixture
def scripted(monkeypatch):
    """Use the given answers for every following chat message."""

    def use(*answers):
        llm = ScriptedLLM(*answers)
        monkeypatch.setattr(service, "LLM", lambda on_wait: llm)
        return llm

    return use


async def send(client, text):
    res = await client.post("/api/genie/chat", json={"message": text})
    assert res.status_code == 200, res.text
    return parse(res.text)


def parse(body):
    out = []
    for block in body.split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out


async def test_order_across_requests_and_reload(server, eval_user, scripted):
    c = await eval_user(budget=500)
    scripted(*fill_and_preview())
    first = await send(c, "order a mysore dosa")
    kinds = [k for k, _ in first]
    assert kinds == ["tool_start", "tool", "tool_start", "tool", "preview", "reply"]
    assert (await c.get("/api/orders")).json() == []

    scripted()  # no model answers left: a yes must not need any
    second = await send(c, "yes")
    assert "placed" in dict(second)
    assert len((await c.get("/api/orders")).json()) == 1

    turns = (await c.get("/api/genie/chat")).json()["turns"]
    assert [t["text"] for t in turns] == ["order a mysore dosa", "yes"]
    assert "cnf_" not in json.dumps(first) + json.dumps(second) + json.dumps(turns)


async def test_text_is_streamed_and_new_chat_clears(server, eval_user, scripted):
    c = await eval_user()
    scripted(say("Hello there friend"))
    out = await send(c, "hi")
    assert "".join(d["text"] for k, d in out if k == "delta").strip() == "Hello there friend"
    await c.delete("/api/genie/chat")
    assert (await c.get("/api/genie/chat")).json()["turns"] == []


async def test_second_message_waits_its_turn(server, eval_user, scripted):
    c = await eval_user()
    scripted(say("one"))
    a, b = await asyncio.gather(
        c.post("/api/genie/chat", json={"message": "a"}),
        c.post("/api/genie/chat", json={"message": "b"}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_provider_failure_is_a_polite_event(server, eval_user, scripted):
    c = await eval_user()
    scripted(RuntimeError("secret detail"))
    out = await send(c, "hi")
    assert out[-1][0] == "error" and "secret" not in json.dumps(out)
    scripted(say("back"))
    assert (await send(c, "hi"))[-1][1]["text"] == "back"  # not stuck as busy


async def test_a_rate_limit_is_named_as_one(server, eval_user, scripted):
    request = httpx.Request("POST", "http://llm")
    limit = RateLimitError("x", response=httpx.Response(429, request=request), body=None)
    scripted(limit)
    out = await send(await eval_user(), "hi")
    assert "reached my limit" in out[-1][1]["message"]


async def test_usual_reaches_the_prompt(server, eval_user, scripted):
    c = await eval_user()
    scripted(*fill_and_preview())
    await send(c, "order a dosa")
    await send(c, "yes")
    llm = scripted(say("The dosa?"))
    await send(c, "my usual")
    assert "Mysore Masala Dosa (D0001) from Chaat Hub 1, 1 times" in llm.seen[0][0]["content"]
    assert (await c.get("/api/suggestions")).json()["usual"][0]["dish_id"] == "D0001"


async def test_live_events_come_from_any_client(server, eval_user):
    """A change made through REST or MCP shows up in the browser."""
    c = await eval_user()
    async with (
        httpx.AsyncClient(base_url=server, headers=c.headers, timeout=10) as web,
        web.stream("GET", "/api/events") as live,
    ):
        lines = live.aiter_lines()
        assert await anext(lines) == "event: ready"
        await web.post("/api/cart/items", json={"dish_id": "D0001"})
        preview = (await web.post("/api/orders/preview")).json()
        await web.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]})
        seen = []
        async for line in lines:
            if line.startswith("event: "):
                seen.append(line[7:])
            if seen[-1:] == ["order"]:
                break
    assert seen == ["cart", "cart", "order"]


@pytest.mark.parametrize(
    ("hour", "slot"),
    [(0, "late-night bite"), (4, "late-night bite"), (5, "breakfast"), (12, "lunch"),
     (17, "evening snack"), (20, "dinner"), (23, "late-night bite")],
)  # fmt: skip
def test_time_slots(hour, slot):
    assert slot_for(datetime(2026, 1, 1, hour, tzinfo=IST))[0] == slot


@pytest.mark.parametrize("city", ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"])
async def test_every_city_has_suggestions_within_the_rules(eval_user, city):
    c = await eval_user(city=city, diet="jain", allergens=["dairy"], budget=300)
    dishes = (await c.get("/api/suggestions")).json()["dishes"]
    assert dishes
    for d in dishes:
        assert d["allowed"] and d["price"] <= 300 and "dairy" not in d["allergens"]
    assert len({d["name"].split(" (")[0] for d in dishes}) == len(dishes)  # no repeats
