"""Preview, place, track and cancel.

An order can only be made from a confirmation id, and an id is only made by `preview`.
The id is random, belongs to one user, matches one exact cart, expires, and works once.
Large or over-budget orders need a second id, which only `place` hands out, so no single
call and no flag can skip asking the user again.
"""

import asyncio
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import events
from ..config import get_settings
from ..errors import DomainError
from ..models import (
    CartItem,
    Confirmation,
    GroupOrder,
    Order,
    OrderEvent,
    OrderItem,
    OrderStatus,
    Restaurant,
    User,
    utcnow,
)
from . import cart as carts
from .eta import eta_minutes, travel_minutes
from .guardrails import ensure_can_serve, ensure_dish_allowed, reasons_to_ask_again

order_placed = asyncio.Event()  # wakes the simulator


class OrderLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int


class OrderEventOut(BaseModel):
    status: OrderStatus
    at: datetime


class OrderOut(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant_id: str
    restaurant_name: str
    items: list[OrderLine]
    total: int
    delivery_address: str
    eta_minutes: int
    placed_at: datetime
    can_cancel: bool
    history: list[OrderEventOut]


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    cart: carts.CartOut
    delivery_address: str = Field(description="From the user's profile. Tools cannot change it")
    will_ask_again: bool = Field(description="True if placing this needs a second yes")
    reasons: list[str] = []
    next_step: str


class PlaceOut(BaseModel):
    status: Literal["placed", "needs_second_confirmation"]
    order: OrderOut | None = None
    confirmation_id: str | None = Field(
        default=None, description="New id to use only after the user has said yes again"
    )
    reasons: list[str] = []
    next_step: str


def order_out(order: Order) -> OrderOut:
    return OrderOut(
        order_id=order.id,
        status=order.status,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        items=[
            OrderLine(dish_id=i.dish_id, name=i.name, quantity=i.quantity, unit_price=i.unit_price)
            for i in order.items
        ],
        total=order.total,
        delivery_address=order.address,
        eta_minutes=order.prep_minutes + order.travel_minutes,
        placed_at=order.created_at,
        can_cancel=order.status in CANCELLABLE,
        history=[OrderEventOut(status=e.status, at=e.at) for e in order.events],
    )


# --- preview and place -----------------------------------------------------


async def _checked_cart(session: AsyncSession, user: User) -> list[CartItem]:
    """The cart, after re-running every rule. Things may have changed since it was filled."""
    items = await carts.cart_items(session, user)
    if not items:
        raise DomainError("CART_EMPTY", "The cart is empty. Add a dish first.", 409)
    ensure_can_serve(user, items[0].dish.restaurant)
    for item in items:
        ensure_dish_allowed(user, item.dish)
    return items


def _new_confirmation(user: User, items: list[CartItem], *, second_ask: bool) -> Confirmation:
    total = sum(i.dish.price * i.quantity for i in items)
    return Confirmation(
        user_id=user.id,
        cart_hash=carts.cart_hash(user, items),
        total=total,
        reasons=reasons_to_ask_again(user, total),
        second_ask=second_ask,
        expires_at=utcnow() + timedelta(seconds=get_settings().confirmation_ttl_seconds),
    )


async def preview(session: AsyncSession, user: User) -> PreviewOut:
    items = await _checked_cart(session, user)
    confirmation = _new_confirmation(user, items, second_ask=False)
    session.add(confirmation)
    await session.commit()
    return PreviewOut(
        confirmation_id=confirmation.id,
        expires_at=confirmation.expires_at,
        cart=carts.cart_out(user, items),
        delivery_address=user.address,
        will_ask_again=bool(confirmation.reasons),
        reasons=confirmation.reasons,
        next_step="Show this to the user. Call place_order only after they say yes.",
    )


async def place(session: AsyncSession, user: User, confirmation_id: str) -> PlaceOut:
    await carts.lock_user(session, user)
    confirmation = await session.scalar(
        select(Confirmation).where(
            Confirmation.id == confirmation_id.strip(), Confirmation.user_id == user.id
        )
    )
    again = "Call preview_order and show the user the new preview."
    if confirmation is None:
        raise DomainError("CONFIRMATION_INVALID", f"Unknown confirmation id. {again}", 409)
    if confirmation.used_at is not None:
        raise DomainError(
            "CONFIRMATION_USED", f"This confirmation id was already used. {again}", 409
        )
    if confirmation.expires_at <= utcnow():
        raise DomainError("CONFIRMATION_EXPIRED", f"This confirmation id expired. {again}", 409)

    items = await _checked_cart(session, user)
    if carts.cart_hash(user, items) != confirmation.cart_hash:
        raise DomainError(
            "CART_CHANGED", f"The cart or address changed after the preview. {again}", 409
        )

    # The database decides who wins if two calls arrive together.
    claimed = await session.execute(
        update(Confirmation)
        .where(Confirmation.id == confirmation.id, Confirmation.used_at.is_(None))
        .values(used_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        await session.rollback()
        raise DomainError(
            "CONFIRMATION_USED", f"This confirmation id was already used. {again}", 409
        )

    # The budget may have been lowered since the preview, so work the reasons out again.
    reasons = reasons_to_ask_again(user, confirmation.total)
    if reasons and not confirmation.second_ask:
        second = _new_confirmation(user, items, second_ask=True)
        session.add(second)
        await session.commit()
        return PlaceOut(
            status="needs_second_confirmation",
            confirmation_id=second.id,
            reasons=reasons,
            next_step="Nothing has been ordered. Tell the user why you are asking again, and "
            "call place_order with the new confirmation id only if they say yes once more.",
        )

    restaurant = items[0].dish.restaurant
    travel = travel_minutes(user, restaurant)
    now = utcnow()
    order = Order(
        user_id=user.id,
        restaurant_id=restaurant.id,
        confirmation_id=confirmation.id,
        status=OrderStatus.PLACED,
        total=confirmation.total,
        address=user.address,
        prep_minutes=max(eta_minutes(user, i.dish) for i in items) - travel,
        travel_minutes=travel,
        created_at=now,
    )
    order.next_transition_at = _due_at(order, OrderStatus.ACCEPTED)
    session.add(order)
    await session.flush()
    session.add_all(
        OrderItem(
            order_id=order.id,
            dish_id=i.dish_id,
            name=i.dish.name,
            unit_price=i.dish.price,
            quantity=i.quantity,
        )
        for i in items
    )
    session.add(OrderEvent(order_id=order.id, status=OrderStatus.PLACED, at=now))
    await session.execute(delete(CartItem).where(CartItem.user_id == user.id))
    await session.execute(
        update(GroupOrder).where(GroupOrder.host_id == user.id).values(is_open=False)
    )
    await session.commit()
    order_placed.set()
    placed = order_out(await _load(session, user, order.id))
    events.publish(user.id, "cart", carts.CartOut().model_dump(mode="json"))
    events.publish(user.id, "order", placed.model_dump(mode="json"))
    return PlaceOut(
        status="placed",
        order=placed,
        next_step="Tell the user the order id and the ETA.",
    )


# --- lifecycle -------------------------------------------------------------

_NEXT = {
    OrderStatus.PLACED: OrderStatus.ACCEPTED,
    OrderStatus.ACCEPTED: OrderStatus.PREPARING,
    OrderStatus.PREPARING: OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.OUT_FOR_DELIVERY: OrderStatus.DELIVERED,
}
CANCELLABLE = (OrderStatus.PLACED, OrderStatus.ACCEPTED)


def _due_at(order: Order, status: OrderStatus) -> datetime:
    """When the simulator should move this order into `status`."""
    s = get_settings()
    cooked = s.sim_prepare_after + order.prep_minutes * s.sim_seconds_per_minute
    seconds = {
        OrderStatus.ACCEPTED: s.sim_accept_after,
        OrderStatus.PREPARING: s.sim_prepare_after,
        OrderStatus.OUT_FOR_DELIVERY: cooked,
        OrderStatus.DELIVERED: cooked + order.travel_minutes * s.sim_seconds_per_minute,
    }[status]
    return order.created_at + timedelta(seconds=seconds)


async def _move(session: AsyncSession, order: Order, status: OrderStatus, at: datetime) -> bool:
    """Change status only if nobody else did first. That keeps history free of duplicates."""
    following = _NEXT.get(status)
    moved = await session.execute(
        update(Order)
        .where(Order.id == order.id, Order.status == order.status)
        .values(status=status, next_transition_at=_due_at(order, following) if following else None)
        .execution_options(synchronize_session=False)
    )
    if moved.rowcount == 1:
        session.add(OrderEvent(order_id=order.id, status=status, at=at))
    await session.commit()
    await session.refresh(order)
    if moved.rowcount != 1:
        return False
    await session.refresh(order, ["events"])
    events.publish(order.user_id, "order", order_out(order).model_dump(mode="json"))
    return True


async def advance(session: AsyncSession, order: Order, now: datetime | None = None) -> None:
    """Apply every step that is due, in order, even if the server was asleep for a while."""
    now = now or utcnow()
    while order.next_transition_at is not None and order.next_transition_at <= now:
        await _move(session, order, _NEXT[order.status], order.next_transition_at)


async def advance_due(session: AsyncSession, now: datetime | None = None) -> int:
    now = now or utcnow()
    due = list(await session.scalars(select(Order).where(Order.next_transition_at <= now)))
    for order in due:
        await advance(session, order, now)
    return len(due)


async def _load(session: AsyncSession, user: User, order_id: str) -> Order:
    order = await session.scalar(
        select(Order)
        .where(Order.id == order_id.strip(), Order.user_id == user.id)
        .execution_options(populate_existing=True)
    )
    if order is None:  # same answer for "not yours" and "does not exist"
        raise DomainError("ORDER_NOT_FOUND", "No such order for this user.", 404)
    return order


async def track(session: AsyncSession, user: User, order_id: str) -> OrderOut:
    order = await _load(session, user, order_id)
    await advance(session, order)
    return order_out(await _load(session, user, order_id))


async def history(session: AsyncSession, user: User, limit: int = 20) -> list[OrderOut]:
    rows = await session.scalars(
        select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc()).limit(limit)
    )
    return [order_out(o) for o in rows]


async def usual(session: AsyncSession, user: User, limit: int = 3) -> list[dict]:
    """The dishes this user orders most, for "my usual"."""
    times = func.count(func.distinct(Order.id)).label("times")
    rows = await session.execute(
        select(OrderItem.dish_id, OrderItem.name, Restaurant.name, times)
        .join(Order, Order.id == OrderItem.order_id)
        .join(Restaurant, Restaurant.id == Order.restaurant_id)
        .where(
            Order.user_id == user.id,
            Order.status != OrderStatus.CANCELLED,
            Restaurant.city == user.city,
        )
        .group_by(OrderItem.dish_id, OrderItem.name, Restaurant.name)
        .order_by(times.desc(), func.max(Order.created_at).desc())
        .limit(limit)
    )
    return [{"dish_id": d, "dish": n, "restaurant": r, "times": t} for d, n, r, t in rows]


async def cancel(session: AsyncSession, user: User, order_id: str) -> OrderOut:
    order = await _load(session, user, order_id)
    await advance(session, order)
    while order.status in CANCELLABLE:
        if await _move(session, order, OrderStatus.CANCELLED, utcnow()):
            return order_out(await _load(session, user, order_id))
        # The simulator moved it first. The status was refreshed, so look again.
    raise DomainError(
        "CANNOT_CANCEL",
        f"This order is {order.status} and can no longer be cancelled.",
        409,
        order_status=order.status,
    )
