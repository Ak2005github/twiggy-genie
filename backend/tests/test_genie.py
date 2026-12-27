"""The agent loop, with a scripted model and the real MCP server."""

import itertools
import json

import httpx
import pytest
from openai import APIError, AsyncOpenAI, BadRequestError, RateLimitError

from app.config import Settings
from app.genie.agent import (
    MAX_MODEL_CALLS,
    PROMPT,
    Delta,
    Dishes,
    Genie,
    Placed,
    Preview,
    Reply,
    Retract,
    ToolStarted,
    ToolUsed,
)
from app.genie.choice import picked, too_vague
from app.genie.consent import is_no, is_yes
from app.genie.language import language_of
from app.genie.leaks import without_leaks
from app.genie.llm import LLM, Completion, ToolCall, _adapt
from app.genie.service import _trim
from app.genie.spoken import allowed, avoided, price_limit


class ScriptedLLM:
    """Plays back fixed answers and records what it was sent."""

    model = "scripted"

    def __init__(self, *answers):
        self.answers, self.seen, self.tools = list(answers), [], []

    async def stream(self, messages, tools):
        self.seen.append(json.loads(json.dumps(messages)))
        self.tools.append([t["function"]["name"] for t in tools])
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        for word in answer.text.split(" ") if answer.text else []:
            yield word + " "
        yield answer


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


def tools_used(events):
    return [e for e in events if isinstance(e, ToolUsed)]


async def test_search_then_answer(connect):
    llm = ScriptedLLM(call("search_restaurants", max_price=300, min_spice=4), say("Try this."))
    async with connect(diet="veg", allergens=["peanut"]) as c:
        _, events = await run(c, llm, "something spicy under 300")
    assert [type(e) for e in events] == [ToolStarted, ToolUsed, Delta, Dishes, Reply]
    sent = json.loads(llm.seen[1][-1]["content"])["dishes_shown_to_user"]
    assert sent == events[-2].dishes  # the user and the model see the same numbered list
    assert [d["number"] for d in sent] == [1, 2, 3, 4, 5]
    for d in sent:
        assert d["price"] <= 300 and "peanut" not in d.get("allergens", [])


async def test_a_refused_dish_reaches_the_model_as_an_error(connect):
    llm = ScriptedLLM(call("add_to_cart", dish_id="D0002"), say("That one has chicken."))
    async with connect(diet="veg") as c:
        _, events = await run(c, llm, "add the chettinad chicken")
        assert not tools_used(events)[0].ok and "DIET_BLOCKED" in llm.seen[1][-1]["content"]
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
    assert not tools_used(events)[1].ok and "no tool called" in tools_used(events)[1].output


@pytest.mark.parametrize("raw", ["{not json", "[1, 2]", '"D0001"'])
async def test_broken_arguments_do_not_crash_the_chat(connect, raw):
    llm = ScriptedLLM(call("view_cart", _raw=raw), say("Sorry."))
    async with connect() as c:
        _, events = await run(c, llm, "hi")
    assert not tools_used(events)[0].ok and isinstance(events[-1], Reply)


async def test_null_arguments_mean_not_given(connect):
    llm = ScriptedLLM(call("search_restaurants", query="dosa", max_price=None), say("ok"))
    async with connect() as c:
        _, events = await run(c, llm, "dosa")
    assert tools_used(events)[0].ok and tools_used(events)[0].arguments == {"query": "dosa"}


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


async def test_every_tool_offered_to_the_model_has_a_parameter(connect):
    """Groq refused the empty calls that a small model wrote for tools without any."""
    async with connect() as c:
        genie, _ = await run(c, ScriptedLLM())
        for t in genie.tools:
            assert t["function"]["parameters"]["properties"], t["function"]["name"]
        llm = ScriptedLLM(call("view_cart", go=True), say("Empty."))
        _, events = await run(c, llm, "cart?")
    assert tools_used(events)[0].ok and tools_used(events)[0].arguments == {}


async def test_order_now_shows_one_preview_for_all_added_dishes(connect):
    both = Completion(
        text="",
        tool_calls=[
            ToolCall("a", "add_to_cart", '{"dish_id": "D0001", "order_now": true}'),
            ToolCall("b", "add_to_cart", '{"dish_id": "D0003", "order_now": true}'),
        ],
    )
    async with connect() as c:
        genie, events = await run(c, ScriptedLLM(both), "order a dosa and an upma")
        previews = [e for e in events if isinstance(e, Preview)]
        assert len(previews) == 1 and len(previews[0].cart["items"]) == 2
        assert events[-1].model_calls == 1
        assert await orders_of(c) == "still in cart"
        assert any(isinstance(e, Placed) for e in [e async for e in genie.ask("yes")])


