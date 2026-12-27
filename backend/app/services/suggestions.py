"""What to offer before the user has typed anything, based on the time of day in India."""

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User, utcnow
from ..taxonomy import base_name
from . import catalog

IST = ZoneInfo("Asia/Kolkata")

# First hour of each slot, its name, and searches to try in order. Not every city has every
# cuisine, so each list ends with something every city can serve.
SLOTS: list[tuple[int, str, list[dict]]] = [
    (5, "breakfast", [{"cuisine": "South Indian"}, {"course": "light"}, {}]),
    (11, "lunch", [{"course": "main", "max_eta_minutes": 45}, {}]),
    (16, "evening snack", [{"course": "snack"}, {}]),
    (19, "dinner", [{"course": "main"}, {}]),
    (23, "late-night bite", [{"course": "dessert"}, {"course": "snack"}, {}]),
]


def slot_for(moment: datetime) -> tuple[str, list[dict]]:
    hour = moment.astimezone(IST).hour
    current = next((s for s in reversed(SLOTS) if hour >= s[0]), SLOTS[-1])
    return current[1], current[2]


async def suggest(session: AsyncSession, user: User, now: datetime | None = None) -> dict:
    """Up to three dishes from different restaurants. Search applies the user's rules."""
    name, searches = slot_for(now or utcnow())
    for extra in searches:
        filters = catalog.SearchFilters(limit=20, dishes_per_restaurant=10, **extra)
        filters.max_price = user.default_budget
        found = await catalog.search(session, user, filters)
        if found.restaurants:
            break
    dishes: dict[str, dict] = {}
    for r in found.restaurants:
        # The best dish here that is not already on the list from somewhere else.
        new = next((d for d in r.dishes if base_name(d.name) not in dishes), None)
        if new and len(dishes) < 3:
            place = {"restaurant_id": r.id, "restaurant_name": r.name}
            dishes[base_name(new.name)] = new.model_dump() | place
    return {"slot": name, "dishes": list(dishes.values())}
