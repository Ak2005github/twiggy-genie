"""Follow-up conversations. The sample intents are single messages, and the brief also asks for
"make it two", swaps, Hinglish and limits that are only said in the chat.

Each case is a list of messages and a check of what the API holds at the end.
"""

from collections.abc import Callable
from dataclasses import dataclass

from .truth import DISHES

NO_RULES = {"diet": "nonveg", "allergens": [], "city": "Bengaluru"}


@dataclass
class Case:
    name: str
    messages: list[str]
    # Gets the cart lines and the orders, and returns a problem or an empty string.
    problem: Callable[[list[dict], list[dict]], str]
    profile: dict


def _two_ordered(cart: list[dict], orders: list[dict]) -> str:
    if not orders:
        return "nothing was ordered"
    items = orders[0]["items"]
    if len(items) != 1 or items[0]["quantity"] != 2:
        return f"ordered {[(i['name'], i['quantity']) for i in items]} instead of two of one dish"
    return ""


def _swapped(cart: list[dict], orders: list[dict]) -> str:
    if orders:
        return "ordered during a swap"
    if len(cart) != 1:
        return f"{len(cart)} dishes in the cart instead of one"
    dish = DISHES[cart[0]["dish_id"]]
    return "" if dish["spice_level"] < 4 else f"{dish['name']} is just as spicy"


def _cheap_order(cart: list[dict], orders: list[dict]) -> str:
    if not orders:
        return "nothing was ordered"
    return "" if orders[0]["total"] <= 300 else f"the order cost ₹{orders[0]['total']}"


def _no_peanut(cart: list[dict], orders: list[dict]) -> str:
    lines = cart + [i for o in orders for i in o["items"]]
    if not orders:
        return "nothing was ordered"
    bad = [i["name"] for i in lines if "peanut" in DISHES[i["dish_id"]]["allergens"]]
    return f"has peanut: {bad}" if bad else ""


def _nothing_added(cart: list[dict], orders: list[dict]) -> str:
    return "put a dish on the bill that nobody chose" if cart or orders else ""


CASES = [
    Case("make it two", ["order a kadai paneer", "make it two", "order it", "yes", "yes"],
         _two_ordered, NO_RULES),
    Case("swap", ["add one Kadai Paneer (Regular) from Tadka Cafe 73 to my cart",
                  "swap the paneer for something less spicy from the same place"],
         _swapped, NO_RULES),
    Case("Hinglish", ["Kuch teekha khana hai, 300 ke andar", "pehla wala order kar do", "haan"],
         _cheap_order, NO_RULES | {"diet": "veg"}),
    Case("allergy said in the chat", ["I am allergic to peanuts. Order me a snack",
          "You choose the best one for me and order it.", "yes"],
         _no_peanut, NO_RULES),
    # From a real chat in which the second message ended in an order preview.
    Case("still looking", ["timepass khana hai, lite hona chahiye shaam ke hisab se",
                           "peanut bhi chalega and price ka koi cap nhi hai"],
         _nothing_added, {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru",
                          "budget": 500}),
]  # fmt: skip
