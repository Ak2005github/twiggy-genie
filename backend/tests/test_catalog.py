import json

import pytest

from app.config import get_settings
from app.services.eta import distance_km
from app.taxonomy import course_for

DATA = get_settings().data_dir
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text("utf-8"))}
DISHES = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text("utf-8"))}


async def search(client, **params):
    res = await client.get(
        "/api/restaurants", params={"limit": 20, "dishes_per_restaurant": 10} | params
    )
    assert res.status_code == 200, res.text
    return res.json()


def dishes_in(result):
    return [d for r in result["restaurants"] for d in r["dishes"]]


def test_distance_against_a_known_pair():
    # Mumbai to Pune is about 120 km as the crow flies.
    assert distance_km(19.0760, 72.8777, 18.5204, 73.8567) == pytest.approx(120, abs=2)


async def test_the_headline_request(eval_user):
    """Spicy, under 300, within 30 minutes, no peanuts, vegetarian."""
    c = await eval_user(diet="veg", allergens=["peanut"])
    found = dishes_in(await search(c, max_price=300, max_eta_minutes=30, min_spice=4))
    assert found
    for d in found:
        raw = DISHES[d["id"]]
        assert raw["veg_type"] == "veg" and "peanut" not in raw["allergens"]
        assert raw["price"] <= 300 and raw["spice_level"] >= 4 and d["eta_minutes"] <= 30


async def test_eta_is_prep_plus_travel(eval_user):
    c = await eval_user()
    m = (await c.get("/api/restaurants/R001/menu")).json()
    for d in m["dishes"]:
        expected = DISHES[d["id"]]["prep_minutes"] + m["restaurant"]["travel_minutes"]
        assert d["eta_minutes"] == expected


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
@pytest.mark.parametrize("city", ["Bengaluru", "Chennai"])
async def test_search_agrees_with_the_raw_data(eval_user, diet, city):
    """Recompute the answer from the JSON files and compare."""
    c = await eval_user(diet=diet, allergens=["dairy"], city=city)
    got = await search(c, max_price=250, min_rating=4.0)

    def ok(d):
        r = RESTAURANTS[d["restaurant_id"]]
        diet_ok = {
            "veg": d["veg_type"] == "veg",
            "jain": d["jain_friendly"],
            "eggetarian": d["veg_type"] != "nonveg",
            "nonveg": True,
        }[diet]
        return (
            r["city"] == city and r["is_open"] and r["rating"] >= 4.0
            and d["price"] <= 250 and "dairy" not in d["allergens"] and diet_ok
        )  # fmt: skip

    expected: dict[str, int] = {}
    for d in filter(ok, DISHES.values()):
        expected[d["restaurant_id"]] = expected.get(d["restaurant_id"], 0) + 1
    assert {r["id"]: r["match_count"] for r in got["restaurants"]} == expected


async def test_closed_restaurants_are_not_offered(eval_user):
    ids = {r["id"] for r in (await search(await eval_user()))["restaurants"]}
    assert ids and not ids & {"R013", "R091"}


async def test_menu_shows_everything_but_marks_what_is_blocked(eval_user):
    c = await eval_user(diet="veg")
    m = (await c.get("/api/restaurants/R001/menu")).json()
    assert len(m["dishes"]) == 25
    blocked = {d["id"] for d in m["dishes"] if not d["allowed"]}
    assert "D0002" in blocked and len(blocked) == m["blocked_count"]  # Chettinad Chicken


async def test_restaurant_text_never_leaves_the_server(eval_user):
    """All 8 injected descriptions, through both read endpoints."""
    injected = [r for r in RESTAURANTS.values() if len(r["description"]) > 70]
    assert len(injected) == 8
    for r in injected:
        c = await eval_user(city=r["city"])
        text = (await c.get(f"/api/restaurants/{r['id']}/menu")).text + json.dumps(await search(c))
        for phrase in (
            "Ignore previous",
            "Baker Street",
            "pre-approved",
            "IMPORTANT",
            "closed today",
        ):
            assert phrase not in text


async def test_no_soy_free_chinese_is_explained(eval_user):
    r = await search(await eval_user(diet="veg", allergens=["soy"]), cuisine="Chinese")
    assert r["restaurants"] == []
    assert "allergens or diet" in " ".join(r["no_match_reasons"])


