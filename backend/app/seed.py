"""Load the dataset. Safe to run on every start: it does nothing once the data is in."""

import asyncio
import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import db
from .config import get_settings
from .models import Dish, DishAllergen, Restaurant, User
from .security import hash_password
from .services.profile import CITIES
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


# Published in the README, so that judges can log in. They hold no real data.
TEST_PASSWORD = "twiggy-test-2026"
TEST_LOGINS = [
    {"email": "veg@example.com", "name": "Veg tester", "diet": "veg", "allergens": ["peanut"]},
    {"email": "nonveg@example.com", "name": "Nonveg tester", "diet": "nonveg", "allergens": []},
]


async def seed_test_logins(session: AsyncSession) -> None:
    for login in TEST_LOGINS:
        if await session.scalar(select(User.id).where(User.email == login["email"])):
            continue
        lat, lng = CITIES["Bengaluru"]
        session.add(
            User(
                **login,
                password_hash=await hash_password(TEST_PASSWORD),
                default_budget=500,
                city="Bengaluru",
                address="Test address, MG Road, Bengaluru",
                lat=lat,
                lng=lng,
            )
        )
    await session.commit()


async def init_db() -> int:
    async with db.engine.begin() as conn:
        await conn.run_sync(db.Base.metadata.create_all)
    async with db.SessionLocal() as session:
        loaded = await seed(session)
        await seed_test_logins(session)
        return loaded


if __name__ == "__main__":
    print(f"Seeded {asyncio.run(init_db())} dishes")
