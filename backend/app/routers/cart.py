from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import User
from ..security import current_user
from ..services import cart

router = APIRouter(prefix="/api/cart", tags=["cart"])


class AddItem(BaseModel):
    dish_id: str
    quantity: int = 1
    replace_cart: bool = False


class SetQuantity(BaseModel):
    quantity: int = Field(ge=0)


@router.get("", response_model=cart.CartOut)
async def view_cart(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    return await cart.view(session, user)


@router.post("/items", response_model=cart.CartOut)
async def add_item(
    body: AddItem,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await cart.add(session, user, body.dish_id, body.quantity, body.replace_cart)


@router.patch("/items/{dish_id}", response_model=cart.CartOut)
async def set_quantity(
    dish_id: str,
    body: SetQuantity,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await cart.set_quantity(session, user, dish_id, body.quantity)


@router.delete("", response_model=cart.CartOut)
async def clear_cart(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    return await cart.clear(session, user)