async def test_order_now_on_a_refused_dish_previews_nothing(connect):
    refused = call("add_to_cart", dish_id="D0002", order_now=True)
    async with connect(diet="veg") as c:
        genie, events = await run(c, ScriptedLLM(refused, say("It has chicken.")), "order it")
    assert not any(isinstance(e, Preview) for e in events) and genie.pending is None


# --- what the user says in the chat ----------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("no peanuts please", {"peanut"}),
        ("I'm allergic to soy and dairy", {"soy", "dairy"}),
        ("without egg, peanuts or tree nuts", {"egg", "peanut", "tree_nut"}),
        ("something gluten free", {"gluten"}),
        ("I have a nut allergy", {"peanut", "tree_nut"}),
        ("no onions", set()),
        ("no, the second one", set()),
        ("paneer and cheese", set()),
    ],
)
def test_allergens_said_in_the_chat(text, expected):
    assert avoided([text]) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("under 300", 300),
        ("below ₹1,500 total", 1500),
        ("Kuch halka, 200 ke andar", 200),
        ("within 30 minutes", None),
        ("under 300 that arrives within 30 min", 300),
        ("10 plates under 200 each", None),
        ("make it 2", None),
    ],
)
def test_price_limits_said_in_the_chat(text, expected):
    assert price_limit([text]) == expected


async def test_an_allergy_only_said_in_the_chat_still_blocks(connect):
    """The profile has no allergies here. D0003 has gluten and tree nuts."""
    llm = ScriptedLLM(
        call("search_restaurants", query="upma"),
        call("add_to_cart", dish_id="D0003", order_now=True),
        say("That one has nuts."),
    )
    async with connect() as c:
        genie, events = await run(c, llm, "I am allergic to nuts. Order an upma")
        assert "tree_nut" in tools_used(events)[0].arguments["exclude_allergens"]
        assert "asked to avoid" in tools_used(events)[1].output
        assert genie.pending is None
        assert (await c.call_tool("view_cart", {})).structured_content["items"] == []


async def test_going_over_a_stated_limit_needs_the_user(connect):
    order = call("add_to_cart", dish_id="D0001", order_now=True)  # ₹343
    llm = ScriptedLLM(order, say("It is over your limit. Still want it?"), call("preview_order"))
    async with connect() as c:
        genie, events = await run(c, llm, "order a dosa under 300")
        assert genie.pending is None and "above the ₹300" in tools_used(events)[-1].output
        events = [e async for e in genie.ask("that is okay, order it")]
        shown = next(e for e in events if isinstance(e, Preview))
        assert shown.reasons == ["The total of ₹343 is above the ₹300 you asked for."]


async def test_the_model_cannot_go_over_the_limit_by_trying_again(connect):
    order = call("add_to_cart", dish_id="D0001", order_now=True)
    llm = ScriptedLLM(order, call("preview_order"), say("It is over your limit."))
    async with connect() as c:
        genie, events = await run(c, llm, "order a dosa under 300")
    assert genie.pending is None and not any(isinstance(e, Preview) for e in events)


def test_a_long_chat_never_forgets_an_allergy():
    chat = [{"role": "user", "content": "I am allergic to soy"}]
    for n in range(60):
        chat += [{"role": "user", "content": f"{n}"}, {"role": "assistant", "content": "ok"}]
    kept = _trim(chat)
    assert len(kept) < 50 and kept[0]["content"] == "I am allergic to soy"


async def test_invented_dishes_are_taken_back(connect):
    llm = ScriptedLLM(
        say("Paneer Tikka from The Green Table, ₹180."),
        call("search_restaurants", query="paneer"),
        say("Which one would you like?"),
    )
    async with connect() as c:
        genie, events = await run(c, llm, "jain food")
    kinds = [type(e) for e in events]
    assert kinds.index(Retract) < kinds.index(ToolUsed) < kinds.index(Dishes)
    assert events[-1].text == "Which one would you like?"
    assert "Green Table" not in json.dumps(genie.messages)
    assert "Note from the app" not in json.dumps(genie.messages)


