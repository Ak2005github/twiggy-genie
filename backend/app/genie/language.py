"""The language the user writes in, and the sentences that code writes in it."""

import re

# Words that are common in Hinglish and are not English words.
_HINGLISH = {
    "hai", "hain", "hona", "hoga", "chahiye", "chahie", "mujhe", "muje", "mera", "meri",
    "kuch", "koi", "kya", "kaise", "kaun", "kaunsa", "nahi", "nahin", "nhi", "bhi", "aur",
    "ka", "ki", "ke", "ko", "mein", "wala", "wali", "wale", "karo", "kardo", "kar", "dikhao",
    "dikha", "batao", "bata", "khana", "khane", "andar", "shaam", "subah", "raat", "abhi",
    "thoda", "zyada", "accha", "acha", "theek", "thik", "chalega", "chalegi", "pehla",
    "doosra", "dusra", "teesra", "mangwa", "manga", "lagega", "bhook", "teekha", "halka",
    "meetha",
}  # fmt: skip
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")

# Sent by a tap in the app, so they say nothing about the user's language.
_BUTTONS = re.compile(
    r"(More options|Order (number \d|what is on my bill|my usual|.+ from .+ \d+$))"
)

ENGLISH, HINGLISH, HINDI = "English", "Hinglish", "Hindi"


def language_of(messages: list[str]) -> str:
    """The language of the last message that is long enough to tell."""
    for text in reversed(messages):
        if _BUTTONS.match(text):
            continue
        if _DEVANAGARI.search(text):
            return HINDI
        words = re.findall(r"[a-z]+", text.lower())
        if sum(w in _HINGLISH for w in words) >= 2:
            return HINGLISH
        if len(words) >= 3:
            return ENGLISH
    return ENGLISH


REPLY_IN = {
    HINGLISH: "The user writes Hinglish. Reply in simple Hinglish: Hindi in English letters.",
    HINDI: "The user writes Hindi. Reply in simple Hindi, in Devanagari.",
}

_SAY = {
    "ask": (
        "{items} from {restaurant}, ₹{total} in total. Place the order?",
        "{restaurant} se {items}, total ₹{total}. Order kar dein?",
    ),
    "ask_again": (
        "Just checking once more. {reasons} Nothing is ordered yet. Go ahead?",
        "Ek baar aur confirm kar lein. {reasons} Abhi kuch order nahi hua hai. Aage badhein?",
    ),
    "declined": (
        "Okay, nothing was ordered. Your cart is still there.",
        "Theek hai, kuch order nahi hua. Aapka cart waise hi hai.",
    ),
    "allergy": (
        "Your profile lists an allergy to {allergens}, so I leave those dishes out. "
        "You can change that under Profile.",
        "Aapke profile mein {allergens} ki allergy hai, isliye woh dishes nahi dikhayi. "
        "Aap ise Profile mein badal sakte hain.",
    ),
    "feel_like": (
        "What do you feel like eating? A dish, a cuisine, or just something spicy or light?",
        "Kya khane ka mann hai? Koi dish, cuisine, ya bas teekha ya halka bata dein.",
    ),
    "which": ("Which one would you like?", "Inmein se kaunsa chahiye?"),
}


def say(key: str, language: str, **values) -> str:
    # Hindi speakers read Hinglish too, so two versions are enough for these short lines.
    return _SAY[key][language != ENGLISH].format(**values)
