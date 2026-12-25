"""Load the dataset. Safe to run on every start: it does nothing once the data is in."""

import asyncio
import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import db
from .config import get_settings
from .models import Dish, DishAllergen, Restaurant
from .taxonomy import EXTRA_ALLERGENS, base_name, course_for


async def seed(session: AsyncSession) -> int:
    if await session.scalar(select(func.count()).select_from(Dish)):
        return 0

    data_dir = get_settings().data_dir
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))

    session.add_all(
        Restaurant(description_raw=r.pop("description"), **r) for r in map(dict, restaurants)
    )
    await session.flush()

    rows, allergens = [], []
    for d in map(dict, dishes):
        tags = set(d.pop("allergens")) | EXTRA_ALLERGENS.get(base_name(d["name"]), set())
        rows.append(Dish(course=course_for(d["name"]), **d))
        allergens += [DishAllergen(dish_id=d["id"], allergen=a) for a in sorted(tags)]
    session.add_all(rows)
    await session.flush()
    session.add_all(allergens)
    await session.commit()
    return len(rows)


async def init_db() -> int:
    async with db.engine.begin() as conn:
        await conn.run_sync(db.Base.metadata.create_all)
    async with db.SessionLocal() as session:
        return await seed(session)


if __name__ == "__main__":
    print(f"Seeded {asyncio.run(init_db())} dishes")
