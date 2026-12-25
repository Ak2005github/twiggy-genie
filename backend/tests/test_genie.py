"""The agent loop, with a scripted model and the real MCP server."""

import json

import httpx
import pytest
from openai import AsyncOpenAI, BadRequestError

from app.genie.agent import MAX_MODEL_CALLS, Genie, Reply, ToolUsed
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


def call(name, _raw=None, **args):
    raw = json.dumps(args) if _raw is None else _raw
    return Completion(text="", tool_calls=[ToolCall(f"call_{name}", name, raw)])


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


# --- the wire format -------------------------------------------------------


def fake_provider(*responses):
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        status, body, headers = responses[len(sent) - 1]
        return httpx.Response(status, json=body, headers=headers)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return AsyncOpenAI(api_key="x", base_url="http://llm/v1", http_client=http), sent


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


async def test_llm_waits_out_a_rate_limit():
    limited = (429, {"error": {"message": "slow down"}}, {"retry-after": "0"})
    client, sent = fake_provider(limited, (200, chat_body(content=" hi "), {}))
    out = await LLM(client, "openai/gpt-oss-120b").complete([{"role": "user", "content": "x"}], [])
    assert out.text == "hi" and out.input_tokens == 10
    assert len(sent) == 2 and "tools" not in sent[0] and sent[0]["reasoning_effort"] == "low"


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
