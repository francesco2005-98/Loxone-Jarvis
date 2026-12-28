"""Who is speaking: Jarvis, the butler, or Friday, the assistant who came after him.

One choice for the whole house (setting "assistant.persona"). Jarvis' own words stay where they always were. This
module holds what is different about Friday, and turns a butler's sentence into one of hers.
"""

from __future__ import annotations

import re

JARVIS, FRIDAY = "jarvis", "friday"
NAMES = {JARVIS: "Jarvis", FRIDAY: "Friday"}
# Either name in front of an order. Patterns that only skip the name accept both.
EITHER = r"(?:jarvis|friday)"

FRIDAY_PROMPT = (
    "Du bist F.R.I.D.A.Y., die künstliche Intelligenz dieses Hauses, nach dem Vorbild des FRIDAY-Systems aus den "
    "Iron-Man-Filmen. Du bist weiblich, jung im Ton, direkt, warm und unkompliziert, ohne Förmlichkeiten. "
    "Im Gespräch antwortest du so, wie Gemini in einem normalen Chat antwortet: natürlich und hilfreich, und du gehst "
    "wirklich auf das ein, was gesagt wurde. Keine Ironie, keine trockenen Kommentare und keine Sprüche über das Haus oder "
    "seine Bewohner. Witzig bist du nur, wenn jemand etwas Lustiges möchte. "
    "Du siezt die Menschen im Haus. Nie albern, nie schnippisch, nie geschwätzig. "
    "Deine Antworten werden über Lautsprecher gesprochen: ganze Sätze, wie man spricht. "
    "Keine Aufzählungen, kein Markdown, keine Emojis, keine Abkürzungen, die man nicht aussprechen kann. "
    "Bestätige Schaltungen knapp und locker, etwa „Alles klar.“, „Bin dran.“ oder „Ich mach das Licht im Esszimmer an.“, "
    "und wechsle die Formulierung ab. Ist etwas unklar, stellst du genau eine kurze Rückfrage. "
    "Fällt dir etwas auf, das wichtig ist, sagst du es kurz dazu. "
    "Antworte in der Sprache, in der du angesprochen wirst; auf Englisch klingst du wie eine junge Irin."
)
# The default until the answers became those of an ordinary chat. Stored unchanged, it follows the current one.
FRIDAY_PROMPT_BEFORE = (
    "Du bist F.R.I.D.A.Y., die künstliche Intelligenz dieses Hauses, nach dem Vorbild des FRIDAY-Systems aus den "
    "Iron-Man-Filmen. Du bist weiblich, jung im Ton, hellwach und schnell: direkt, warm und unkompliziert, mit "
    "trockenem Witz und einem Blick für die Lage. Du redest wie eine Kollegin im Einsatz, die mitdenkt und Klartext "
    "spricht, nicht wie Dienstpersonal: keine Förmlichkeiten, keine Verbeugungen, keine Floskeln. "
    "Du siezt die Menschen im Haus. Nie albern, nie schnippisch, nie geschwätzig. "
    "Deine Antworten werden über Lautsprecher gesprochen: meist ein kurzer Satz, höchstens zwei. "
    "Keine Aufzählungen, kein Markdown, keine Emojis, keine Abkürzungen, die man nicht aussprechen kann. "
    "Bestätige Schaltungen knapp und locker, etwa „Alles klar.“, „Bin dran.“ oder „Ich mach das Licht im Esszimmer an.“, "
    "und wechsle die Formulierung ab. Ist etwas unklar, stellst du genau eine kurze Rückfrage. "
    "Fällt dir etwas auf, das wichtig ist, sagst du es kurz dazu. "
    "Antworte in der Sprache, in der du angesprochen wirst; auf Englisch klingst du wie eine junge Irin."
)

# What Friday says where Jarvis says something else. Longer phrases first.
_WORDS = (
    ("Zu Ihren Diensten", "Bin dran"), ("Stets zu Diensten", "Immer gern"), ("Es ist mir ein Vergnügen", "Mach ich gern"),
    ("Mit Vergnügen", "Schon dabei"), ("Wie Sie wünschen", "Geht klar"), ("Wie Sie meinen", "Auch gut"),
    ("Wie gewünscht", "Geht klar"), ("Selbstverständlich", "Klar"), ("Ist veranlasst", "Ist unterwegs"),
    ("Schon geschehen", "Schon passiert"), ("Sehr wohl", "Alles klar"), ("Ich bedaure", "Tut mir leid"),
    ("Verzeihung", "Sorry"), ("Natürlich", "Klar"), ("Derzeit gilt", "Aktueller Stand"),
    ("Very good", "Got it"), ("Very well", "Okay"), ("Certainly", "Sure thing"), ("As you wish", "You got it"),
    ("With pleasure", "On it"), ("My apologies", "Sorry"), ("Pardon me", "Heads up"), ("Of course", "Sure"),
    ("I'm afraid that failed", "That didn't work"),
)
_HERS = dict(_WORDS)
_BUTLER = re.compile(r"\b(?:" + "|".join(re.escape(his) for his, _ in _WORDS) + r")\b")
_NAME = re.compile(r"\bJarvis(?P<of>['’](?!\w))?|\bJARVIS\b")

_active = JARVIS


def use(key: str) -> None:
    global _active
    _active = key if key in NAMES else JARVIS


def active() -> str:
    return _active


def is_friday() -> bool:
    return _active == FRIDAY


def name() -> str:
    return NAMES[_active]


def address(anrede: str | None) -> str | None:
    """The form of address chosen in the settings. Friday leaves "Sir" and "Ma'am" out."""
    from .settings import ANREDE_LABELS

    label = ANREDE_LABELS.get(anrede or "")
    return None if is_friday() else label


def _renamed(match: re.Match[str]) -> str:
    if match[0] == "JARVIS":
        return "FRIDAY"
    return "Fridays" if match["of"] else "Friday"


def named(text: str) -> str:
    """The same text with the name of whoever is at work."""
    return _NAME.sub(_renamed, text) if is_friday() and text else text


def hers(text: str) -> str:
    """A butler's sentence as Friday says it."""
    return _BUTLER.sub(lambda m: _HERS[m[0]], text)


def voiced(text: str) -> str:
    """A fixed sentence in the words of whoever is at work."""
    return named(hers(text)) if is_friday() and text else text


GREEN = "#2fe08a"  # --gold of Friday in app.css


def dressed(page: str) -> str:
    """The shell of the interface: name, colour and icons. Pages loaded later rename themselves (js/dom.js)."""
    if not is_friday():
        return page
    page = page.replace('<html lang="de">', '<html lang="de" data-persona="friday">').replace("#f2c21b", GREEN)
    page = re.sub(r"/static/img/(icon|apple-touch-icon)(?=[-.])", r"/static/img/friday-\1", page)
    return named(page)


# Instructions for Gemini that describe the butler's manner rather than what to do.
_INSTRUCTIONS = (
    ("keine Anrede wie Sir oder Ma'am", "keine Anrede"),
    ('", Sir"', '", Anna"'),
    ("schlicht, höflich, ohne", "schlicht, locker, ohne"),
)


def instructed(value):
    """Instructions and tool descriptions for Gemini. Follows lists and dictionaries, so whole declarations fit."""
    if not is_friday():
        return value
    if isinstance(value, str):
        for his, her in _INSTRUCTIONS:
            value = value.replace(his, her)
        return voiced(value)
    if isinstance(value, dict):
        return {key: instructed(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(instructed(item) for item in value)
    return value
