"""Orders for a moment or a condition nobody here can read: "Nach dem Essen mach das Licht aus".

Such an order is never carried out at once. When only the moment is missing, Jarvis asks for the time.
"""

from __future__ import annotations

import re

_I = re.IGNORECASE
_EVENT = (r"\w*(?:essen|frühstück|gehen|schlafen|kochen|duschen|baden|film|training|sport|urlaub|feierabend|besuch|party|feier|arbeit|schule|"
          r"einkaufen|pause|nachrichten|werbung|spiel|mittagsschlaf|schlaf|zubettgehen|konzert|termin)")
_ARTICLE = r"(?:dem|der|den|meinem|meiner|unserem|unserer|seinem|ihrem|diesem|dieser)"
# A moment without a clock. "Nach dem ..." is never a place in German, "vor dem ..." is one most of the time.
_MOMENT = re.compile(
    rf"(?:,? ?\b(?:und |erst |kurz |gleich |direkt |sofort )*(?:nach {_ARTICLE}(?: \w+)? \w+|(?:vor {_ARTICLE}|vorm|beim nächsten|bis zum) {_EVENT}|nach {_EVENT}\b|vor {_EVENT}\b))"
    r"|\b(?:etwas |erst |dann )?(?:später|nachher|irgendwann|demnächst|bald|hinterher|zwischendurch)\b", _I)
_IF = re.compile(r"\b(?:wenn|falls|sobald|sofern|nachdem|bevor|solange|während|ehe|sowie(?= ich| wir| er| sie| es)|bis (?:ich|wir|er|sie|es|jemand|der|die|das)|"
                 r"vorausgesetzt|es sei denn|immer (?:nach|vor|bei)|jedes mal)\b", _I)
_ORDER = re.compile(r"\b(?:mach|schalt|stell|fahr|dreh|dimm|zieh|aktivier|start|öffn|schließ|knips|lass|spiel|setz|heiz|kipp|stopp)(?:e|en|t|st)?\b|"
                    r"\b(?:licht\w*|lampen?|beleuchtung|rollos?|rol{2,3}[aä]den|jalousien?|raffstores?|heizung|\w+licht)\b.*\b(?:an|aus|ein|auf|zu|hoch|rauf|runter|herunter|heller|dunkler|wärmer|kälter)\b|\b(?:szene|stimmung|lichtszene) \w+", _I)
_ASKED = re.compile(r"^\W*(?:(?:und|aber|sag mal|hey|jarvis|friday)\W+)*(?:warum|wieso|weshalb|wie|was|wer|wen|wem|wo|wohin|woher|wann|welche\w*|ist|sind|war|waren|hat|haben|habe|gibt|geht|"
                    r"erinner\w*|weck\w*|erklär\w*|erzähl\w*|sag|sage|schreib\w*|merk\w*|notier\w*|passiert|kommt|muss|soll(?:te)?(?: ich| man))\b", _I)


def names_condition(text: str) -> bool:
    """An order that hangs on a condition or a moment without a clock."""
    return bool(_ORDER.search(text)) and not _ASKED.match(text) and bool(_IF.search(text) or _MOMENT.search(text))


def without_moment(text: str) -> str | None:
    """The plain order when only a moment without a clock is in the way: "Nach dem Essen mach das Licht aus"."""
    if _IF.search(text) or not (match := _MOMENT.search(text)):
        return None
    rest = f"{text[:match.start()]} {text[match.end():]}".strip(" ,.!")
    return re.sub(r"\s+", " ", rest) or None


# "Ich mache das Licht aus": somebody says what they are doing. "Ich möchte das Licht aushaben" is a wish.
_TELLS = re.compile(r"^\W*(?:(?:also|so|ok|okay|gut|na gut|dann|und|jetzt|warte|moment)\W+)*(?:ich|wir) (?:mache?n?|schalte?n?|stelle?n?|fahre?n?|drehe?n?|dimme?n?|ziehe?n?|lasse?n?|öffnen?|schließen?|knipsen?|gehe?n?)\b|"
                    r"^\W*(?:(?:dann|jetzt|gleich)\W+)(?:mache?n?|schalte?n?|stelle?n?|fahre?n?|drehe?n?) (?:ich|wir)\b", _I)
_MAY_I = re.compile(r"^\W*(?:(?:jarvis|friday|sag mal|du)\W+)*(?:kann|darf|könnte|dürfte|soll|sollte|können|dürfen|sollen|sollten) (?:ich|wir|man) (?P<rest>.+?)\W*$", _I)


# "Ist im Bad noch ein Fenster offen?" with its first word lost, or heard as "Bitte". It must not open one.
_LOST_IS = re.compile(r"^\W*(?:bitte\W+)?(?P<rest>(?!.*\b(?:mach|schalt|öffn|fahr|stell|lass|dreh|zieh|kipp)(?:e|en|t|st)?\b)(?!(?:ist|sind|steht|stehen|war|hat|habe?n?|hast|gibt|wo|wie|wer|was|welche\w*|warum|wieso|ob|wenn|falls|sobald|sag\w*|ich|wir|es|da|hier)\b)"
                      r"(?:[\wäöüß-]+ ){0,4}?noch (?:ein|eine|irgendein|irgendeine|irgendwo)\b.*\b(?:offen|auf|geöffnet|gekippt))\W*$", _I)


def whole_question(text: str) -> str:
    return f"Ist {match['rest'][0].lower()}{match['rest'][1:]}?" if (match := _LOST_IS.match(text)) else text


def told(text: str) -> bool:
    return "?" not in text and _TELLS.match(text) is not None


def asked_leave(text: str) -> str | None:
    """ "Kann ich das Licht ausmachen?" -> "das Licht ausmachen", the order that may be offered."""
    match = _MAY_I.match(text)
    return match["rest"] if match else None