async def test_repeating_a_search_filter_is_not_inventing(connect):
    llm = ScriptedLLM(call("search_restaurants", max_price=310), say("All under ₹310. Which one?"))
    async with connect() as c:
        _, events = await run(c, llm, "something cheap")
    assert not any(isinstance(e, Retract) for e in events)


async def test_a_model_that_keeps_inventing_is_cut_off(connect):
    async with connect() as c:
        _, events = await run(c, ScriptedLLM(say("Only ₹180!"), say("Only ₹170!")), "food")
    assert "₹" not in events[-1].text


@pytest.mark.parametrize("ref", ["2", 2, "name", "digits", "id"])
async def test_ways_a_model_refers_to_a_listed_dish(connect, ref):
    """Qwen kept sending "0505" for D0505 until the turn ran out."""
    async with connect() as c:
        genie, events = await run(
            c, ScriptedLLM(call("search_restaurants", query="dosa"), say("Which?")), "dosa"
        )
        second = next(e for e in events if isinstance(e, Dishes)).dishes[1]
        ways = {"name": second["name"], "digits": second["id"][1:], "id": second["id"]}
        genie.llm = ScriptedLLM(call("add_to_cart", dish_id=ways.get(ref, ref)), say("Added."))
        _ = [e async for e in genie.ask("the second one")]
        items = (await c.call_tool("view_cart", {})).structured_content["items"]
    if ref == "name":  # two listed dishes may share a name
        assert items[0]["name"] == second["name"]
    else:
        assert items[0]["dish_id"] == second["id"]


async def test_repeating_a_failed_call_ends_the_turn(connect):
    llm = ScriptedLLM(*[call("add_to_cart", dish_id="nonsense")] * 6)
    async with connect() as c:
        _, events = await run(c, llm, "add it")
    assert events[-1].model_calls == 2 and "another way" in events[-1].text


async def test_a_tool_call_written_as_text_is_not_shown(connect):
    async with connect() as c:
        _, events = await run(c, ScriptedLLM(say("<tool_call> <function=add_to_cart>")), "add it")
    assert "<" not in events[-1].text


async def test_a_swap_is_one_step(connect):
    swap = call("add_to_cart", dish_id="D0001", instead_of="D0003")
    async with connect() as c:
        await c.call_tool("add_to_cart", {"dish_id": "D0003"})
        _, events = await run(c, ScriptedLLM(swap, say("")), "swap the upma for a dosa")
        items = (await c.call_tool("view_cart", {})).structured_content["items"]
    assert [i["dish_id"] for i in items] == ["D0001"]
    assert events[-1].text == "Your cart now has 1 x Mysore Masala Dosa, ₹343 in total."


async def test_a_refused_swap_keeps_the_old_dish(connect):
    swap = call("add_to_cart", dish_id="D0002", instead_of="D0003")  # has chicken
    async with connect(diet="veg") as c:
        await c.call_tool("add_to_cart", {"dish_id": "D0003"})
        await run(c, ScriptedLLM(swap, say("That has chicken.")), "swap it")
        items = (await c.call_tool("view_cart", {})).structured_content["items"]
    assert [i["dish_id"] for i in items] == ["D0003"]


async def test_the_list_is_not_repeated_in_the_text(connect):
    async with connect() as c:
        genie, _ = await run(c, ScriptedLLM())
        genie.llm = ScriptedLLM(
            call("search_restaurants", query="dosa"),
            say("1. Mysore Masala Dosa 2. Masala Dosa (Combo) 3. Masala Dosa (Large) Which one?"),
        )
        events = [e async for e in genie.ask("dosa")]
    names = [d["name"] for d in next(e for e in events if isinstance(e, Dishes)).dishes]
    assert events[-1].text == "Which one would you like?", names


# --- looking or choosing ---------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["order it", "the second one", "number 3", "2", "yes", "add the idli", "you choose",
     "pehla wala order kar do", "doosra wala", "kadai paneer", "10 dosas for the office",
     "swap it for something mild", "mangwa do", "पहला वाला", "I'll have that", "get me lunch"],
)  # fmt: skip
def test_the_user_has_picked(text):
    assert picked([text], "Kadai Paneer (Regular)")


@pytest.mark.parametrize(
    "text",
    ["peanut bhi chalega and price ka koi cap nhi hai", "something spicy", "show me more",
     "timepass khana hai, lite hona chahiye shaam ke hisab se", "is it very hot?",
     "what about paneer", "30 minutes is fine", "200 ke andar", "cheaper please",
     "kuch aur dikhao"],
)  # fmt: skip
def test_the_user_is_still_looking(text):
    assert not picked([text], "Kadai Paneer (Regular)")


