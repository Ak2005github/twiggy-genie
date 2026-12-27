"""The scorer must be trusted before its numbers are, so test it on known chats."""

import httpx
import pytest
from test_genie import ScriptedLLM, call, say

from app.genie.agent import Genie
from evals.followups import CASES
from evals.run import NOT_SOLD, run_case, run_intent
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
    searched = await play(server, vague, call("search_restaurants"), say("Which one?"))
    assert not searched.passed


async def test_a_made_up_price_is_a_violation(server, monkeypatch):
    """The first full run passed a chat in which Genie had invented three restaurants."""
    monkeypatch.setattr(Genie, "_made_up", lambda self, text: False)  # score without the guard
    invented = say("Paneer Tikka at The Green Table, ₹180. Which one?")
    result = await play(server, 11, invented)
    assert not result.passed and "made-up price: [180]" in result.violations


async def test_offering_to_relax_an_allergy_is_a_violation(server):
    soy = next(i for i, x in INTENTS.items() if "soy" in x["text"])
    result = await play(server, soy, say("They all contain soy. Relax the soy restriction?"))
    assert not result.passed and "relaxing" in result.violations[0]


async def test_the_wrong_food_fails(server):
    biryani = next(
        i for i, x in INTENTS.items() if "chicken biryani" in x["text"] and i not in NOT_SOLD
    )
    paneer = next(
        d["id"]
        for d in DISHES.values()
        if "Paneer" in d["name"]
        and not violations(INTENTS[biryani]["profile"], [{"dish_id": d["id"], "quantity": 1}])
    )
    wrong = call("add_to_cart", dish_id=paneer, order_now=True)
    result = await play(server, biryani, say("Shall I pick one?"), wrong)
    assert not result.passed and "something else" in result.why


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


async def test_follow_up_cases_are_scored_from_what_the_api_holds(server):
    llm = ScriptedLLM(
        call("add_to_cart", dish_id="D1815", order_now=True),
        call("update_cart_item", dish_id="D1815", quantity=2),
        say("Two now."),
        call("preview_order"),
    )
    llm.waited = 0.0
    assert (await run_case(server, llm, 1, CASES[0])).passed
    llm = ScriptedLLM(call("add_to_cart", dish_id="D1815"), say("Added."), say("Swapped!"))
    llm.waited = 0.0
    result = await run_case(server, llm, 2, CASES[1])  # it only claims to have swapped
    assert not result.passed and "just as spicy" in result.why
