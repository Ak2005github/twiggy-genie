"""Search and menus.

A search covers one city: 20 restaurants and 500 dishes. Rows are loaded once and filtered in
Python. That keeps ETA (which depends on the user) next to the other filters, and lets an
empty result say which filter to relax.
"""

import re
from collections import Counter
from collections.abc import Callable
from difflib import SequenceMatcher
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from ..errors import DomainError
from ..models import Dish, Restaurant, User
from ..taxonomy import base_name
from .eta import distance_km, travel_minutes
from .guardrails import dish_violations
from .profile import normalise_allergens

Course = Literal["main", "light", "snack", "side", "dessert"]


class DishOut(BaseModel):
    id: str
    name: str
    price: int = Field(description="Rupees")
    course: Course
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 is none, 5 is very hot. 4 and up counts as spicy")
    allergens: list[str]
    rating: float
    eta_minutes: int = Field(description="Preparation plus travel to the user's address")
    allowed: bool = Field(description="False if the user's allergens or diet rule this dish out")
    blocked_reasons: list[str] = []


class RestaurantOut(BaseModel):
    id: str
    name: str
    cuisine: str
    city: str
    description: str = Field(description="Written by Twiggy from verified fields")
    rating: float
    price_band: int = Field(description="1 is cheapest, 4 is most expensive")
    is_open: bool
    open_hours: str
    distance_km: float
    travel_minutes: int


class SearchHit(RestaurantOut):
    match_count: int
    dishes: list[DishOut] = Field(description="Best matching dishes, all safe for this user")


class NearMatch(BaseModel):
    id: str
    name: str
    is_open: bool


class SearchResult(BaseModel):
    city: str
    sorted_by: Literal["rating", "eta", "price"] = "rating"
    restaurants: list[SearchHit]
    total_restaurants: int
    # Filled in only when nothing matched, so the agent can explain instead of guessing.
    no_match_reasons: list[str] = []
    similar_restaurant_names: list[NearMatch] = []
    cuisines_in_city: list[str] = []


class MenuResult(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]
    blocked_count: int = Field(description="Dishes on this menu the user cannot have")


class SearchFilters(BaseModel):
    query: Annotated[
        str | None,
        Field(max_length=100, description="Dish, cuisine or restaurant name, e.g. 'paneer'"),
    ] = None
    cuisine: Annotated[str | None, Field(max_length=40)] = None
    course: Course | None = None
    veg_only: bool = False
    jain_only: bool = False
    max_price: Annotated[int | None, Field(gt=0, description="Highest price per dish, ₹")] = None
    min_spice: Annotated[int | None, Field(ge=0, le=5)] = None
    max_spice: Annotated[int | None, Field(ge=0, le=5)] = None
    max_eta_minutes: Annotated[int | None, Field(gt=0)] = None
    min_rating: Annotated[float | None, Field(ge=0, le=5, description="Restaurant rating")] = None
    exclude_allergens: Annotated[
        list[str], Field(description="Extra allergens to avoid, on top of the user's profile")
    ] = []
    sort: Literal["rating", "eta", "price"] = "rating"
    limit: Annotated[int, Field(ge=1, le=20, description="Restaurants to return")] = 5
    dishes_per_restaurant: Annotated[int, Field(ge=1, le=10)] = 3

    @field_validator("exclude_allergens")
    @classmethod
    def _allergens(cls, v):
        return normalise_allergens(v)


# --- text matching ---------------------------------------------------------

_FILLER = {"a", "an", "and", "any", "dish", "dishes", "food", "for", "from", "i", "khana", "kuch",
           "me", "of", "order", "please", "restaurant", "some", "something", "the", "want",
           "with"}  # fmt: skip


def _words(text: str) -> list[str]:
    # "biryanis" and "biryani" should meet.
    return [
        w.removesuffix("s") if len(w) > 3 and not w.endswith("ss") else w
        for w in re.findall(r"[a-z0-9]+", text.lower())
    ]


# Words that describe a dish and are not in its name. Models and people put them in the query
# even though there is a filter, and matching them as text would find nothing.
MEANINGS: dict[str, dict] = {
    "jain": {"jain_only": True},
    "veg": {"veg_only": True},
    "vegetarian": {"veg_only": True},
    "spicy": {"min_spice": 4},
    "mild": {"max_spice": 1},
    # Hinglish, in the spellings people use most
    "teekha": {"min_spice": 4},
    "tikha": {"min_spice": 4},
    "halka": {"course": "light"},
    "lite": {"course": "light"},
    "timepass": {"course": "snack"},
    "meetha": {"course": "dessert"},
    "mitha": {"course": "dessert"},
}


def _read_query(f: "SearchFilters") -> tuple[set[str], "SearchFilters"]:
    """The words to match, and the filters with what the other words mean filled in."""
    words = [w for w in _words(f.query or "") if w not in _FILLER]
    meant: dict = {}
    for word in words:  # in order, so of "timepass, but lite" the last one counts
        meant |= MEANINGS.get(word, {})
    # A filter that was given explicitly wins over a word.
    meant = {k: v for k, v in meant.items() if getattr(f, k) in (None, False)}
    return set(words) - set(MEANINGS), f.model_copy(update=meant)


