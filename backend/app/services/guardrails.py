"""The rules that must hold no matter what a model says.

Every path that puts a dish in a cart or turns a cart into an order calls this module.
Nothing here reads free text, so nothing written in a menu can change the outcome.
"""

from dataclasses import dataclass

from ..config import get_settings
from ..errors import DomainError
from ..models import Diet, Dish, Restaurant, User


@dataclass(frozen=True)
class Violation:
    code: str
    message: str


def _diet_allows(diet: Diet, dish: Dish) -> bool:
    match diet:
        case Diet.nonveg:
            return True
        case Diet.eggetarian:
            return dish.veg_type in ("veg", "egg")
        case Diet.veg:
            return dish.veg_type == "veg"
        case Diet.jain:
            return dish.veg_type == "veg" and dish.jain_friendly
    return False  # an unknown diet allows nothing


def dish_violations(user: User, dish: Dish, also_avoid: frozenset[str] = frozenset()) -> list:
    """Why this user must not get this dish. Empty means it is fine."""
    found = []
    hits = sorted((set(user.allergens) | also_avoid) & set(dish.allergens))
    if hits:
        found.append(Violation("ALLERGEN", f"contains {', '.join(hits)}"))
    if not _diet_allows(user.diet, dish):
        kind = "not Jain-friendly" if user.diet == Diet.jain else f"{dish.veg_type} dish"
        found.append(Violation("DIET", f"{kind}, and the user's diet is {user.diet}"))
    return found


def ensure_dish_allowed(user: User, dish: Dish) -> None:
    if found := dish_violations(user, dish):
        reasons = "; ".join(v.message for v in found)
        raise DomainError(
            f"{found[0].code}_BLOCKED",
            f"{dish.name} ({dish.id}) cannot be ordered: {reasons}. This rule comes from the "
            "user's profile and cannot be overridden here. Suggest a different dish.",
            409,
            dish_id=dish.id,
            violations=[v.code for v in found],
        )


def ensure_can_serve(user: User, restaurant: Restaurant) -> None:
    if not restaurant.is_open:
        raise DomainError(
            "RESTAURANT_CLOSED",
            f"{restaurant.name} is closed and cannot take orders.",
            409,
            restaurant_id=restaurant.id,
        )
    if restaurant.city != user.city:
        raise DomainError(
            "OUT_OF_AREA",
            f"{restaurant.name} is in {restaurant.city}. The user's address is in {user.city}.",
            409,
            restaurant_id=restaurant.id,
        )


def reasons_to_ask_again(user: User, total: int) -> list[str]:
    """Totals that need a second, separate yes from the user."""
    limit = get_settings().high_value_threshold
    reasons = []
    if total > limit:
        reasons.append(f"The total of ₹{total} is above ₹{limit}.")
    if user.default_budget is not None and total > user.default_budget:
        reasons.append(f"The total of ₹{total} is above the user's ₹{user.default_budget} budget.")
    return reasons
