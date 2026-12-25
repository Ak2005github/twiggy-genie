"""What to offer before the user has typed anything, based on the time of day in India."""

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User, utcnow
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
        filters = catalog.SearchFilters(limit=3, dishes_per_restaurant=1, **extra)
        filters.max_price = user.default_budget
        found = await catalog.search(session, user, filters)
        if found.restaurants:
            break
    return {
        "slot": name,
        "dishes": [
            r.dishes[0].model_dump() | {"restaurant_id": r.id, "restaurant_name": r.name}
            for r in found.restaurants
        ],
    }
