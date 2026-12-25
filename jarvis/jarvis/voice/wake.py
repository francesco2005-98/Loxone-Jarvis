"""The spellings speech recognition produces for "Jarvis" and "Friday"."""

from __future__ import annotations

import re

from .. import persona

# Known spellings, then the shape of the near misses Kroko writes ("Javas", "Jervus",
# "Jahwest", "Dervis"): J, Dsch, Tsch or D, a vowel, maybe r/l/h, v or w, a vowel, an s sound.
JARVIS_WORD = (
    r"(?:jarvis|jarviz|jarwis|jarvi|jarves|javis|jervis|dschawis|dschavis|dschaavis|tschawis|tschavis|chavis"
    r"|ja,? wis"
    r"|(?:j|dsch|tsch|d)[aeiouä]{1,2}[rlh]?[vw][aeiou]{1,2}(?:s|ss|ce|st|z))"
)
# What Kroko and Parakeet make of "Friday": "Fraidei", "Fridi", "Feide", "Feidi", "Frei day". Only shapes that are no
# German words. "Freitag", "Freude", "Frieda", "Beide" and "Weil die" stay what they are.
FRIDAY_WORD = (
    r"(?:fr(?:i|y|ai|ei)[ -]?d(?:ay|ey|ai|ei)|fried(?:ay|ey|ai|ei)|fr(?:i|y|ai)d[iy]|fr(?:i|ai)de|p?f(?:ei|ai)d[iy]|p?feide|feidey|feiday)"
)
# Either name, for patterns that only skip it.
WAKE_WORD = rf"(?:{JARVIS_WORD}|{FRIDAY_WORD})"
_WAKE = {
    persona.JARVIS: re.compile(rf"\b{JARVIS_WORD}\b", re.IGNORECASE),
    persona.FRIDAY: re.compile(rf"\b{FRIDAY_WORD}\b", re.IGNORECASE),
}
_GREETING = r"^\s*(?:(?:hey|hallo|hi|okay|ok)[ ,!-]+)?"
_ADDRESS = {
    persona.JARVIS: re.compile(
        _GREETING + r"(?:jarvis|jarviz|jarwis|javis|jervis|dschawis|dschavis)\b", re.IGNORECASE
    ),
    persona.FRIDAY: re.compile(rf"{_GREETING}{FRIDAY_WORD}\b", re.IGNORECASE),
}


# Called twice: "Jarvis! Jarvis, Licht an", with the hesitation in between.
_AGAIN = re.compile(rf"^(?:[\W_]*(?:ä+h*m?|hey|hallo)?[\W_]*{WAKE_WORD}\b)+", re.IGNORECASE)


def says_name(text: str) -> bool:
    """The name of whoever is at work occurs in the text: boards that hear it would wake."""
    return _WAKE[persona.active()].search(text or "") is not None


def without_name(text: str, instead: str = "") -> str:
    return _WAKE[persona.active()].sub(instead, text or "")


def split_wake(text: str, either: bool = False) -> tuple[bool, str]:
    """(woke, rest): the wake word near the start of the sentence and what follows it.

    either: both names count. For a board that woke already, with an older firmware perhaps on the name of the other one.
    """
    match = _ADDRESS[persona.active()].match(text or "")
    if match is None and either:
        match = next(filter(None, (address.match(text or "") for address in _ADDRESS.values())), None)
    if match is None:
        return False, ""
    rest = _AGAIN.sub("", text[match.end() :]).strip(" \t,.;:!?-–—\"'„“")
    return True, rest


def has_words(text: str) -> bool:
    return sum(ch.isalpha() for ch in text or "") >= 2
