import json

import pytest

from app.config import get_settings

DISHES = json.loads((get_settings().data_dir / "dishes.json").read_text("utf-8"))
R001 = [d for d in DISHES if d["restaurant_id"] == "R001"]  # Bengaluru, open


async def add(client, dish_id, quantity=1, **extra):
    body = {"dish_id": dish_id, "quantity": quantity} | extra
    return await client.post("/api/cart/items", json=body)


def code(res):
    return res.json()["error"]["code"]


async def test_add_accumulates_and_totals(eval_user):
    c = await eval_user()
    await add(c, "D0001")
    cart = (await add(c, "D0001", 2)).json()
    assert cart["items"][0]["quantity"] == 3 and cart["total"] == 343 * 3
    assert cart["eta_minutes"] > 10


async def test_set_quantity_and_remove(eval_user):
    c = await eval_user()
    await add(c, "D0001")
    cart = (await c.patch("/api/cart/items/D0001", json={"quantity": 2})).json()
    assert cart["total"] == 686
    cart = (await c.patch("/api/cart/items/D0001", json={"quantity": 0})).json()
    assert cart["items"] == [] and cart["restaurant_id"] is None
    assert code(await c.patch("/api/cart/items/D0001", json={"quantity": 1})) == "NOT_IN_CART"


async def test_carts_are_private(eval_user):
    a, b = await eval_user(), await eval_user()
    await add(a, "D0001")
    assert (await b.get("/api/cart")).json()["items"] == []


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
@pytest.mark.parametrize("allergen", ["dairy", "peanut", "gluten", "egg", "tree_nut"])
async def test_every_dish_on_a_menu_against_diet_and_allergen(eval_user, diet, allergen):
    c = await eval_user(diet=diet, allergens=[allergen])
    for d in R001:
        diet_ok = {
            "veg": d["veg_type"] == "veg",
            "jain": d["veg_type"] == "veg" and d["jain_friendly"],
            "eggetarian": d["veg_type"] != "nonveg",
            "nonveg": True,
        }[diet]
        res = await add(c, d["id"])
        assert (res.status_code == 200) == (diet_ok and allergen not in d["allergens"]), d
        if res.status_code != 200:
            assert code(res) in ("ALLERGEN_BLOCKED", "DIET_BLOCKED")


async def test_closed_and_out_of_area(eval_user):
    closed = next(d["id"] for d in DISHES if d["restaurant_id"] == "R013")
    mumbai = next(d["id"] for d in DISHES if d["restaurant_id"] == "R002")
    c = await eval_user(city="Bengaluru")
    assert code(await add(c, closed)) == "RESTAURANT_CLOSED"
    assert code(await add(c, mumbai)) == "OUT_OF_AREA"


async def test_one_restaurant_per_cart(eval_user):
    other = next(d["id"] for d in DISHES if d["restaurant_id"] == "R007")
    c = await eval_user()
    await add(c, "D0001")
    assert code(await add(c, other)) == "DIFFERENT_RESTAURANT"
    cart = (await add(c, other, replace_cart=True)).json()
    assert [i["dish_id"] for i in cart["items"]] == [other]


async def test_quantity_limits(eval_user):
    c = await eval_user()
    for quantity in (0, -1, 51):
        assert code(await add(c, "D0001", quantity)) == "BAD_QUANTITY"
    await add(c, "D0001", 50)
    assert code(await add(c, "D0001", 1)) == "BAD_QUANTITY"


async def test_new_allergy_flags_what_is_already_in_the_cart(eval_user):
    c = await eval_user()
    await add(c, "D0003")  # Rava Upma: gluten, tree nut
    await c.patch("/api/me", json={"allergens": ["gluten"]})
    cart = (await c.get("/api/cart")).json()
    assert any("gluten" in w for w in cart["warnings"])
    # Asking for more of it is refused too.
    res = await c.patch("/api/cart/items/D0003", json={"quantity": 2})
    assert code(res) == "ALLERGEN_BLOCKED"


async def test_over_budget_is_a_warning_not_a_block(eval_user):
    cart = (await add(await eval_user(budget=300), "D0001")).json()
    assert cart["total"] == 343 and "budget" in cart["warnings"][0]
