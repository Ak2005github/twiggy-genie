"""Decide in code whether a message is a plain yes or a plain no to an order preview.

This is strict on purpose. "yes but make it two" is not consent to what was shown, so it
goes to the model as a normal request and leads to a new preview.
"""

_YES = {
    "हाँ",
    "हां",
    "जी",
    "ठीक",
    "बिल्कुल",
    "yes",
    "y",
    "yeah",
    "yep",
    "yup",
    "sure",
    "ok",
    "okay",
    "confirm",
    "confirmed",
    "proceed",
    "absolutely",
    "definitely",
    "haan",
    "han",
    "haa",
    "haanji",
    "theek",
    "thik",
    "bilkul",
}
_YES_PHRASES = {
    "कर दो",
    "मंगवा दो",
    "go ahead",
    "go for it",
    "do it",
    "looks good",
    "place it",
    "place order",
    "place the order",
    "order it",
    "kar do",
    "kardo",
    "order kar do",
    "mangwa do",
}
_NO = {
    "no",
    "n",
    "nope",
    "nah",
    "cancel",
    "stop",
    "nahi",
    "nahin",
    "mat",
    "dont",
    "don't",
    "नहीं",
    "मत",
}
_POLITE = {
    "है",
    "कर",
    "दो",
    "प्लीज",
    "please",
    "thanks",
    "thank",
    "you",
    "ji",
    "hai",
    "bhai",
    "it",
    "that",
    "this",
    "now",
    "genie",
    "the",
    "order",
    "place",
    "go",
    "ahead",
    "do",
    "kar",
}


_PUNCTUATION = str.maketrans({c: " " for c in '.,!?;:()"\u0964'})


def _words(text: str) -> list[str]:
    # Split on spaces and punctuation, not on regex words, which breaks Hindi words at vowel signs.
    return text.lower().replace("\u2019", "'").translate(_PUNCTUATION).split()


def is_yes(text: str) -> bool:
    words = _words(text)
    if " ".join(w for w in words if w not in ("please", "genie", "now")) in _YES_PHRASES:
        return True
    return any(w in _YES for w in words) and all(w in _YES or w in _POLITE for w in words)


def is_no(text: str) -> bool:
    words = _words(text)
    return any(w in _NO for w in words) and all(w in _NO or w in _POLITE for w in words)