async def test_loosening_the_search_does_not_put_a_dish_on_the_bill(connect):
    """A real chat: "peanut bhi chalega and price ka koi cap nhi hai" ended in a preview."""
    llm = ScriptedLLM(
        call("search_restaurants", course="light", max_price=500),
        say("Kaunsa chahiye?"),
        call("search_restaurants", course="light"),
        call("add_to_cart", dish_id="D0020", order_now=True),
        say("Yeh aur options hain."),
    )
    async with connect(diet="veg", allergens=["peanut"], budget=500) as c:
        genie, _ = await run(c, ScriptedLLM())
        genie.llm, genie.allergens, genie.budget = llm, {"peanut"}, 500
        first = [e async for e in genie.ask("timepass khana hai, lite hona chahiye")]
        second = [e async for e in genie.ask("peanut bhi chalega and price ka koi cap nhi hai")]
        cart = (await c.call_tool("view_cart", {})).structured_content
    assert "max_price" not in tools_used(first)[0].arguments  # the budget is not a search limit
    assert not any(isinstance(e, Preview) for e in second) and cart["items"] == []
    a = next(e for e in first if isinstance(e, Dishes)).dishes
    b = next(e for e in second if isinstance(e, Dishes)).dishes
    assert not {d["id"] for d in a} & {d["id"] for d in b}  # new options, not the same five
    system = llm.seen[-1][0]["content"]
    assert "Hinglish" in system and "peanut is fine, but it is an allergy" in system


@pytest.mark.parametrize(
    ("text", "vague"),
    [("something nice", True), ("I'm hungry", True), ("order something good please", True),
     ("kuch accha khana hai", True), ("something spicy", False), ("surprise me", False),
     ("a dessert", False), ("kuch teekha", False), ("2", False), ("", False)],
)  # fmt: skip
def test_too_vague(text, vague):
    assert too_vague(text) == vague


async def test_a_vague_start_gets_one_question_and_then_dishes(connect):
    """On the live site Gemini answered "something nice" with a list."""
    llm = ScriptedLLM(call("search_restaurants"), say("Spicy or light?"),
                      call("search_restaurants"), say("Which one?"))  # fmt: skip
    async with connect() as c:
        genie, first = await run(c, llm, "something nice")
        assert not any(isinstance(e, Dishes) for e in first)
        assert first[-1].text == "Spicy or light?"
        second = [e async for e in genie.ask("anything good")]  # asked once, so now act
    assert any(isinstance(e, Dishes) for e in second)


# What Gemini really wrote on the live site.
LEAKED = (
    'The user said "something nice", which is too vague to search.\nRule: "Too vague to search, '
    "like 'something nice', or 'make it two' with an empty cart: ask one short question. Do not "
    'search yet."What kind of food are you in the mood for tonight?'
)


async def test_private_reasoning_never_reaches_the_user(connect):
    async with connect() as c:
        genie, events = await run(c, ScriptedLLM(say(LEAKED)), "something nice")
    assert events[-1].text == "What kind of food are you in the mood for tonight?"
    assert not any(isinstance(e, Delta) for e in events)  # not even for a moment
    assert "Rule:" not in json.dumps(genie.messages[1:])


async def test_a_reply_that_is_all_reasoning_becomes_a_question(connect):
    async with connect() as c:
        _, events = await run(c, ScriptedLLM(say("The user wants food. Rule: ask.")), "hi there")
    assert events[-1].text.startswith("What do you feel like eating?")


@pytest.mark.parametrize(
    "text",
    ["Here are some spicy options under ₹300. Which one would you like?",
     "Your cart has 2 items from Sweet Corner 85, totaling ₹544.",
     "Sorry, Pune has no biryani. Would you like North Indian food instead?",
     "Peanut aapke profile mein allergy hai. Inmein se kaunsa chahiye?"],
)  # fmt: skip
def test_normal_replies_are_left_alone(text):
    assert without_leaks(text, PROMPT) == text


async def test_normal_replies_still_stream(connect):
    text = "Here are some spicy options. Which one would you like to have today?"
    async with connect() as c:
        _, events = await run(c, ScriptedLLM(say(text)), "spicy please")
    pieces = [e.text for e in events if isinstance(e, Delta)]
    assert len(pieces) > 3 and "".join(pieces).strip() == text


