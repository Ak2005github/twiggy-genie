"""Group orders: a shared link through which friends add dishes to the host's cart.

Friends have no account. The unguessable code lets them add dishes from one restaurant and
nothing else: they cannot see the host's profile, change what others added, or order.
Every dish goes through the same cart rules as the host's own.
"""

import secrets

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..errors import DomainError
from ..models import GroupItem, GroupOrder, User
from ..security import current_user
from ..services import cart, catalog

router = APIRouter(prefix="/api/groups", tags=["group orders"])
MAX_ITEMS = 60


class GroupItemIn(BaseModel):
    friend: str = Field(min_length=1, max_length=40, pattern=r"\S")
    dish_id: str = Field(max_length=20)
    quantity: int = Field(default=1, ge=1, le=10)


class GroupDish(BaseModel):
    id: str
    name: str
    price: int
    veg_type: str
    spice_level: int
    allergens: list[str]


class GroupLine(BaseModel):
    friend: str
    dish_name: str
    quantity: int


class GroupOut(BaseModel):
    code: str
    host: str
    restaurant_name: str
    is_open: bool
    dishes: list[GroupDish]
    hidden: int = Field(description="Dishes left out because of the host's food rules")
    items: list[GroupLine]


async def _load(session: AsyncSession, code: str) -> tuple[GroupOrder, User]:
    group = await session.get(GroupOrder, code)
    if group is None:
        raise DomainError("GROUP_NOT_FOUND", "This group order link is not valid.", 404)
    return group, await session.get(User, group.host_id)


async def _out(session: AsyncSession, group: GroupOrder, host: User) -> GroupOut:
    menu = await catalog.menu(session, host, group.restaurant_id)
    await session.refresh(group, ["items"])
    return GroupOut(
        code=group.code,
        host=host.name or "Your friend",
        restaurant_name=menu.restaurant.name,
        is_open=group.is_open and menu.restaurant.is_open,
        dishes=[GroupDish(**d.model_dump()) for d in menu.dishes if d.allowed],
        hidden=menu.blocked_count,
        items=[GroupLine.model_validate(i, from_attributes=True) for i in group.items],
    )


@router.post("", response_model=GroupOut, status_code=201)
async def start(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """Open a link for the restaurant in the host's cart. An older link stops working."""
    current = await cart.view(session, user)
    if current.restaurant_id is None:
        raise DomainError(
            "CART_EMPTY", "Add one dish first, so friends know which restaurant it is.", 409
        )
    await session.execute(
        update(GroupOrder).where(GroupOrder.host_id == user.id).values(is_open=False)
    )
    group = GroupOrder(
        code=secrets.token_urlsafe(9), host_id=user.id, restaurant_id=current.restaurant_id
    )
    session.add(group)
    await session.commit()
    return await _out(session, group, user)


@router.get("/{code}", response_model=GroupOut)
async def view(code: str, session: AsyncSession = Depends(get_session)):
    group, host = await _load(session, code)
    return await _out(session, group, host)


@router.post("/{code}/items", response_model=GroupOut)
async def add_item(code: str, body: GroupItemIn, session: AsyncSession = Depends(get_session)):
    group, host = await _load(session, code)
    current = await cart.view(session, host)
    moved = current.restaurant_id not in (None, group.restaurant_id)
    if not group.is_open or moved:
        raise DomainError("GROUP_CLOSED", "This group order is closed.", 409)
    if len(group.items) >= MAX_ITEMS:
        raise DomainError("GROUP_FULL", "This group order is full.", 409)
    dish = await catalog.get_dish(session, body.dish_id)
    if dish.restaurant_id != group.restaurant_id:
        raise DomainError("WRONG_RESTAURANT", "That dish is from another restaurant.", 409)

    await cart.add(session, host, dish.id, body.quantity)
    session.add(
        GroupItem(
            code=group.code,
            friend=" ".join(body.friend.split()),
            dish_id=dish.id,
            dish_name=dish.name,
            quantity=body.quantity,
        )
    )
    await session.commit()
    return await _out(session, group, host)


@router.delete("/{code}", status_code=204)
async def close(
    code: str, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    group, host = await _load(session, code)
    if host.id != user.id:
        raise DomainError("GROUP_NOT_FOUND", "This group order link is not valid.", 404)
    group.is_open = False
    await session.commit()