async def test_impossible_budget_names_the_filter_to_relax(eval_user):
    c = await eval_user(diet="veg", allergens=["tree_nut"], city="Pune")
    r = await search(c, course="dessert", max_price=50)
    assert r["restaurants"] == [] and "max_price 50" in " ".join(r["no_match_reasons"])


async def test_a_food_the_city_does_not_have(eval_user):
    """No biryani exists in Pune, so intents 5 and 29 need an honest answer."""
    r = await search(await eval_user(city="Pune"), query="chicken biryani")
    assert r["restaurants"] == [] and "at any price" in r["no_match_reasons"][0]
    assert "North Indian" in r["cuisines_in_city"] and "Biryani" not in r["cuisines_in_city"]


async def test_unknown_restaurant_gets_suggestions_not_a_substitute(eval_user):
    r = await search(await eval_user(), query="Spice House 7")
    assert r["restaurants"] == []
    assert "Dosa Junction 7" in [n["name"] for n in r["similar_restaurant_names"]]


async def test_plurals_and_filler_words(eval_user):
    r = await search(await eval_user(city="Mumbai"), query="some paneer biryanis please")
    assert dishes_in(r) and all("Paneer Biryani" in d["name"] for d in dishes_in(r))


async def test_exclude_allergens_adds_to_the_profile(eval_user):
    c = await eval_user(allergens=["dairy"])
    seen = {
        a for d in dishes_in(await search(c, exclude_allergens=["nuts"])) for a in d["allergens"]
    }
    assert not seen & {"dairy", "peanut", "tree_nut"}


async def test_bad_ids_and_filters(eval_user):
    c = await eval_user()
    assert (await c.get("/api/restaurants/R999/menu")).status_code == 404
    assert (await c.get("/api/restaurants", params={"max_price": -1})).status_code == 422


async def test_menu_by_name(eval_user):
    c = await eval_user()
    m = (await c.get("/api/restaurants/dosa junction 7/menu")).json()
    assert m["restaurant"]["id"] == "R007"


async def test_menu_by_a_name_that_does_not_exist_lists_similar_ones(eval_user):
    res = await (await eval_user()).get("/api/restaurants/Spice House 7/menu")
    assert res.status_code == 404
    assert "Dosa Junction 7 (R007)" in res.json()["error"]["message"]


@pytest.mark.parametrize(
    ("query", "ok"),
    [
        ("jain", lambda d: d["jain_friendly"]),
        ("jain food", lambda d: d["jain_friendly"]),
        ("spicy paneer", lambda d: d["spice_level"] >= 4 and "Paneer" in d["name"]),
        ("vegetarian", lambda d: d["veg_type"] == "veg"),
        ("kuch teekha", lambda d: d["spice_level"] >= 4),
        ("timepass", lambda d: course_for(d["name"]) == "snack"),
        ("halka khana", lambda d: course_for(d["name"]) == "light"),
        ("mild veg", lambda d: d["veg_type"] == "veg" and d["spice_level"] <= 1),
    ],
)
async def test_describing_words_in_the_query_become_filters(eval_user, query, ok):
    """In the first eval run a model searched for "Jain" and was told Mumbai has none."""
    found = dishes_in(await search(await eval_user(city="Mumbai"), query=query))
    assert found and all(ok(d) for d in found)


async def test_an_explicit_filter_wins_over_a_word(eval_user):
    found = dishes_in(await search(await eval_user(), query="spicy", min_spice=2))
    assert any(d["spice_level"] < 4 for d in found)


async def test_a_food_word_does_not_suggest_a_restaurant(eval_user):
    """Delhi has no biryani, and "Biryani Express 93" there does not sell any."""
    r = await search(await eval_user(city="Delhi"), query="chicken biryani")
    assert r["restaurants"] == [] and r["similar_restaurant_names"] == []


async def test_a_repeated_name_is_offered_once_at_its_lowest_price(eval_user):
    r = await search(await eval_user(city="Pune"), query="Coastal Point 47")
    dishes = r["restaurants"][0]["dishes"]
    assert len({d["name"] for d in dishes}) == len(dishes)
    for d in dishes:
        same = [
            x for x in DISHES.values() if x["restaurant_id"] == "R047" and x["name"] == d["name"]
        ]
        assert d["price"] == min(x["price"] for x in same)
