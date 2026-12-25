import hashlib
import json

from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import events
from ..config import get_settings
from ..errors import DomainError
from ..models import CartItem, Restaurant, User
from . import catalog
from .eta import eta_minutes
from .guardrails import (
    dish_violations,
    ensure_can_serve,
    ensure_dish_allowed,
    reasons_to_ask_again,
)


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    spice_level: int
    allergens: list[str]


class CartOut(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLine] = []
    total: int = Field(default=0, description="Rupees. There are no extra fees or taxes")
    eta_minutes: int | None = None
    warnings: list[str] = []


async def lock_user(session: AsyncSession, user: User) -> None:
    """Queue up cart and order writes for one user. SQLite ignores the lock but has one writer."""
    await session.execute(select(User.id).where(User.id == user.id).with_for_update())


async def cart_items(session: AsyncSession, user: User) -> list[CartItem]:
    rows = await session.scalars(
        select(CartItem)
        .where(CartItem.user_id == user.id)
        .order_by(CartItem.id)
        .execution_options(populate_existing=True)
    )
    return list(rows)


def cart_out(user: User, items: list[CartItem]) -> CartOut:
    if not items:
        return CartOut()
    restaurant: Restaurant = items[0].dish.restaurant
    total = sum(i.dish.price * i.quantity for i in items)
    warnings = reasons_to_ask_again(user, total)
    if not restaurant.is_open:
        warnings.append(f"{restaurant.name} is closed.")
    for item in items:  # the profile may have changed since the dish was added
        warnings += [f"{item.dish.name}: {v.message}." for v in dish_violations(user, item.dish)]
    return CartOut(
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        items=[
            CartLine(
                dish_id=i.dish_id,
                name=i.dish.name,
                quantity=i.quantity,
                unit_price=i.dish.price,
                line_total=i.dish.price * i.quantity,
                spice_level=i.dish.spice_level,
                allergens=i.dish.allergens,
            )
            for i in items
        ],
        total=total,
        # The order leaves when its slowest dish is ready.
        eta_minutes=max(eta_minutes(user, i.dish) for i in items),
        warnings=warnings,
    )


def cart_hash(user: User, items: list[CartItem]) -> str:
    """Fingerprint of everything the user agrees to: dishes, amounts, prices and address."""
    lines = sorted((i.dish_id, i.quantity, i.dish.price) for i in items)
    return hashlib.sha256(json.dumps([lines, user.city, user.address]).encode()).hexdigest()


async def view(session: AsyncSession, user: User) -> CartOut:
    return cart_out(user, await cart_items(session, user))


async def _changed(session: AsyncSession, user: User) -> CartOut:
    """The new cart, also sent to the user's open tabs whichever client made the change."""
    cart = await view(session, user)
    events.publish(user.id, "cart", cart.model_dump(mode="json"))
    return cart


def _check_quantity(quantity: int) -> None:
    most = get_settings().max_quantity
    if not 1 <= quantity <= most:
        raise DomainError("BAD_QUANTITY", f"Quantity must be between 1 and {most}.", 422)


async def add(
    session: AsyncSession, user: User, dish_id: str, quantity: int = 1, replace_cart: bool = False
) -> CartOut:
    _check_quantity(quantity)
    dish = await catalog.get_dish(session, dish_id)
    ensure_dish_allowed(user, dish)
    ensure_can_serve(user, dish.restaurant)

    await lock_user(session, user)
    items = await cart_items(session, user)
    if items and items[0].dish.restaurant_id != dish.restaurant_id:
        if not replace_cart:
            current = items[0].dish.restaurant.name
            raise DomainError(
                "DIFFERENT_RESTAURANT",
                f"The cart has items from {current}. One order comes from one restaurant. "
                "Ask the user before sending replace_cart=true, which empties the cart first.",
                409,
                current_restaurant_id=items[0].dish.restaurant_id,
            )
        await session.execute(delete(CartItem).where(CartItem.user_id == user.id))
        items = []

    line = next((i for i in items if i.dish_id == dish.id), None)
    if line:
        _check_quantity(line.quantity + quantity)
        line.quantity += quantity
    else:
        session.add(CartItem(user_id=user.id, dish_id=dish.id, quantity=quantity))
    await session.commit()
    return await _changed(session, user)


async def set_quantity(session: AsyncSession, user: User, dish_id: str, quantity: int) -> CartOut:
    """Set an exact amount for a dish already in the cart. Zero removes it."""
    await lock_user(session, user)
    items = await cart_items(session, user)
    line = next((i for i in items if i.dish_id == dish_id.strip().upper()), None)
    if line is None:
        raise DomainError("NOT_IN_CART", f"{dish_id} is not in the cart.", 404)
    if quantity == 0:
        await session.delete(line)
    else:
        _check_quantity(quantity)
        ensure_dish_allowed(user, line.dish)
        line.quantity = quantity
    await session.commit()
    return await _changed(session, user)


async def clear(session: AsyncSession, user: User) -> CartOut:
    await session.execute(delete(CartItem).where(CartItem.user_id == user.id))
    await session.commit()
    return await _changed(session, user)
