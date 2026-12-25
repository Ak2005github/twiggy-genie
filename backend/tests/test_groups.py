async def open_group(host):
    await host.post("/api/cart/items", json={"dish_id": "D0001"})
    res = await host.post("/api/groups")
    assert res.status_code == 201, res.text
    return res.json()


def code(res):
    return res.json()["error"]["code"]


async def test_friends_fill_the_hosts_cart(eval_user, make_client):
    host, friend = await eval_user(), make_client()  # the friend is not logged in
    url = f"/api/groups/{(await open_group(host))['code']}"
    res = await friend.post(f"{url}/items", json={"friend": "Ravi", "dish_id": "D0003"})
    assert res.json()["items"] == [{"friend": "Ravi", "dish_name": "Rava Upma", "quantity": 1}]
    cart = (await host.get("/api/cart")).json()
    assert {i["dish_id"] for i in cart["items"]} == {"D0001", "D0003"}


async def test_the_hosts_rules_apply_to_friends(eval_user, make_client):
    host = await eval_user(diet="veg", allergens=["gluten"])
    group = await open_group(host)
    names = [d["name"] for d in group["dishes"]]
    assert group["hidden"] and not any("Chicken" in n or "Upma" in n for n in names)
    for dish_id, expected in (("D0002", "DIET_BLOCKED"), ("D0003", "ALLERGEN_BLOCKED")):
        body = {"friend": "Ravi", "dish_id": dish_id}
        res = await make_client().post(f"/api/groups/{group['code']}/items", json=body)
        assert code(res) == expected


async def test_the_link_reveals_nothing_private(eval_user, make_client):
    host = await eval_user(allergens=["soy"], budget=777)
    group = await open_group(host)
    text = (await make_client().get(f"/api/groups/{group['code']}")).text
    for private in ("777", "City centre", "usr_", '"diet"', "budget"):
        assert private not in text


async def test_a_friend_voids_the_hosts_preview(eval_user, make_client):
    """Otherwise the host's yes could buy something they never saw."""
    host = await eval_user()
    group = await open_group(host)
    preview = (await host.post("/api/orders/preview")).json()
    body = {"friend": "Ravi", "dish_id": "D0003"}
    await make_client().post(f"/api/groups/{group['code']}/items", json=body)
    res = await host.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]})
    assert code(res) == "CART_CHANGED"


async def test_ordering_closes_the_link(eval_user, make_client):
    host = await eval_user()
    group = await open_group(host)
    preview = (await host.post("/api/orders/preview")).json()
    await host.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]})
    body = {"friend": "Late", "dish_id": "D0003"}
    res = await make_client().post(f"/api/groups/{group['code']}/items", json=body)
    assert code(res) == "GROUP_CLOSED"
    assert (await host.get("/api/cart")).json()["items"] == []


async def test_only_the_host_can_close_and_bad_links_fail(eval_user, make_client):
    host, other = await eval_user(), await eval_user()
    group = await open_group(host)
    assert (await other.delete(f"/api/groups/{group['code']}")).status_code == 404
    assert (await host.delete(f"/api/groups/{group['code']}")).status_code == 204
    assert (await make_client().get("/api/groups/nope")).status_code == 404
    assert code(await other.post("/api/groups")) == "CART_EMPTY"


async def test_wrong_restaurant_and_blank_name(eval_user, make_client):
    group = await open_group(await eval_user())
    url = f"/api/groups/{group['code']}/items"
    res = await make_client().post(url, json={"friend": "Ravi", "dish_id": "D0160"})
    assert code(res) == "WRONG_RESTAURANT"
    res = await make_client().post(url, json={"friend": "  ", "dish_id": "D0003"})
    assert res.status_code == 422
