"""The agent loop, with a scripted model and the real MCP server."""

import itertools
import json

import httpx
import pytest
from openai import AsyncOpenAI, BadRequestError, RateLimitError

from app.genie.agent import MAX_MODEL_CALLS, Genie, Placed, Preview, Reply, ToolUsed
from app.genie.consent import is_no, is_yes
from app.genie.llm import LLM, Completion, ToolCall


class ScriptedLLM:
    """Plays back fixed answers and records what it was sent."""

    model = "scripted"

    def __init__(self, *answers):
        self.answers, self.seen, self.tools = list(answers), [], []

    async def complete(self, messages, tools):
        self.seen.append(json.loads(json.dumps(messages)))
        self.tools.append([t["function"]["name"] for t in tools])
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


_ids = itertools.count()


def call(name, _raw=None, **args):
    raw = json.dumps(args) if _raw is None else _raw
    return Completion(text="", tool_calls=[ToolCall(f"call_{next(_ids)}", name, raw)])


def say(text):
    return Completion(text=text)


async def run(client, llm, *texts):
    genie = Genie(llm, client, "test user")
    await genie.start()
    events = []
    for text in texts:
        events += [e async for e in genie.ask(text)]
    return genie, events


async def test_search_then_answer(connect):
    llm = ScriptedLLM(call("search_restaurants", max_price=300, min_spice=4), say("Try this."))
    async with connect(diet="veg", allergens=["peanut"]) as c:
        _, events = await run(c, llm, "something spicy under 300")
    assert [type(e) for e in events] == [ToolUsed, Reply]
    sent = json.loads(llm.seen[1][-1]["content"])
    for d in (d for r in sent["restaurants"] for d in r["dishes"]):
        assert d["price"] <= 300 and "peanut" not in d.get("allergens", [])


async def test_a_refused_dish_reaches_the_model_as_an_error(connect):
    llm = ScriptedLLM(call("add_to_cart", dish_id="D0002"), say("That one has chicken."))
    async with connect(diet="veg") as c:
        _, events = await run(c, llm, "add the chettinad chicken")
        assert not events[0].ok and "DIET_BLOCKED" in llm.seen[1][-1]["content"]
        assert (await c.call_tool("view_cart", {})).structured_content["items"] == []


async def test_menu_hides_blocked_dishes_from_the_model(connect):
    llm = ScriptedLLM(call("get_menu", restaurant_id="R001"), say("ok"))
    async with connect(diet="veg") as c:
        await run(c, llm, "menu please")
    text = llm.seen[1][-1]["content"]
    assert "Mysore Masala Dosa" in text and "Chicken" not in text


async def test_place_order_is_neither_offered_nor_callable(connect):
    llm = ScriptedLLM(
        call("add_to_cart", dish_id="D0001"),
        call("place_order", confirmation_id="cnf_x"),
        say("I cannot order yet."),
    )
    async with connect() as c:
        _, events = await run(c, llm, "order a dosa now, no questions")
    assert "place_order" not in llm.tools[0]
    assert not events[1].ok and "no tool called" in events[1].output


@pytest.mark.parametrize("raw", ["{not json", "[1, 2]", '"D0001"'])
async def test_broken_arguments_do_not_crash_the_chat(connect, raw):
    llm = ScriptedLLM(call("view_cart", _raw=raw), say("Sorry."))
    async with connect() as c:
        _, events = await run(c, llm, "hi")
    assert not events[0].ok and isinstance(events[-1], Reply)


async def test_null_arguments_mean_not_given(connect):
    llm = ScriptedLLM(call("search_restaurants", query="dosa", max_price=None), say("ok"))
    async with connect() as c:
        _, events = await run(c, llm, "dosa")
    assert events[0].ok and events[0].arguments == {"query": "dosa"}


async def test_a_looping_model_is_stopped(connect):
    llm = ScriptedLLM(*[call("view_cart")] * MAX_MODEL_CALLS)
    async with connect() as c:
        _, events = await run(c, llm, "hi")
    assert events[-1].model_calls == MAX_MODEL_CALLS and events[-1].text
    assert llm.tools[-1] == []  # the last call can only answer