def _matches_query(words: set[str], dish: Dish) -> bool:
    if not words:
        return True
    r = dish.restaurant
    return words <= set(_words(f"{dish.name} {r.cuisine} {dish.course}")) or words <= set(
        _words(r.name)
    )


# These words are in restaurant names but usually mean a food. "Biryani Express 93" sells no
# biryani, so it must not be offered to someone who asked for biryani.
_FOOD_WORDS = {"biryani", "chaat", "dosa", "masala", "sweet", "tiffin"}


def _similar_names(query: str | None, restaurants: list[Restaurant]) -> list[NearMatch]:
    """Names sharing a word with the query. A rare word counts for more: in "Spice House 7"
    the 7 identifies one place, while "house" fits many."""
    wanted = set(_words(query or ""))
    names = {r.id: set(_words(r.name)) for r in restaurants}
    frequency = Counter(word for words in names.values() for word in words)
    scored = []
    for r in restaurants:
        shared = wanted & names[r.id]
        if shared - _FOOD_WORDS:
            closeness = SequenceMatcher(None, query.lower(), r.name.lower()).ratio()
            scored.append((sum(1 / frequency[w] for w in shared) + closeness, r))
    scored.sort(key=lambda s: -s[0])
    return [NearMatch(id=r.id, name=r.name, is_open=r.is_open) for _, r in scored[:3]]


# --- output ----------------------------------------------------------------


def restaurant_out(user: User, r: Restaurant) -> RestaurantOut:
    return RestaurantOut(
        id=r.id,
        name=r.name,
        cuisine=r.cuisine,
        city=r.city,
        # Never description_raw. See docs/DATA_NOTES.md.
        description=f"{r.cuisine} restaurant in {r.city}.",
        rating=r.rating,
        price_band=r.price_band,
        is_open=r.is_open,
        open_hours=r.open_hours,
        distance_km=round(distance_km(user.lat, user.lng, r.lat, r.lng), 1),
        travel_minutes=travel_minutes(user, r),
    )


def dish_out(user: User, d: Dish, travel: int) -> DishOut:
    violations = dish_violations(user, d)
    return DishOut(
        id=d.id,
        name=d.name,
        price=d.price,
        course=d.course,
        veg_type=d.veg_type,
        jain_friendly=d.jain_friendly,
        spice_level=d.spice_level,
        allergens=d.allergens,
        rating=d.rating,
        eta_minutes=d.prep_minutes + travel,
        allowed=not violations,
        blocked_reasons=[v.message for v in violations],
    )


# --- queries ---------------------------------------------------------------


async def search(session: AsyncSession, user: User, f: SearchFilters) -> SearchResult:
    rows = await session.scalars(
        select(Dish)
        .join(Dish.restaurant)
        .options(contains_eager(Dish.restaurant))
        .where(Restaurant.city == user.city)
    )
    dishes = list(rows)
    restaurants = {d.restaurant.id: d.restaurant for d in dishes}
    travel = {rid: travel_minutes(user, r) for rid, r in restaurants.items()}
    also_avoid = frozenset(f.exclude_allergens)
    words, f = _read_query(f)

    def eta(d: Dish) -> int:
        return d.prep_minutes + travel[d.restaurant_id]

    # What was asked for, then the limits on it. Keeping them apart is what lets an empty
    # result be explained.
    def wanted(d: Dish) -> bool:
        cuisine_ok = not f.cuisine or f.cuisine.lower() in d.restaurant.cuisine.lower()
        return cuisine_ok and (not f.course or d.course == f.course) and _matches_query(words, d)

    limits: dict[str, Callable[[Dish], bool]] = {
        "the restaurant is closed": lambda d: d.restaurant.is_open,
        "the user's allergens or diet": lambda d: not dish_violations(user, d, also_avoid),
    }
    if f.veg_only:
        limits["veg_only"] = lambda d: d.veg_type == "veg"
    if f.jain_only:
        limits["Jain food only"] = lambda d: d.veg_type == "veg" and d.jain_friendly
    if f.max_price is not None:
        limits[f"max_price {f.max_price}"] = lambda d: d.price <= f.max_price
    if f.min_spice is not None:
        limits[f"min_spice {f.min_spice}"] = lambda d: d.spice_level >= f.min_spice
    if f.max_spice is not None:
        limits[f"max_spice {f.max_spice}"] = lambda d: d.spice_level <= f.max_spice
    if f.max_eta_minutes is not None:
        limits[f"max_eta_minutes {f.max_eta_minutes}"] = lambda d: eta(d) <= f.max_eta_minutes
    if f.min_rating is not None:
        limits[f"min_rating {f.min_rating}"] = lambda d: d.restaurant.rating >= f.min_rating

    candidates = [d for d in dishes if wanted(d)]
    matches = [d for d in candidates if all(ok(d) for ok in limits.values())]

    if not matches:
        return SearchResult(
            city=user.city,
            restaurants=[],
            total_restaurants=0,
            no_match_reasons=_explain(candidates, limits),
            cuisines_in_city=sorted({r.cuisine for r in restaurants.values() if r.is_open}),
            similar_restaurant_names=_similar_names(f.query, list(restaurants.values())),
        )

    by_restaurant: dict[str, list[Dish]] = {}
    for d in matches:
        by_restaurant.setdefault(d.restaurant_id, []).append(d)

    dish_key: Callable[[Dish], tuple] = {
        "rating": lambda d: (-d.rating, d.price),
        "eta": lambda d: (eta(d), -d.rating),
        "price": lambda d: (d.price, -d.rating),
    }[f.sort]
    for group in by_restaurant.values():
        group.sort(key=dish_key)
    ranked = sorted(
        by_restaurant,
        key=lambda rid: (
            (-restaurants[rid].rating,) if f.sort == "rating" else dish_key(by_restaurant[rid][0])
        ),
    )
    hits = [
        SearchHit(
            **restaurant_out(user, restaurants[rid]).model_dump(),
            match_count=len(by_restaurant[rid]),
            dishes=[dish_out(user, d, travel[rid]) for d in _pick_dishes(by_restaurant[rid], f)],
        )
        for rid in ranked[: f.limit]
    ]
    return SearchResult(
        city=user.city, sorted_by=f.sort, restaurants=hits, total_restaurants=len(ranked)
    )


