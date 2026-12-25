"""Facts about the 46 base dishes that the dataset does not carry.

`course` makes "a dessert" or "something light" searchable. EXTRA_ALLERGENS adds what
the dataset's tags leave out. Tags are only ever added, never removed.
"""

COURSES: dict[str, set[str]] = {
    "dessert": {
        "Chocolate Brownie",
        "Fruit Custard",
        "Gulab Jamun",
        "Peanut Chikki",
        "Rasmalai",
    },
    "snack": {
        "Bhel Puri",
        "Chicken Kathi Roll",
        "Dabeli",
        "Fish Fry",
        "Medu Vada",
        "Pani Puri",
        "Sprouts Chaat",
        "Vada Pav",
    },
    "light": {
        "Grilled Chicken Bowl",
        "Idli Sambar",
        "Millet Khichdi",
        "Paneer Tikka Salad",
        "Quinoa Salad",
        "Rava Upma",
    },
    "side": {"Jeera Rice"},
}

EXTRA_ALLERGENS: dict[str, set[str]] = {"Fish Fry": {"fish"}}

SIZES = (" (Regular)", " (Large)", " (Special)", " (Combo)")


def base_name(name: str) -> str:
    for size in SIZES:
        name = name.removesuffix(size)
    return name


def course_for(name: str) -> str:
    base = base_name(name)
    return next((course for course, names in COURSES.items() if base in names), "main")
