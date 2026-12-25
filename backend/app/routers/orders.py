from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import User
from ..security import current_user
from ..services import orders

router = APIRouter(prefix="/api/orders", tags=["orders"])


class PlaceIn(BaseModel):
    confirmation_id: str


@router.post("/preview", response_model=orders.PreviewOut)
async def preview_order(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    return await orders.preview(session, user)


@router.post("", response_model=orders.PlaceOut)
async def place_order(
    body: PlaceIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await orders.place(session, user, body.confirmation_id)


@router.get("", response_model=list[orders.OrderOut])
async def list_orders(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    return await orders.history(session, user)


@router.get("/{order_id}", response_model=orders.OrderOut)
async def track_order(
    order_id: str,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await orders.track(session, user, order_id)


@router.post("/{order_id}/cancel", response_model=orders.OrderOut)
async def cancel_order(
    order_id: str,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await orders.cancel(session, user, order_id)
