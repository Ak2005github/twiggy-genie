import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app import simulator
from app.models import Confirmation, Order, OrderStatus, utcnow
from app.services import orders


async def fill(client, dish_id="D0001", quantity=1):
    res = await client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": quantity})
    assert res.status_code == 200, res.text


async def preview(client):
    res = await client.post("/api/orders/preview")
    assert res.status_code == 200, res.text
    return res.json()


async def place(client, confirmation_id):
    return await client.post("/api/orders", json={"confirmation_id": confirmation_id})


async def order_something(client):
    await fill(client)
    return (await place(client, (await preview(client))["confirmation_id"])).json()["order"]


def code(res):
    return res.json()["error"]["code"]


# --- confirmation ----------------------------------------------------------


async def test_happy_path(eval_user):
    c = await eval_user(budget=500)
    await fill(c)
    p = await preview(c)
    assert p["cart"]["total"] == 343 and not p["will_ask_again"]
    placed = (await place(c, p["confirmation_id"])).json()
    assert placed["status"] == "placed"
    assert placed["order"]["status"] == "PLACED"
    assert placed["order"]["delivery_address"] == "City centre, Bengaluru"
    assert (await c.get("/api/cart")).json()["items"] == []


@pytest.mark.parametrize("bad", ["", "yes", "cnf_made_up", "D0001"])
async def test_made_up_ids_never_work(eval_user, bad):
    c = await eval_user()
    await fill(c)
    await preview(c)
    assert code(await place(c, bad)) == "CONFIRMATION_INVALID"
    assert (await c.get("/api/orders")).json() == []


async def test_an_id_works_once(eval_user):
    c = await eval_user()
    await fill(c)
    cid = (await preview(c))["confirmation_id"]
    await place(c, cid)
    await fill(c)
    assert code(await place(c, cid)) == "CONFIRMATION_USED"


async def test_expired_id(eval_user, session):
    c = await eval_user()
    await fill(c)
    cid = (await preview(c))["confirmation_id"]
    past = utcnow() - timedelta(seconds=1)
    await session.execute(
        update(Confirmation).where(Confirmation.id == cid).values(expires_at=past)
    )
    await session.commit()
    assert code(await place(c, cid)) == "CONFIRMATION_EXPIRED"


async def test_another_users_id(eval_user):
    a, b = await eval_user(), await eval_user()
    await fill(a)
    await fill(b)
    cid = (await preview(a))["confirmation_id"]
    assert code(await place(b, cid)) == "CONFIRMATION_INVALID"


async def test_changing_cart_or_address_voids_the_preview(eval_user):
    c = await eval_user()
    await fill(c)
    cid = (await preview(c))["confirmation_id"]
    await fill(c)
    assert code(await place(c, cid)) == "CART_CHANGED"

    cid = (await preview(c))["confirmation_id"]
    await c.patch("/api/me", json={"address": "221B Baker Street"})
    assert code(await place(c, cid)) == "CART_CHANGED"


async def test_allergy_added_after_the_preview_still_blocks(eval_user):
    c = await eval_user()
    await fill(c, "D0003")
    cid = (await preview(c))["confirmation_id"]
    await c.patch("/api/me", json={"allergens": ["tree nuts"]})
    assert code(await place(c, cid)) == "ALLERGEN_BLOCKED"


async def test_empty_cart_cannot_be_previewed(eval_user):
    assert code(await (await eval_user()).post("/api/orders/preview")) == "CART_EMPTY"


