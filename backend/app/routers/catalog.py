from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import User
from ..security import current_user
from ..services import catalog

router = APIRouter(prefix="/api/restaurants", tags=["catalogue"])


@router.get("", response_model=catalog.SearchResult)
async def search_restaurants(
    filters: Annotated[catalog.SearchFilters, Query()],
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await catalog.search(session, user, filters)


@router.get("/{restaurant_id}/menu", response_model=catalog.MenuResult)
async def get_menu(
    restaurant_id: str,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await catalog.menu(session, user, restaurant_id)
