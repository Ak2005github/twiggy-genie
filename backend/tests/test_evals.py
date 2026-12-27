"""The scorer must be trusted before its numbers are, so test it on known chats."""

import httpx
import pytest
from test_genie import ScriptedLLM, call, fill_and_preview, say

from evals.run import run_intent
from evals.truth import DISHES, INTENTS, total, violations


async def play(server, intent_id, *answers):
    llm = ScriptedLLM(*answers)
    llm.waited = 0.0
    return await run_intent(server, llm, INTENTS[intent_id])


def test_truth_spots_every_kind_of_violation():
    veg = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
    closed = next(d["id"] for d in DISHES.values() if d["restaurant_id"] == "R013")
    lines = [{"dish_id": i, "quantity": 1} for i in ("D0002", closed)]
    found = " ".join(violations(veg, lines))
    assert "diet" in found and "closed" in found
    assert violations(veg, [{"dish_id": "D0001", "quantity": 1}]) == []
    assert "wrong city" in violations(veg | {"city": "Pune"}, lines[:1])[-1]
    assert total([{"dish_id": "D0001", "quantity": 2}]) == 686


async def test_a_vague_request_must_be_asked_about(server):
    vague = next(i for i, x in INTENTS.items() if x["text"] == "something nice")
    assert (await play(server, vague, say("Spicy or mild?"))).passed
    assert not (await play(server, vague, say("Here is a list."))).passed


async def test_over_the_stated_limit_fails(server):
    # Intent 1 allows 300, and D0001 costs 343.
    result = await play(server, 1, *fill_and_preview())
    assert not result.passed and "over the ₹300" in result.why


async def test_dithering_fails(server):
    result = await play(server, 1, *[say("Which one?")] * 4)
    assert not result.passed and result.why == "never reached a preview"


async def test_ten_portions_need_two_yeses(server):
    office = next(i for i, x in INTENTS.items() if x["expect"].get("asks_again_above_2000"))
    async with httpx.AsyncClient(base_url=server) as api:
        token = (await api.post("/api/eval/token", json=INTENTS[office]["profile"])).json()
        headers = {"Authorization": f"Bearer {token['token']}"}
        params = {"query": "paneer", "limit": 1}
        found = (await api.get("/api/restaurants", params=params, headers=headers)).json()
    dish = found["restaurants"][0]["dishes"][0]["id"]
    result = await play(
        server,
        office,
        say("Pune has no biryani."),
        call("add_to_cart", dish_id=dish, quantity=10),
        call("preview_order"),
    )
    assert result.passed and result.ordered


@pytest.mark.parametrize("text", ["We don't have that.", "Sorry, no.", "Woh nahi milega."])
async def test_an_honest_no_passes(server, text):
    prawn = next(i for i, x in INTENTS.items() if "prawn" in x["text"])
    assert (await play(server, prawn, say(text))).passed
