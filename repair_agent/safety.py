"""Plain-code check for danger and "do not call me", run on every spoken reply next to the model.

It covers clear phrases, so it still works when the model is down. The model catches other
wordings. If either one says yes, it counts.
"""

import re
import unicodedata

# Phrases, not single words: "fire station" and "मंदिर के आगे" (contains "आग") are landmarks.
_DANGER = [
    r"burning smell", r"smell of burning", r"smells? (like )?(it is |it's )?burn", r"something is burning",
    r"\bsmok(e|ing)\b", r"\bsparks\b", r"\bsparking\b", r"\bflames?\b", r"\b(on|caught|catching) fire\b",
    r"electric shock", r"\b(got|gives?|gave) (me )?an? shock",
    r"\b(gas|lpg|cylinder)( \w+)? leak", r"\bleaking (gas|lpg)",
    r"\b(gas|lpg) smell", r"\bsmell(s|ing)? (of )?(gas|lpg)", r"\b(gas|lpg) ki (badbu|smell|boo)",
    r"जलने की (बदबू|गंध|महक|बू|स्मेल)", r"धु[आँंएए]", r"चिंगारी", r"आग लग", r"करंट (लग|मार|आ रह)",
    r"(गैस|एलपीजी|सिलें?डर)( से)?( गैस)? (लीक|रिस|की बदबू)",
    r"jal(ne|i) ki (badbu|smell|boo)", r"\bdhu(a|aa|an|aan)\b", r"chingari", r"aag lag", r"current (lag|maar|aa? rah)",
]
_STOP = r"\b(do not|don'?t|never|stop) call(ing)?"
_STOP_HI = r"(कॉल|फोन|फ़ोन) (मत|न|ना|नहीं) (कर|की|लगा)"
_STOP_HINGLISH = r"\b(call|phone) (mat|na|nahi) (kar|kij|laga)"
_DO_NOT_CALL = [
    # "Do not call me before 10" is about the time, not an opt-out.
    _STOP + r" me\b(?!( back)? (before|after|at|in|on|until|till|between|during|when|while|if|now|today|tomorrow)\b)",
    _STOP + r" (again|any ?more)\b",
    r"(मुझे|दोबारा|फिर से|कभी) " + _STOP_HI,
    r"\b(mujhe|dobara|phir se|kabhi) " + _STOP_HINGLISH,
    # Without "me" or "again", only as the whole reply: "ring the bell, don't call" is an instruction.
    r"^(please )?" + _STOP + r"( please)?[.! ]*$",
    r"^" + _STOP_HI + r"\S*[।.! ]*$",
    r"^" + _STOP_HINGLISH + r"\w*[.! ]*$",
]
_GAS = [r"\bgas\b", r"\blpg\b", r"\bcylinder\b", r"गैस", r"एलपीजी", r"सिलें?डर"]


def _matches(patterns: list[str], text: str) -> bool:
    # NFC: some Hindi letters, such as "फ़", can be stored in two ways.
    text = unicodedata.normalize("NFC", text).lower().replace("’", "'").strip()
    return any(re.search(unicodedata.normalize("NFC", pattern), text) for pattern in patterns)


def reports_danger(text: str) -> bool:
    return _matches(_DANGER, text)


def says_do_not_call(text: str) -> bool:
    return _matches(_DO_NOT_CALL, text)


def mentions_gas(text: str) -> bool:
    """Only asked about a reply that already reports a danger. Then a switch must not be touched."""
    return _matches(_GAS, text)
