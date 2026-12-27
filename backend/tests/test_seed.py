import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.db import normalise_url
from app.models import Dish, Restaurant
from app.seed import seed
from app.taxonomy import COURSES, EXTRA_ALLERGENS, base_name


async def test_full_dataset_loaded_with_original_ids(session):
    assert await session.scalar(select(func.count()).select_from(Restaurant)) == 120
    assert await session.scalar(select(func.count()).select_from(Dish)) == 3000
    dish = await session.get(Dish, "D0001")
    assert (dish.restaurant_id, dish.name, dish.price) == ("R001", "Mysore Masala Dosa", 343)


async def test_seeding_twice_changes_nothing(session):
    assert await seed(session) == 0


async def test_taxonomy_names_exist_in_the_data(session):
    bases = {base_name(n) for n in await session.scalars(select(Dish.name).distinct())}
    assert len(bases) == 46
    known = set().union(*COURSES.values()) | set(EXTRA_ALLERGENS)
    assert known <= bases


async def test_fish_is_tagged_even_though_the_dataset_omits_it(session):
    dish = await session.scalar(select(Dish).where(Dish.name == "Fish Fry").limit(1))
    assert "fish" in dish.allergens


def test_neon_url_is_translated_for_asyncpg():
    url, args = normalise_url(
        "postgresql://u:p@h.neon.tech/db?sslmode=require&channel_binding=require"
    )
    assert url.startswith("postgresql+asyncpg://u:p@h.neon.tech/db?")
    assert "sslmode" not in url and "channel_binding" not in url
    assert args["ssl"] == "require"


@pytest.mark.parametrize("value", ["none", "", "  "])
def test_no_database_url_means_sqlite(value):
    assert Settings(database_url=value).database_url.startswith("sqlite")
    assert Settings(database_url=" postgresql://h/db ").database_url == "postgresql://h/db"
