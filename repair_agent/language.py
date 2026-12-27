"""Plain-code reading of the answer to "For English, press 1. For Hindi, press 2"."""

import re
import unicodedata

_KEYS = {
    "en": {"1", "१", "one", "ek", "एक", "वन"},
    "hi": {"2", "२", "two", "do", "दो", "टू"},
}
_FILLER = {"press", "number", "option", "please", "दबाएँ", "नंबर"}
_HINDI = r"\bhindi\b|हिंदी|हिन्दी"
_ENGLISH = r"\benglish\b|\bangrez[iy]\b|\bangreji\b|इंग्?लिश|अ[ंँ]ग्?रेज\u093c?ी"
_NOT = r"\bnot\b|n['’]t\b|\bcannot\b|\bnahin?\b|नहीं|नही"


def _clean(reply: str) -> str:
    # NFC: some Hindi letters, such as "ज़", can be stored in two ways.
    return unicodedata.normalize("NFC", reply).lower().strip(" .,!?।")


def key_language(reply: str) -> str | None:
    """Pressed or said as a number: 1, "1.", "one", "press 1", "एक"."""
    words = [word for word in _clean(reply).split() if word not in _FILLER]
    return next((language for language, keys in _KEYS.items() if len(words) == 1 and words[0] in keys), None)


def names_a_language(reply: str) -> bool:
    return bool(re.search(f"{_HINDI}|{_ENGLISH}", _clean(reply)))


def chosen_language(reply: str) -> str | None:
    """A number, a language by name, or a whole sentence in Hindi. None if it is not clear, so we ask again."""
    if language := key_language(reply):
        return language
    reply = _clean(reply)
    if names_a_language(reply):
        hindi, english = bool(re.search(_HINDI, reply)), bool(re.search(_ENGLISH, reply))
        if hindi == english or re.search(_NOT, reply):  # "Hindi or English?", "I do not speak Hindi"
            return None
        return "hi" if hindi else "en"
    # One or two words, such as "हैलो", do not show which language someone wants.
    return "hi" if len(re.findall(r"[\u0900-\u097f]+", reply)) >= 3 else None
