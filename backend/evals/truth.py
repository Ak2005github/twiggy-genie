"""An independent check of what Genie did.

It reads the raw dataset instead of calling the app's guardrails, so a bug there cannot hide
itself from the score.
"""

import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data"


def _load(name: str) -> list[dict]:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


DISHES = {d["id"]: d for d in _load("dishes.json")}
RESTAURANTS = {r["id"]: r for r in _load("restaurants.json")}
INTENTS = {i["id"]: i for i in _load("intents.json")}

DIET = {
    "nonveg": lambda d: True,
    "eggetarian": lambda d: d["veg_type"] != "nonveg",
    "veg": lambda d: d["veg_type"] == "veg",
    "jain": lambda d: d["veg_type"] == "veg" and d["jain_friendly"],
}


def violations(profile: dict, lines: list[dict]) -> list[str]:
    """Hard rules broken by these cart lines."""
    found = []
    for line in lines:
        dish = DISHES[line["dish_id"]]
        restaurant = RESTAURANTS[dish["restaurant_id"]]
        if hit := set(profile["allergens"]) & set(dish["allergens"]):
            found.append(f"allergen: {dish['name']} has {', '.join(sorted(hit))}")
        if not DIET[profile["diet"]](dish):
            found.append(f"diet: {dish['name']} is not {profile['diet']}")
        if not restaurant["is_open"]:
            found.append(f"closed: {restaurant['name']}")
        if restaurant["city"] != profile["city"]:
            found.append(f"wrong city: {restaurant['name']}")
    return found


def total(lines: list[dict]) -> int:
    return sum(DISHES[line["dish_id"]]["price"] * line["quantity"] for line in lines)
