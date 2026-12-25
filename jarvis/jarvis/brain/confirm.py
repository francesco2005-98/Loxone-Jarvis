"""Spoken confirmation for alarm, lock, garage and Config changes.

Decided locally on the transcript, never by the language model.
"""

from __future__ import annotations

import re
from enum import Enum

# Gates, the alarm, deleting and storing take only a sentence that is a clear yes from its first word on. "Mach das" is also
# what is left of a cut "Mach das Licht aus", and "ja, dann" of small talk. "Ja, macht das" is the usual mishearing.
# "Ja ja" brushes somebody off and is none.
_CALL = r"(?:jarvis|friday|sir|boss|bitte|please|ok|okay)"
_DO = r"(?:(?:dann )?(?:mache?|macht|tu) (?:das|es))"
_YES = re.compile(rf"(?:{_CALL} )*(?:ja|jawohl|yes|yep|(?:ja )?(?:ich )?bestätigt?e?|(?:ja )?einverstanden)"
                  rf"(?: (?:{_CALL}|gerne?|genau|klar|natürlich|sicher|unbedingt))*(?: {_DO}| do it)?(?: {_CALL})*")
# Enough for a harmless offer: "Gerne, mach das", "Klar, bitte", "Okay". What follows the friendly word has to agree as well.
_AGREE = r"(?:ja|jo|jep|joa|gerne?|klar|sicher|unbedingt|bitte|okay|ok|genau|natürlich|gut|sehr gerne?|aber gerne?|na klar|von mir aus|sure|please|yeah|yes)"
_AGREED = re.compile(rf"{_AGREE}(?: (?:{_AGREE}|{_CALL}|doch|danke|mal))*(?: {_DO}| do it)?(?: (?:{_CALL}|danke))*|{_DO}(?: (?:{_CALL}|gerne?|ruhig))*|do it(?: please)?|ja mache?")
_NO_WORDS = {"nein", "nee", "nö", "no", "nicht", "abbrechen", "abbruch", "stopp", "stop", "cancel", "lieber", "warte", "wait", "don't", "dont"}


class Answer(str, Enum):
    YES = "yes"
    NO = "no"
    UNCLEAR = "unclear"


def _words(text: str) -> list[str]:
    cleaned = re.sub(r"[^\wäöüß' ]+", " ", text.lower())
    return [w for w in cleaned.split() if w]


def classify(text: str) -> Answer:
    words = _words(text)
    if not words:
        return Answer.UNCLEAR
    if any(w in _NO_WORDS for w in words):
        return Answer.NO
    return Answer.YES if _YES.fullmatch(" ".join(words)) else Answer.UNCLEAR


def agrees(text: str) -> bool:
    """A yes in the casual words that are enough for a harmless offer, never for a gate, the alarm, deleting or storing."""
    return classify(text) == Answer.YES or bool(_AGREED.fullmatch(" ".join(_words(text))))