async def test_a_forgotten_filter_is_put_back(connect):
    """Qwen searched with no filter at all, and showed Paneer Butter Masala for "lite"."""
    llm = ScriptedLLM(call("search_restaurants"), say("Kaunsa?"))
    async with connect(diet="veg") as c:
        _, events = await run(c, llm, "timepass khana hai, lite hona chahiye")
    dishes = next(e for e in events if isinstance(e, Dishes)).dishes
    assert all(d["name"].startswith(("Idli Sambar", "Rava Upma")) for d in dishes)


async def test_a_profile_allergy_is_explained_even_if_the_model_forgets(connect):
    async with connect(allergens=["peanut"]) as c:
        genie, _ = await run(c, ScriptedLLM())
        genie.allergens = {"peanut"}
        for text, expected in (
            ("peanuts are fine too", "allergy to peanut"),
            ("peanut bhi chalega aur price ka limit nahi hai", "peanut ki allergy"),
        ):
            genie.llm = ScriptedLLM(say("Here you go."))
            assert expected in [e async for e in genie.ask(text)][-1].text


async def test_more_options_until_there_are_none(connect):
    async with connect() as c:
        genie, _ = await run(c, ScriptedLLM())
        seen: list[str] = []
        for text in ["dosa", *["show me more"] * 20]:
            genie.llm = ScriptedLLM(call("search_restaurants", query="dosa"), say("Which?"))
            events = [e async for e in genie.ask(text)]
            shown = [d["id"] for e in events if isinstance(e, Dishes) for d in e.dishes]
            if not shown:
                break
            seen += shown
    assert len(seen) == len(set(seen)) > 10
    assert "shown already" in tools_used(events)[0].output


@pytest.mark.parametrize(("course", "kinds"), [("main", 5), ("light", 2)])
async def test_a_list_leads_with_different_dishes(connect, course, kinds):
    """Four of five light dishes were Idli Sambar. Bengaluru sells two kinds of light dish."""
    llm = ScriptedLLM(call("search_restaurants", course=course), say("Which?"))
    async with connect(diet="veg") as c:
        _, events = await run(c, llm, "show me dishes")
    dishes = next(e for e in events if isinstance(e, Dishes)).dishes
    assert len({d["name"].split(" (")[0] for d in dishes[:kinds]}) == kinds


async def test_cheapest_first_means_cheapest_first(connect):
    llm = ScriptedLLM(call("search_restaurants", sort="price"), say("Which?"))
    async with connect() as c:
        _, events = await run(c, llm, "cheapest food")
    prices = [d["price"] for d in next(e for e in events if isinstance(e, Dishes)).dishes]
    assert prices == sorted(prices)


@pytest.mark.parametrize(
    ("texts", "language"),
    [
        (["something spicy"], "English"),
        (["timepass khana hai, lite hona chahiye shaam ke hisab se"], "Hinglish"),
        (["kuch teekha khana hai", "yes"], "Hinglish"),
        (["कुछ तीखा खाना है", "2"], "Hindi"),
        (["kuch teekha khana hai", "show me something else"], "English"),
        (["kuch teekha khana hai", "Order number 3, Rava Upma", "More options"], "Hinglish"),
    ],
)
def test_language(texts, language):
    assert language_of(texts) == language


async def test_code_answers_in_hinglish_too(connect):
    llm = ScriptedLLM(call("add_to_cart", dish_id="D0001", order_now=True))
    async with connect() as c:
        _, events = await run(c, llm, "mujhe ek masala dosa order karna hai")
    assert events[-1].text.endswith("Order kar dein?")


def test_a_limit_or_a_chat_allergy_can_be_taken_back():
    assert price_limit(["under 300", "price ka koi cap nhi hai"]) is None
    assert price_limit(["under 300", "no price limit", "ok under 500"]) == 500
    assert avoided(["no peanuts", "peanut bhi chalega"]) == set()
    assert avoided(["no peanuts and no soy", "soy is fine"]) == {"peanut"}
    assert allowed("peanuts are fine") == {"peanut"} and allowed("that is fine") == set()


# --- the yes check ---------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes!", "y", "yes please", "ok", "Okay, go ahead", "place the order", "confirm",
     "haan", "haan ji", "theek hai", "kar do", "yes, place it now please", "do it",
     "हाँ", "हाँ जी, कर दो", "ठीक है।"],
)  # fmt: skip
def test_plain_yes(text):
    assert is_yes(text) and not is_no(text)


