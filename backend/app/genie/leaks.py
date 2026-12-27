"""Keep a model's private reasoning out of the chat.

Seen on the live site with Gemini: "The user said "something nice", which is too vague to
search. Rule: ... What kind of food are you in the mood for?" Only the last sentence was meant
for the user.
"""

import re

# Genie speaks to "you". A sentence about "the user" is the model talking to itself.
_TALKS_TO_ITSELF = re.compile(
    r"\bthe user(?:'s|\u2019s)?\b|^\W*(?:rule|rules|instruction|note to self|thought|thinking"
    r"|reasoning|analysis|plan|step \d+)\b\s*:|</?think|\b(?:system prompt|preview_order"
    r"|add_to_cart|search_restaurants|instead_of|order_now)\b",
    re.I,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"'\u201d\u2019)]*\s*(?=[A-Z\u0900-\u097f\"\u201c'(])|\n+")


def _normal(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def leaks(text: str, prompt: str) -> bool:
    return any(_private(s, _normal(prompt)) for s in _SENTENCE_END.split(text))


def _private(sentence: str, prompt: str) -> bool:
    words = _normal(sentence)
    copied = len(words) >= 14 and words in prompt
    return copied or bool(_TALKS_TO_ITSELF.search(sentence))


def without_leaks(text: str, prompt: str) -> str:
    """The text without the sentences that were not meant for the user."""
    if not leaks(text, prompt):
        return text
    known = _normal(prompt)
    kept = [s.strip() for s in _SENTENCE_END.split(text) if s and not _private(s, known)]
    return " ".join(s for s in kept if _normal(s))