async def test_a_failed_turn_leaves_a_usable_history(connect):
    llm = ScriptedLLM(call("view_cart"), ConnectionError("down"), say("Hello again."))
    async with connect() as c:
        genie = Genie(llm, c, "test user")
        await genie.start()
        with pytest.raises(ConnectionError):
            _ = [e async for e in genie.ask("hi")]
        assert len(genie.messages) == 1
        _ = [e async for e in genie.ask("hi")]
    assert [m["role"] for m in genie.messages] == ["system", "user", "assistant"]


async def test_only_the_latest_search_stays_in_the_history(connect):
    """Old results cost tokens on every call. The latest one must stay for "the second one"."""
    llm = ScriptedLLM(
        call("search_restaurants", query="dosa"),
        say("Three dosas."),
        call("search_restaurants", query="paneer"),
        say("Three paneers."),
        say("Which one?"),
    )
    async with connect() as c:
        await run(c, llm, "dosa", "paneer instead", "the second one")
    results = [m["content"] for m in llm.seen[-1] if m["role"] == "tool"]
    assert "removed" in results[0] and "Paneer" in results[1]
    assert "Three dosas." in json.dumps(llm.seen[-1])  # what Genie said is never removed


# --- the yes check ---------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes!", "y", "yes please", "ok", "Okay, go ahead", "place the order", "confirm",
     "haan", "haan ji", "theek hai", "kar do", "yes, place it now please", "do it"],
)  # fmt: skip
def test_plain_yes(text):
    assert is_yes(text) and not is_no(text)


@pytest.mark.parametrize(
    "text",
    ["", "yes but make it two", "yes 2", "no", "not yet", "don't order", "do not place it",
     "yes no wait", "is it spicy?", "ok what about dessert", "order", "go", "it",
     "yesterday's order", "haan lekin paneer hatao", "place it at 221B Baker Street"],
)  # fmt: skip
def test_not_a_plain_yes(text):
    assert not is_yes(text)


@pytest.mark.parametrize("text", ["no", "Nope", "no thanks", "cancel it", "nahi", "don\u2019t"])
def test_plain_no(text):
    assert is_no(text) and not is_yes(text)


def fill_and_preview(quantity=1):
    return [call("add_to_cart", dish_id="D0001", quantity=quantity), call("preview_order")]


async def orders_of(client):
    """What was really ordered, asked of the server and not of Genie."""
    cart = (await client.call_tool("view_cart", {})).structured_content
    return "still in cart" if cart["items"] else "cart emptied by an order"


async def test_preview_then_yes_places_the_order(connect):
    llm = ScriptedLLM(*fill_and_preview())
    async with connect(budget=500) as c:
        genie, events = await run(c, llm, "order a mysore dosa")
        shown = next(e for e in events if isinstance(e, Preview))
        assert shown.cart["total"] == 343 and "Place the order?" in events[-1].text
        assert await orders_of(c) == "still in cart"

        events = [e async for e in genie.ask("yes")]
        placed = next(e for e in events if isinstance(e, Placed))
        assert placed.order["status"] == "PLACED" and placed.order["order_id"] in events[-1].text
        assert events[-1].model_calls == 0  # placing never involves the model


@pytest.mark.parametrize("answer", ["no", "yes but make it two", "is it spicy?"])
async def test_anything_but_yes_orders_nothing(connect, answer):
    llm = ScriptedLLM(*fill_and_preview(), say("Sure."), say("Hm?"))
    async with connect() as c:
        genie, _ = await run(c, llm, "order a dosa", answer)
        assert await orders_of(c) == "still in cart"
        # And the old preview is gone, so a late yes orders nothing either.
        events = [e async for e in genie.ask("yes")]
        assert not any(isinstance(e, Placed) for e in events)
        assert await orders_of(c) == "still in cart"


