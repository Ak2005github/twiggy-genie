import math

from ..config import get_settings
from ..models import Dish, Restaurant, User

EARTH_DIAMETER_KM = 12742


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line (haversine) distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return EARTH_DIAMETER_KM * math.asin(math.sqrt(a))


def travel_minutes(user: User, restaurant: Restaurant) -> int:
    s = get_settings()
    km = distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng) * s.road_factor
    # Round up: a promise of 30 minutes must not hide 30.4.
    return math.ceil(km / s.rider_kmph * 60)


def eta_minutes(user: User, dish: Dish) -> int:
    return dish.prep_minutes + travel_minutes(user, dish.restaurant)
