"""One normal form for a spoken order, before Jarvis tries to understand it.

"Jarvis, könntest du bitte mal das Küchenlicht auf zwanzig Prozent dimmen, danke"
-> "das licht in der küche auf 20 prozent dimmen"

Only words that never change the meaning are removed. The original sentence still goes to Gemini.
"""

from __future__ import annotations

import re

from .when import word_number

WAKE = r"(?:hey |hallo |ok |okay )?(?:jarvis|jarviz|jarwis|javis|jervis|dschawis|dschavis)"
# Polite or filling words anywhere in an order. "nicht", "kein" and every content word stay.
_FILLERS = r"bitte|danke|dankeschön|mal|doch|eben|kurz|schnell|einfach|gerade mal|einmal|ruhig|halt|bitteschön"
_LEADS = (
    r"(?:ich möchte|ich will|ich hätte gerne?|ich hätte|ich brauche|wir brauchen|ich wünsche mir|"
    r"kannst du|könntest du|würdest du|magst du|kann ich|sei so gut und|sei so nett und|wärst du so nett und|"
    r"tu mir einen gefallen und|jetzt|so|also|ok|okay|ja|na)(?: (?:mir|uns|bitte))*"
)
# Number words only where they are clearly a value, so "ein Licht" keeps its article.
_ARTICLE_LIKE = {"ein", "eine", "einen", "einer", "eines", "einem"}
# English words in the shared number table; in German "an" is a preposition or "on".
_NOT_NUMBERS = {"a", "an", "one"}
_WISH = re.compile(r"^(?:ich hätte gerne?|ich möchte gerne?|ich brauche|wir brauchen|ich will|ich wünsche mir|mach mir|mach uns|mach) "
                   r"(?:(?:mal|bitte|etwas|ein bisschen|noch) )*licht\b(?P<rest>.*)$")
_ACTION_WORD = re.compile(r"\b(?:an|ein|aus|auf|zu|hoch|runter|heller|dunkler|einschalten|ausschalten|anmachen|ausmachen)\b")
_UNIT = r"(?:prozent|%|grad|°|minuten?|stunden?|sekunden?|uhr|stufe)"


def _numbers(text: str) -> str:
    words = text.split(" ")
    out: list[str] = []
    for index, word in enumerate(words):
        value = word_number(word) if not word.isdigit() else None
        after = words[index + 1] if index + 1 < len(words) else ""
        before = words[index - 1] if index else ""
        if value is not None and word not in _NOT_NUMBERS and not re.fullmatch(r"\d+(?:\.\d+)?", word):
            clear = word not in _ARTICLE_LIKE or re.fullmatch(_UNIT, after) or before in {"auf", "stufe"}
            # "halb" stays: "auf halb" and "halb sieben" have their own handling.
            if clear and word not in {"halb", "halbe", "halben"}:
                out.append(f"{value:g}")
                continue
        out.append(word)
    text = " ".join(out)
    # "21 komma 5" -> "21.5"
    return re.sub(r"\b(\d+) komma (\d)\b", r"\1.\2", text)


def basic(text: str) -> str:
    """Lower case, no punctuation, no wake word, no filler words, numbers as digits."""
    text = (text or "").casefold()
    text = re.sub(r"(\d),(\d)", r"\1.\2", text)
    text = text.replace("%", " prozent ").replace("°c", " grad ").replace("°", " grad ")
    text = re.sub(r"[!?;:„“\"',()\[\]]", " ", text)
    text = re.sub(r"\.(?!\d)|(?<!\d)\.", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(rf"^{WAKE}\b\s*", "", text)
    text = re.sub(rf"\s*\b{WAKE}$", "", text)
    wish = _WISH.match(re.sub(rf"\b(?:{_FILLERS})\b ?", "", text))
    if wish and not _ACTION_WORD.search(wish["rest"]):
        # "Ich hätte gern Licht im Esszimmer", "Mach mal Licht in der Küche": a wish for light is "an".
        text = f"licht{wish['rest']} an"
    for _ in range(3):
        stripped = re.sub(rf"^{_LEADS}\b\s*", "", text)
        if stripped == text:
            break
        text = stripped
    text = re.sub(rf"\b(?:{_FILLERS})\b", " ", text)
    text = re.sub(r"\s+(?:ja|okay|ok|gell|ne|oder)$", "", re.sub(r"\s+", " ", text).strip())
    text = _numbers(re.sub(r"\s+", " ", text).strip())
    return re.sub(r"\s+", " ", text).strip()


# Device words that end a compound with a room in front: "Küchen|licht", "Kinderzimmer|rollo".
_DEVICE_TAILS = ("beleuchtung", "lichter", "licht", "lampen", "lampe", "leuchte", "rollläden", "rollladen", "rolläden",
                 "rolladen", "rollos", "rollo", "jalousien", "jalousie", "raffstores", "raffstore", "heizung", "fenster")


def _stems(room: str) -> set[str]:
    room = room.casefold()
    stems = {room, room + "s", room + "n", room.replace(" ", "")}
    if room.endswith("e"):
        stems |= {room + "n", room[:-1]}
    return stems


def rooms(text: str, room_names: dict[str, str], phrase) -> str:
    """ "küchenlicht aus" -> "licht in der küche aus". room_names maps spoken names to Loxone rooms."""
    words = text.split(" ")
    for index, word in enumerate(words):
        for tail in _DEVICE_TAILS:
            if not word.endswith(tail) or len(word) <= len(tail) + 1:
                continue
            head = word[: -len(tail)]
            for spoken, room in room_names.items():
                if " " not in spoken and head in _stems(spoken):
                    words[index] = f"{tail} {phrase(room).casefold()}"
                    break
            else:
                continue
            break
    return " ".join(words)
