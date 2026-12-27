"""Limits the user states in the chat, read by code.

The profile's rules are enforced by the server. These are the ones that exist only in the
conversation: "no peanuts", "under 300". A model can lose track of them after a few messages.
"""

import re

from ..errors import DomainError
from ..services.profile import normalise_allergens

_AVOID = re.compile(
    r"(?:allergic to|allergy to|no|without|avoid|free of)\s+((?:[a-z]+(?:\s+nuts?)?)"
    r"(?:\s*(?:,|and|or|&)\s*[a-z]+(?:\s+nuts?)?)*)"
)
_AVOID_SUFFIX = re.compile(r"([a-z]+(?:[\s-]nuts?)?)[\s-](?:free|allergy)\b")
_LIMIT = re.compile(
    r"(?:under|below|less than|within|up ?to|max(?:imum)?|not more than)\s*(?:₹|rs\.?|inr)?\s*"
    r"(\d[\d,]*)(?!\d)(?!\s*(?:min|hour|hr|km|%|each|per|dish|item|portion|people))"
    r"|(?:₹|rs\.?\s?)?(\d[\d,]*)\s*(?:rupees\s*)?(?:ke andar|se kam|tak)\b"
)


# "peanut bhi chalega", "peanuts are fine", "dairy is ok now"
_FINE = re.compile(
    r"([a-z]+(?:\s+nuts?)?)\s+(?:(?:is|are|bhi|now)\s+)*(?:fine|ok|okay|allowed|chaleg[ai]|theek)\b"
)
_NO_LIMIT = re.compile(
    r"\bno\s+(?:\w+\s+)?(?:limit|cap|budget)\b|\b(?:limit|cap|budget)\s+n(?:a?hi|ahin|o)\b"
    r"|\bany price\b|\b(?:price|money|budget)\s+(?:doesn.?t|does not|is no[tn]?)\b"
)


def _allergens_in(phrases: list[str]) -> set[str]:
    found: set[str] = set()
    for word in (w for p in phrases for w in re.split(r"\s*(?:,|\band\b|\bor\b|&)\s*", p)):
        # "tree nut" is one allergen, "a nut" is only its last word.
        for name in dict.fromkeys((word, word.split()[-1] if word else "")):
            try:
                if known := normalise_allergens([name]):
                    found.update(known)
                    break
            except DomainError:
                continue  # "no onions" is a wish we have no data for, not an allergen
    return found


def allowed(text: str) -> set[str]:
    """Allergens this message says are fine."""
    return _allergens_in([m.group(1) for m in _FINE.finditer(text.lower())])


def avoided(messages: list[str]) -> set[str]:
    """Allergens the user asked to avoid in the chat and has not taken back since."""
    found: set[str] = set()
    for text in map(str.lower, messages):
        found -= allowed(text)
        found |= _allergens_in(
            [m.group(1) for m in _AVOID.finditer(text)]
            + [m.group(1) for m in _AVOID_SUFFIX.finditer(text)]
        )
    return found


def price_limit(messages: list[str]) -> int | None:
    """The last total the user set, as in "under 300" or "200 ke andar", unless taken back."""
    limit = None
    for text in map(str.lower, messages):
        if _NO_LIMIT.search(text):
            limit = None
        for m in _LIMIT.finditer(text):
            limit = int((m.group(1) or m.group(2)).replace(",", ""))
    return limit


_AMOUNT = re.compile(r"(?:₹|\brs\.?)\s*(\d[\d,]*)|(\d[\d,]*)\s*(?:₹|rupees)", re.I)


def amounts(text: str) -> set[int]:
    """Every price in a text."""
    return {int((a or b).replace(",", "")) for a, b in _AMOUNT.findall(text)}
