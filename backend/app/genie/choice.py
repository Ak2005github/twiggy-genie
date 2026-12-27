"""Has the user picked something, or are they still looking?

A model is too eager here: told "peanuts are fine too, and there is no price cap", it put a
dish on the bill. So a dish is added only after a message that asks for one. This is a
necessary sign, not proof. The model still decides, and the preview still needs a yes.
"""

import re

from .consent import is_yes

_ASKS = re.compile(
    r"\b(order|add|buy|book|send|choose|pick|decide|take|usual|same again|repeat|get me|surprise"
    r"|i(?:'ll| will) have|go (?:with|for)|make it|swap|replace|change|instead"
    r"|first|second|third|fourth|fifth|last one|this one|that one|[1-5](?:st|nd|rd|th)"
    r"|(?:number|no\.?|option|#)\s*\d+"
    # Hinglish
    r"|mangwa\w*|manga\w*|kar ?do|de ?do|bhej\w*|le ?lo|daal\w*|dal do|badal\w*|chun\w*"
    r"|pehl[aie]|p[ae]hl[aie]|d(?:oo|u)sr[aie]|teesr[aie]|tisr[aie]|chauth[aie]|wahi|yahi)\b"
    r"|ऑर्डर|आर्डर|मंगा|मंगवा|कर दो|दे दो|पहला|पहली|दूसरा|दूसरी|तीसरा|चुन|जोड़|डाल|बदल",
    re.I,
)
_MORE = re.compile(
    r"\b(more|other|others|else|different|another|aur|alag|dusre|doosre)\b|और|दूसरे", re.I
)
# "10 dosas for the office", but not "30 minutes" or "200 ke andar"
_AMOUNT_OF_FOOD = re.compile(r"^\s*\d{1,2}\s+(?!min|rup|hour|ghant|people|log\b)[a-z]{3,}", re.I)
_SIZES = {"regular", "large", "special", "combo"}


def _words(text: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"[a-z]{3,}", text.lower())} - _SIZES


def picked(messages: list[str], dish_name: str) -> bool:
    """True if any of these messages asks for a dish, or names this one."""
    name = _words(dish_name)
    return any(
        _ASKS.search(text)
        or _AMOUNT_OF_FOOD.search(text)
        or is_yes(text)
        or text.strip().isdigit()
        or len(name & _words(text)) >= min(2, len(name) or 1)
        for text in messages
    )


def wants_more(text: str) -> bool:
    return bool(_MORE.search(text))


# Words that say nothing about which food. If a first message has only these, ask.
_SAYS_NOTHING = set(
    [
        "a",
        "an",
        "the",
        "some",
        "any",
        "something",
        "anything",
        "i",
        "im",
        "am",
        "me",
        "my",
        "we",
        "us",
        "want",
        "wanna",
        "would",
        "like",
        "feel",
        "feeling",
        "to",
        "eat",
        "eating",
        "have",
        "get",
        "order",
        "food",
        "dish",
        "meal",
        "please",
        "hey",
        "hi",
        "hello",
        "nice",
        "good",
        "great",
        "tasty",
        "yummy",
        "delicious",
        "best",
        "hungry",
        "really",
        "very",
        "so",
        "for",
        "today",
        "now",
        "of",
        "and",
        "kuch",
        "koi",
        "mujhe",
        "muje",
        "khana",
        "khaana",
        "khane",
        "hai",
        "accha",
        "acha",
        "achha",
        "badhiya",
        "mast",
        "bhook",
        "lagi",
        "hu",
        "hoon",
        "chahiye",
        "order",
        "karna",
        "do",
        "dena",
    ]
)


def too_vague(text: str) -> bool:
    """ "something nice" or "kuch accha khana hai", but not "something spicy" or "surprise me"."""
    words = re.findall(r"[^\W_]+", text.lower().replace("'", "").replace("\u2019", ""))
    return bool(words) and all(w in _SAYS_NOTHING for w in words)
