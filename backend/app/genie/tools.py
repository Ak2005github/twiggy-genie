"""Translate between MCP tools and what a chat model sees.

Free LLM tiers limit tokens per minute, and the tool list is sent on every call, so both
directions are kept small.
"""

import json
from itertools import zip_longest
from typing import Any

from mcp_types import CallToolResult, Tool

from ..services.catalog import varied

# Small models write broken JSON for a tool without parameters, which Groq then refuses. In the
# first eval run this was behind 5 of 7 failures. One parameter to fill in avoids it.
PLACEHOLDER = {"go": {"type": "boolean", "description": "Always true"}}

# Genie's own addition to add_to_cart. Code then calls preview_order, which saves a model call.
ORDER_NOW = {
    "type": ["boolean", "null"],
    "description": "True if the user asked you to order. The app then shows the order preview",
}

# The other addition. As two calls, a small model removed the old dish and then stopped.
INSTEAD_OF = {
    "type": ["string", "null"],
    "description": "For a swap: id of the dish in the cart that this one replaces",
}


# Left out of what the model sees. The profile already decides veg, and models kept adding
# these without being asked.
HIDDEN = {"search_restaurants": {"veg_only", "limit", "dishes_per_restaurant"}}


def to_llm_tool(tool: Tool) -> dict:
    schema = tool.input_schema
    required = schema.get("required", [])
    properties = {
        name: _property(prop, optional=name not in required)
        for name, prop in schema.get("properties", {}).items()
        if name not in HIDDEN.get(tool.name, ())
    }
    if tool.name == "add_to_cart":
        properties |= {"order_now": ORDER_NOW, "instead_of": INSTEAD_OF}
    if not properties:
        properties, required = PLACEHOLDER, list(PLACEHOLDER)
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": " ".join((tool.description or "").split()),
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def _property(prop: dict, *, optional: bool) -> dict:
    """Shorten one property. Models often send null for "not needed", and some providers reject
    that before we ever see it, so every optional property accepts null."""
    out = {k: v for k, v in prop.items() if k not in ("title", "default", "anyOf")}
    for choice in prop.get("anyOf", []):
        if choice.get("type") != "null":
            out = {**{k: v for k, v in choice.items() if k != "title"}, **out}
    if optional and isinstance(out.get("type"), str):
        out["type"] = [out["type"], "null"]
        if "enum" in out:
            out["enum"] = [*out["enum"], None]
    return out


def parse_arguments(raw: str) -> dict[str, Any]:
    """Raises ValueError if this is not a JSON object. Nulls mean "not given"."""
    args = json.loads(raw or "{}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    return {k: v for k, v in args.items() if v is not None}


_DISH = ("id", "name", "price", "veg_type", "spice_level", "allergens", "rating", "eta_minutes")
_RESTAURANT = ("id", "name", "cuisine", "rating")
MAX_SHOWN = 5
SAFE = "Every dish here already fits this user's diet (including Jain) and allergies."


def _pick(source: dict, keys: tuple[str, ...]) -> dict:
    return {k: source[k] for k in keys if source.get(k) not in (None, [], "")}


def numbered(search: dict, skip: set[str] = frozenset()) -> list[dict]:
    """The dishes to show for a search, five at most, leaving out the ids in `skip`.

    The user and the model get this same list, so "the second one" means the same to both.
    """
    names = [r["name"] for r in search["restaurants"]]
    # The best of each restaurant first, then their second best, and so on.
    rounds = zip_longest(*(r["dishes"] for r in search["restaurants"]))
    dishes = [(d, name) for row in rounds for d, name in zip(row, names, strict=True) if d]
    dishes = [(d, name) for d, name in dishes if d["id"] not in skip]
    match search.get("sorted_by"):
        case "price":
            dishes.sort(key=lambda x: x[0]["price"])
        case "eta":
            dishes.sort(key=lambda x: x[0]["eta_minutes"])
        case _:
            dishes = varied(dishes, name=lambda x: x[0]["name"])
    return [
        {"number": n} | _pick(d, _DISH) | {"restaurant": name}
        for n, (d, name) in enumerate(dishes[:MAX_SHOWN], 1)
    ]


def dishes_for_llm(dishes: list[dict], restaurants: int) -> str:
    data = {"dishes_shown_to_user": dishes, "restaurants_found": restaurants, "note": SAFE}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def result_for_llm(name: str, result: CallToolResult) -> str:
    if result.is_error or result.structured_content is None:
        return "ERROR " + " ".join(getattr(c, "text", "") for c in result.content)
    data = result.structured_content
    if name == "search_restaurants" and data["restaurants"]:
        return dishes_for_llm(numbered(data), data["total_restaurants"])
    if name == "get_menu":
        # The model never sees a dish this user cannot have, so it cannot suggest one.
        data = {
            "restaurant": _pick(data["restaurant"], (*_RESTAURANT, "is_open")),
            "dishes": [_pick(d, _DISH) for d in data["dishes"] if d["allowed"]],
            "hidden_because_of_diet_or_allergens": data["blocked_count"],
            "note": SAFE,
        }
    else:
        # The model never sees a confirmation id, so it cannot use, repeat or leak one.
        data = {
            k: v
            for k, v in data.items()
            if v not in (None, [], "") and k not in ("confirmation_id", "expires_at", "next_step")
        }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