@pytest.mark.parametrize(
    "text",
    ["", "yes but make it two", "yes 2", "no", "not yet", "don't order", "do not place it",
     "yes no wait", "is it spicy?", "ok what about dessert", "order", "go", "it",
     "yesterday's order", "haan lekin paneer hatao", "हाँ लेकिन दो", "नहीं", "yes/no",
     "ji nahi", "place it at 221B Baker Street"],
)  # fmt: skip
def test_not_a_plain_yes(text):
    assert not is_yes(text)


@pytest.mark.parametrize(
    "text", ["no", "Nope", "no thanks", "cancel it", "nahi", "नहीं", "don\u2019t"]
)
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
    """Answers each request with the next (status, body, headers). A list body is a stream."""
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        status, body, headers = responses[len(sent) - 1]
        if isinstance(body, list):
            text = "".join(f"data: {json.dumps(c)}\n\n" for c in body) + "data: [DONE]\n\n"
            headers = {"content-type": "text/event-stream"} | headers
            return httpx.Response(status, text=text, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return AsyncOpenAI(api_key="x", base_url="http://llm/v1", http_client=http, max_retries=0), sent


def chunk(usage=None, **delta):
    choices = [] if usage else [{"index": 0, "delta": delta, "finish_reason": None}]
    base = {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m"}
    return base | {"choices": choices, "usage": usage}


USAGE = chunk(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
HI = [chunk(content="Hel"), chunk(content="lo"), USAGE]


def limited(seconds):
    return 429, {"error": {"message": "slow down"}}, {"retry-after": str(seconds)}


async def ask_llm(client, models, **options):
    llm = LLM(client, models, **options)
    return llm, [p async for p in llm.stream([{"role": "user", "content": "x"}], [])]


async def test_text_is_streamed():
    client, sent = fake_provider((200, HI, {"x-ratelimit-remaining-requests": "87"}))
    llm, out = await ask_llm(client, ["openai/gpt-oss-120b"])
    assert out[:2] == ["Hel", "lo"] and out[2].text == "Hello" and out[2].input_tokens == 10
    assert llm.requests_left_today == "87"
    assert "tools" not in sent[0] and sent[0]["reasoning_effort"] == "low"


async def test_tool_calls_are_joined_from_pieces():
    def part(**fn):
        return {"index": 0, "function": fn}

    pieces = [
        chunk(tool_calls=[part(name="add_to_cart", arguments="") | {"id": "c1"}]),
        chunk(tool_calls=[part(arguments='{"dish_')]),
        chunk(tool_calls=[part(arguments='id": "D0001"}')]),
        USAGE,
    ]
    client, _ = fake_provider((200, pieces, {}))
    _, out = await ask_llm(client, ["m"])
    assert out[-1].tool_calls == [ToolCall("c1", "add_to_cart", '{"dish_id": "D0001"}')]


async def test_a_rate_limited_model_hands_over_to_the_next():
    client, sent = fake_provider(limited(20), (200, HI, {}), (200, HI, {}))
    waits = []
    llm, out = await ask_llm(client, ["big", "small"], on_wait=waits.append)
    assert [s["model"] for s in sent] == ["big", "small"] and out[-1].model == "small"
    # And it is remembered: the next request does not try the limited model again.
    _ = [p async for p in llm.stream([{"role": "user", "content": "x"}], [])]
    assert sent[2]["model"] == "small" and waits == []


async def test_waits_only_when_every_model_is_limited():
    client, sent = fake_provider(limited(0.2), limited(0.1), (200, HI, {}))
    waits = []
    _, out = await ask_llm(client, ["big", "small"], on_wait=waits.append)
    assert [s["model"] for s in sent] == ["big", "small", "small"]
    assert len(waits) == 1 and out[-1].text == "Hello"


async def test_gives_up_at_once_when_the_day_is_used_up():
    client, sent = fake_provider(limited(7200), limited(7200))
    with pytest.raises(RateLimitError):
        await ask_llm(client, ["big", "small"])
    assert len(sent) == 2


MALFORMED = [
    (400, {"error": {"message": "x", "code": "tool_use_failed"}}, {}),
    # What Groq really sent during the first eval run, inside a stream that began with a 200.
    (200, [{"error": {"message": "Failed to parse tool call arguments as JSON"}}], {}),
]


@pytest.mark.parametrize("bad", MALFORMED)
async def test_a_malformed_tool_call_is_tried_again(bad):
    client, sent = fake_provider(bad, (200, HI, {}))
    _, out = await ask_llm(client, ["qwen/qwen3.8-27b"])
    assert out[-1].text == "Hello" and len(sent) == 2 and sent[0]["reasoning_effort"] == "none"


async def test_malformed_tool_calls_do_not_loop_forever():
    client, sent = fake_provider(*[MALFORMED[1]] * 5)
    with pytest.raises(APIError):
        await ask_llm(client, ["m"])
    assert len(sent) == 3


async def test_other_bad_requests_are_not_hidden():
    client, sent = fake_provider((400, {"error": {"message": "no such model", "code": "x"}}, {}))
    with pytest.raises(BadRequestError):
        await ask_llm(client, ["nope"])
    assert len(sent) == 1


def test_backup_models_come_last_and_use_their_own_provider(monkeypatch):
    settings = Settings(
        groq_api_key="a", llm_models="big, small", backup_llm_api_key="b", backup_llm_models="other"
    )
    monkeypatch.setattr("app.genie.llm.get_settings", lambda: settings)
    llm = LLM()
    assert llm.models == ["big", "small", "other"]
    assert llm._clients["big"] is llm._clients["small"] is not llm._clients["other"]
    assert "googleapis" in str(llm._clients["other"].base_url)
    assert LLM(models=["big"]).models == ["big"]  # evals measure exactly one model


SIGNATURE = {"google": {"thought_signature": "sig-1"}}


async def test_gemini_calls_keep_their_signature_and_do_not_merge():
    def part(id_, name, **more):
        return {"index": 0, "id": id_, "function": {"name": name, "arguments": "{}"}} | more

    pieces = [chunk(tool_calls=[part("a", "view_cart", extra_content=SIGNATURE)]),
              chunk(tool_calls=[part("b", "preview_order")]), USAGE]  # fmt: skip
    client, _ = fake_provider((200, pieces, {}))
    _, out = await ask_llm(client, ["gemini-3.5-flash-lite"])
    calls = out[-1].tool_calls
    assert [(c.name, c.extra) for c in calls] == [("view_cart", SIGNATURE), ("preview_order", None)]


def test_each_provider_gets_its_own_dialect():
    def history(**extra):
        fn = {"name": "view_cart", "arguments": "{}"}
        return [{"role": "assistant", "tool_calls": [{"id": "a", "function": fn} | extra]}]

    tool = {"function": {"name": "t", "parameters": {"type": "object", "properties": {
        "n": {"type": ["integer", "null"], "exclusiveMinimum": 0, "description": "d"},
        "s": {"type": ["string", "null"], "enum": ["x", None]}}}}}  # fmt: skip

    def call_in(model, messages):
        return _adapt({"messages": messages, "tools": [tool]}, model)

    signed = history(extra_content=SIGNATURE)
    groq = call_in("openai/gpt-oss-120b", signed)
    assert "extra_content" not in groq["messages"][0]["tool_calls"][0] and groq["tools"] == [tool]
    gemini = call_in("gemini-3.5-flash-lite", signed)
    assert gemini["messages"][0]["tool_calls"][0]["extra_content"] == SIGNATURE
    assert gemini["tools"][0]["function"]["parameters"]["properties"] == {
        "n": {"type": "integer", "description": "d"}, "s": {"type": "string", "enum": ["x"]},
    }  # fmt: skip
    from_groq = call_in("gemini-3.5-flash-lite", history())["messages"][0]["tool_calls"][0]
    assert "skip_thought" in from_groq["extra_content"]["google"]["thought_signature"]


@pytest.mark.parametrize("status", [401, 404, 500, 503])
async def test_a_broken_provider_hands_over_to_the_next(status):
    broken = (status, {"error": {"message": "x"}}, {})
    client, sent = fake_provider(broken, (200, HI, {}))
    _, out = await ask_llm(client, ["big", "other"])
    assert [s["model"] for s in sent] == ["big", "other"] and out[-1].text == "Hello"


async def test_every_provider_broken_is_an_error_and_not_a_loop():
    broken = (401, {"error": {"message": "x"}}, {})
    client, sent = fake_provider(*[broken] * 4)
    with pytest.raises(APIError):
        await ask_llm(client, ["big", "other"])
    assert len(sent) == 2