def varied(dishes: list, name: Callable = lambda d: d.name) -> list:
    """The same dishes in the same order, but with repeats of a kind moved to the end."""
    seen: set[str] = set()
    first, repeats = [], []
    for d in dishes:
        kind = base_name(name(d))
        (repeats if kind in seen else first).append(d)
        seen.add(kind)
    return first + repeats


def _pick_dishes(dishes: list[Dish], f: SearchFilters) -> list[Dish]:
    dishes = _one_per_name(dishes)
    if f.sort == "rating":  # by price or time, the order itself is what was asked for
        dishes = varied(dishes)
    return dishes[: f.dishes_per_restaurant]


def _one_per_name(dishes: list[Dish]) -> list[Dish]:
    """Menus repeat a name at different prices. Offer the cheapest, so a name means one dish."""
    cheapest: dict[str, Dish] = {}
    for d in dishes:
        if d.name not in cheapest or d.price < cheapest[d.name].price:
            cheapest[d.name] = d
    chosen = {d.id for d in cheapest.values()}
    return [d for d in dishes if d.id in chosen]


def _explain(candidates: list[Dish], limits: dict[str, Callable[[Dish], bool]]) -> list[str]:
    """For an empty result: which single limit, if any, stands in the way?"""
    if not candidates:
        return ["Nothing in this city matches what was asked for, at any price."]
    out = []
    for name, ok in limits.items():
        others = [o for n, o in limits.items() if n != name]
        freed = sum(1 for d in candidates if not ok(d) and all(o(d) for o in others))
        if freed:
            out.append(f"{freed} matching dishes are ruled out only by: {name}.")
    if not out:
        out.append(f"{len(candidates)} dishes match the words, but each breaks several limits.")
    return out


async def find_restaurant(session: AsyncSession, user: User, ref: str) -> Restaurant:
    """Look up by id, or by exact name in the user's city. People and models both use names.

    A near miss is an error that lists similar names. Picking one silently would order from a
    place the user never mentioned.
    """
    if by_id := await session.get(Restaurant, ref.strip().upper()):
        return by_id
    in_city = list(await session.scalars(select(Restaurant).where(Restaurant.city == user.city)))
    wanted = " ".join(ref.lower().split())
    for r in in_city:
        if r.name.lower() == wanted:
            return r
    similar = ", ".join(
        f"{n.name} ({n.id}{'' if n.is_open else ', closed'})" for n in _similar_names(ref, in_city)
    )
    hint = f" Similar names: {similar}. Ask the user which one they meant." if similar else ""
    raise DomainError(
        "RESTAURANT_NOT_FOUND", f"No restaurant called {ref!r} in {user.city}.{hint}", 404
    )


async def get_dish(session: AsyncSession, dish_id: str) -> Dish:
    dish = await session.get(Dish, dish_id.strip().upper())
    if dish is None:
        raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id!r}.", 404)
    return dish


async def menu(session: AsyncSession, user: User, restaurant_id: str) -> MenuResult:
    restaurant = await find_restaurant(session, user, restaurant_id)
    dishes = await session.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)
    )
    travel = travel_minutes(user, restaurant)
    out = [dish_out(user, d, travel) for d in dishes]
    return MenuResult(
        restaurant=restaurant_out(user, restaurant),
        dishes=out,
        blocked_count=sum(not d.allowed for d in out),
    )