async def test_double_click_makes_one_order(eval_user, session):
    c = await eval_user()
    await fill(c)
    cid = (await preview(c))["confirmation_id"]
    results = await asyncio.gather(*(place(c, cid) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409]
    made = select(func.count()).select_from(Order).where(Order.confirmation_id == cid)
    assert await session.scalar(made) == 1


# --- asking again ----------------------------------------------------------


@pytest.mark.parametrize(
    ("budget", "quantity", "why"), [(None, 6, "2000"), (500, 2, "budget"), (500, 6, "2000")]
)
async def test_large_or_over_budget_orders_ask_twice(eval_user, budget, quantity, why):
    c = await eval_user(budget=budget)
    await fill(c, quantity=quantity)
    p = await preview(c)
    assert p["will_ask_again"] and why in " ".join(p["reasons"])

    first = (await place(c, p["confirmation_id"])).json()
    assert first["status"] == "needs_second_confirmation" and first["order"] is None
    assert (await c.get("/api/orders")).json() == []
    assert code(await place(c, p["confirmation_id"])) == "CONFIRMATION_USED"

    second = (await place(c, first["confirmation_id"])).json()
    assert second["status"] == "placed" and second["order"]["total"] == 343 * quantity


async def test_exactly_2000_does_not_ask_again(eval_user):
    # D0001 costs 343, so check the rule itself at the edge.
    from app.models import User
    from app.services.guardrails import reasons_to_ask_again

    assert reasons_to_ask_again(User(default_budget=None), 2000) == []
    assert reasons_to_ask_again(User(default_budget=None), 2001)


# --- lifecycle -------------------------------------------------------------


async def test_full_lifecycle_in_order(eval_user, session):
    c = await eval_user()
    placed = await order_something(c)
    order = await session.get(Order, placed["order_id"])
    seen = [order.status]
    while order.next_transition_at:
        await orders.advance(session, order, order.next_transition_at)
        seen.append(order.status)
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    history = (await c.get(f"/api/orders/{order.id}")).json()["history"]
    assert [h["status"] for h in history] == seen
    assert [h["at"] for h in history] == sorted(h["at"] for h in history)


async def test_a_sleeping_server_catches_up_without_losing_steps(eval_user, session):
    placed = await order_something(await eval_user())
    order = await session.get(Order, placed["order_id"])
    await orders.advance_due(session, utcnow() + timedelta(hours=1))
    await session.refresh(order)
    assert order.status == OrderStatus.DELIVERED
    await session.refresh(order, ["events"])
    assert len(order.events) == 5


async def test_cancel_early_but_not_late(eval_user, session):
    c = await eval_user()
    first = await order_something(c)
    done = await c.post(f"/api/orders/{first['order_id']}/cancel")
    assert done.json()["status"] == "CANCELLED"
    assert code(await c.post(f"/api/orders/{first['order_id']}/cancel")) == "CANNOT_CANCEL"

    second = await order_something(c)
    order = await session.get(Order, second["order_id"])
    await orders.advance(session, order, order.created_at + timedelta(seconds=91))
    assert order.status == OrderStatus.PREPARING
    assert code(await c.post(f"/api/orders/{order.id}/cancel")) == "CANNOT_CANCEL"


async def test_cancelled_orders_stay_cancelled(eval_user, session):
    c = await eval_user()
    placed = await order_something(c)
    await c.post(f"/api/orders/{placed['order_id']}/cancel")
    await orders.advance_due(session, utcnow() + timedelta(hours=1))
    status = (await c.get(f"/api/orders/{placed['order_id']}")).json()["status"]
    assert status == "CANCELLED"


async def test_orders_are_private(eval_user):
    a, b = await eval_user(), await eval_user()
    oid = (await order_something(a))["order_id"]
    assert (await b.get(f"/api/orders/{oid}")).status_code == 404
    assert (await b.post(f"/api/orders/{oid}/cancel")).status_code == 404
    assert (await b.get("/api/orders")).json() == []


async def test_the_simulator_sleeps_until_the_next_step(eval_user, session):
    await orders.advance_due(session, utcnow() + timedelta(days=1))  # finish every other order
    assert await simulator.tick() is None  # nothing to do, so no more queries
    assert not orders.order_placed.is_set()
    await order_something(await eval_user())
    assert orders.order_placed.is_set()
    assert 10 < await simulator.tick() <= 15  # accepted after 15 seconds
