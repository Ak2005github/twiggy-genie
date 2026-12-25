"""Turn what people type into the exact vocabulary the guardrails check against."""

import re

from ..errors import DomainError

ALLERGENS = ("dairy", "egg", "fish", "gluten", "peanut", "shellfish", "soy", "tree_nut")

# One word can mean several allergens. When in doubt, block more.
_ALIASES: dict[str, tuple[str, ...]] = {
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "paneer": ("dairy",),
    "cheese": ("dairy",),
    "butter": ("dairy",),
    "ghee": ("dairy",),
    "groundnut": ("peanut",),
    "moongphali": ("peanut",),
    "nut": ("peanut", "tree_nut"),
    "treenut": ("tree_nut",),
    "cashew": ("tree_nut",),
    "kaju": ("tree_nut",),
    "almond": ("tree_nut",),
    "badam": ("tree_nut",),
    "walnut": ("tree_nut",),
    "pistachio": ("tree_nut",),
    "wheat": ("gluten",),
    "maida": ("gluten",),
    "soya": ("soy",),
    "soybean": ("soy",),
    "prawn": ("shellfish",),
    "shrimp": ("shellfish",),
    "crab": ("shellfish",),
    "lobster": ("shellfish",),
    "crustacean": ("shellfish",),
    "seafood": ("fish", "shellfish"),
    "anda": ("egg",),
}
_NOTHING = {"", "none", "no", "na", "n/a", "nil", "nothing"}


def _lookup(word: str) -> tuple[str, ...] | None:
    for form in (word, word.removesuffix("s"), word.removesuffix("es")):
        for key in (form, form.replace(" ", "_"), form.replace(" ", "")):
            if key in ALLERGENS:
                return (key,)
            if key in _ALIASES:
                return _ALIASES[key]
    return None


def normalise_allergens(values: list[str]) -> list[str]:
    """Raise on anything we cannot check. Pretending to guard against it would be worse."""
    found: set[str] = set()
    unknown: list[str] = []
    for value in values:
        word = re.sub(r"[\s_-]+", " ", value.strip().lower())
        word = re.sub(r" (allergy|allergies|free)$", "", word)
        if word in _NOTHING:
            continue
        match = _lookup(word)
        if match:
            found.update(match)
        else:
            unknown.append(value)
    if unknown:
        raise DomainError(
            "UNKNOWN_ALLERGEN",
            f"We cannot check dishes for: {', '.join(unknown)}. "
            f"Allergens we can check: {', '.join(ALLERGENS)}.",
            422,
            unknown=unknown,
            supported=list(ALLERGENS),
        )
    return sorted(found)


# City centre, used until we know a better drop point.
CITIES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
_CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi",
                 "madras": "Chennai", "poona": "Pune"}  # fmt: skip


def normalise_city(value: str) -> str:
    key = " ".join(value.lower().split())
    if key in _CITY_ALIASES:
        return _CITY_ALIASES[key]
    for city in CITIES:
        if city.lower() == key:
            return city
    raise DomainError(
        "UNKNOWN_CITY",
        f"Twiggy does not deliver in {value!r}. Cities: {', '.join(CITIES)}.",
        422,
        supported=list(CITIES),
    )