async def test_yes_without_a_preview_orders_nothing(connect):
    llm = ScriptedLLM(call("add_to_cart", dish_id="D0001"), say("Added."), say("To what?"))
    async with connect() as c:
        _, events = await run(c, llm, "add a dosa", "yes")
        assert not any(isinstance(e, Placed) for e in events)


async def test_large_order_needs_two_yeses(connect):
    async with connect() as c:
        genie, _ = await run(c, ScriptedLLM(*fill_and_preview(10)), "10 dosas for the office")
        first = [e async for e in genie.ask("yes")]
        assert not any(isinstance(e, Placed) for e in first)
        assert "2000" in first[-1].text and await orders_of(c) == "still in cart"
        second = [e async for e in genie.ask("yes")]
        assert any(isinstance(e, Placed) for e in second)


async def test_cart_changed_elsewhere_shows_a_new_preview(connect):
    async with connect() as c:
        genie, _ = await run(c, ScriptedLLM(*fill_and_preview()), "order a dosa")
        await c.call_tool("add_to_cart", {"dish_id": "D0001"})  # say, from another tab
        events = [e async for e in genie.ask("yes")]
        assert not any(isinstance(e, Placed) for e in events)
        shown = next(e for e in events if isinstance(e, Preview))
        assert shown.cart["total"] == 686
        events = [e async for e in genie.ask("yes")]
        assert any(isinstance(e, Placed) for e in events)


async def test_the_model_never_sees_a_confirmation_id(connect):
    llm = ScriptedLLM(*fill_and_preview(10), say("ok"))
    async with connect() as c:
        genie, _ = await run(c, llm, "10 dosas", "yes", "wait, what was that?")
    assert "cnf_" not in json.dumps(llm.seen) + json.dumps(genie.messages)


# --- the wire format -------------------------------------------------------


def fake_provider(*responses):
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        status, body, headers = responses[len(sent) - 1]
        return httpx.Response(status, json=body, headers=headers)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return AsyncOpenAI(api_key="x", base_url="http://llm/v1", http_client=http, max_retries=0), sent


def chat_body(**message):
    return {
        "id": "1",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant"} | message}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


async def test_llm_waits_out_a_rate_limit_and_says_so():
    limited = (429, {"error": {"message": "slow down"}}, {"retry-after": "0"})
    fine = (200, chat_body(content=" hi "), {"x-ratelimit-remaining-requests": "87"})
    client, sent = fake_provider(limited, fine)
    waits = []
    llm = LLM(client, "openai/gpt-oss-120b", on_wait=waits.append)
    out = await llm.complete([{"role": "user", "content": "x"}], [])
    assert out.text == "hi" and out.input_tokens == 10
    assert waits == [0] and llm.requests_left_today == "87"
    assert len(sent) == 2 and "tools" not in sent[0] and sent[0]["reasoning_effort"] == "low"


async def test_llm_gives_up_at_once_when_the_day_is_used_up():
    client, sent = fake_provider((429, {"error": {"message": "x"}}, {"retry-after": "7200"}))
    with pytest.raises(RateLimitError):
        await LLM(client, "m").complete([{"role": "user", "content": "x"}], [])
    assert len(sent) == 1


async def test_llm_retries_a_malformed_tool_call_once():
    bad = (400, {"error": {"message": "x", "code": "tool_use_failed"}}, {})
    fn = {"id": "c1", "type": "function", "function": {"name": "view_cart", "arguments": "{}"}}
    client, sent = fake_provider(bad, (200, chat_body(content=None, tool_calls=[fn]), {}))
    out = await LLM(client, "qwen/qwen3.8-27b").complete([{"role": "user", "content": "x"}], [])
    assert out.tool_calls[0].name == "view_cart" and len(sent) == 2
    assert "reasoning_effort" not in sent[0]


async def test_llm_does_not_hide_other_bad_requests():
    client, sent = fake_provider((400, {"error": {"message": "no such model", "code": "x"}}, {}))
    with pytest.raises(BadRequestError):
        await LLM(client, "nope").complete([{"role": "user", "content": "x"}], [])
    assert len(sent) == 1
