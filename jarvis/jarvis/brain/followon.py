"""Short sentences that leave out what the last one was about: "Wie lange läuft der noch" after a timer was set,
"Käse auch noch" after the shopping list, "Stell auf 23" after a question for the temperature.

Only whole sentences, only right after the sentence they belong to, and the result takes the usual way with every check.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from . import colloquial, dialog

_LIST = re.compile(r"\b((?:einkaufs|to[ -]?do[ -]?|bau|pack|geschenke)?liste|einkaufszettel)\b")
_ASKED = re.compile(r"(?:ist|war|steht) (?P<thing>(?:das|der|die) [\wäöüß-]+(?: (?:im|in der|am) [\wäöüß-]+)?)(?: (?:noch|gerade|eigentlich|schon))* (?:offen|zu|auf|geschlossen|an|aus|abgeschlossen|scharf)")
_ITEM = rf"[a-zäöüß]*{colloquial._GROCERIES}"
_IT = r"(?:es|das|den|sie|ihn|die)"


@dataclass
class Topic:
    text: str
    person_id: str | None
    area_id: str
    at: float = field(default_factory=time.monotonic)

    def valid(self, person_id: str | None, area_id: str) -> bool:
        return (time.monotonic() - self.at < dialog.VALID_S and self.area_id == area_id
                and (person_id is None or self.person_id is None or self.person_id == person_id))


_COURTESY = re.compile(r"(?:danke|dankeschön|vielen|dank|schön|sehr|okay|ok|gut|alles|klar|super|prima|toll|perfekt|aha|ach|so|ja|mhm|bitte|wie|nochmal|noch|mal|und|verstanden|in|ordnung)(?: |$)")


def courtesy(text: str) -> bool:
    """ "Danke" and "Wie bitte?": an answer, but about nothing."""
    said = dialog.plain(text)
    return bool(said) and not _COURTESY.sub("", said).strip()


def _goods(said: str) -> str | None:
    """ "zwei Flaschen Milch": what somebody buys. "Oma kommt" and "was" are none, and any other word may be talk."""
    return said if re.fullmatch(rf"(?:(?:noch|\d+|ein(?:e|en)?|zwei|drei|vier|fünf|sechs|etwas|frische[rs]?|liter|flaschen?|packung(?:en)?|dosen?|gläser|glas|kilo|pfund|die|den|das) )*{_ITEM}(?: und {_ITEM})*", said) else None


def topic_free(text: str) -> str:
    """The sentence as it was said: only its capital tells "Und Butter" from "Und dann"."""
    return re.sub(r"\s+", " ", text).strip()


def complete(text: str, topic: Topic, rooms) -> str | None:
    """The sentence with its subject, or None when it does not lean on the last one."""
    said, before = dialog.plain(text), dialog.plain(topic.text)
    said = re.sub(r"^(?:(?:und|dann|ach|okay|ok|gut) )+", "", re.sub(r"\b(?:doch|jetzt)\b ?", "", said)).strip()
    if not said or len(said) > 60:
        return None
    if re.search(r"timer\b|^(?:noch|plus) .+ (?:minuten?|stunden?)(?: dazu| mehr| länger)?$", before):
        if re.fullmatch(r"wie (?:lange|lang|viel) (?:läuft|geht|dauert|hat) (?:der|er|es|das)(?: denn)?(?: noch)?", said):
            return "wie lange läuft der timer noch"
        if said == "wie lange noch":
            return said  # Understood as it is, and still about the timer.
        if said == "wie lange":
            return "wie lange läuft der timer noch"
        if match := re.fullmatch(r"(?:(?:mach|mache|bitte|um) )*(?P<x>[\wäöüß]+ (?:minuten?|stunden?|sekunden?)) (?P<way>mehr|länger|weniger|kürzer)", said):
            return f"{'verkürze' if match['way'] in {'weniger', 'kürzer'} else 'verlängere'} den timer um {match['x']}"
        if match := re.fullmatch(rf"(?:(?:mach|mache) (?P<n>[\wäöüß]+)(?P<unit> minuten?| stunden?)? (?:draus|daraus)|(?:stell|mach) {_IT} auf (?P<n2>[\wäöüß]+)(?P<unit2> minuten?| stunden?)?)", said):
            return f"timer neu auf {match['n'] or match['n2']}{match['unit'] or match['unit2'] or ' minuten'}"
        if match := re.fullmatch(r"(?:noch )?einen(?: weiteren)? (?P<x>(?:für|auf) .+)", said):
            return f"stell einen timer {match['x']}"
    if re.search(r"\b(?:weck\w*|wecker)\b", before) and (match := re.fullmatch(r"(?:(?:lieber|erst|besser) )+(?:um|auf) (?P<t>.+)", said)):
        return f"stell den wecker auf {match['t']}"
    if (way := re.search(r"\b(heller|dunkler|wärmer|kälter|kühler|lauter|leiser)\b", before)) and re.fullmatch(r"noch(?: (?:ein bisschen|ein stück|ein wenig|etwas|mehr|mal|einmal))+|noch(?:mal| mehr)", said):
        return f"noch etwas {way[1]}"
    if found := _LIST.search(before):
        name = f"die {found[1]}" if "liste" in found[1] else f"den {found[1]}"
        dative = f"der {found[1]}" if "liste" in found[1] else f"dem {found[1]}"
        if re.fullmatch(r"was (?:fehlt|steht|ist|brauchen wir)(?: da| denn)?(?: noch| sonst noch| alles)*(?: drauf| darauf)?", said):
            return f"was steht auf {dative}"
        if (match := re.fullmatch(r"(?P<x>(?:[\wäöüß-]+ ){1,4}?)(?:auch(?: noch)?|noch(?: dazu)?|dazu)", said)) and _goods(match["x"].strip()):
            return f"setz {match['x'].strip()} auf {name}"
        if (match := re.fullmatch(r"\W*[Uu]nd (?:noch |auch )?(?P<x>[A-ZÄÖÜ][\wäöüß-]+(?: und [A-ZÄÖÜ][\wäöüß-]+)?)[.!]*", topic_free(text))) and _goods(match["x"].lower()):
            return f"setz {match['x']} auf {name}"
        if match := re.fullmatch(r"(?:streich|streiche|lösch|lösche|nimm) (?:das |den |die )?(?P<x>[\wäöüß-]+)(?: wieder)?(?: (?:runter|weg|raus))?", said):
            if not _LIST.search(match["x"]) and match["x"] not in {"liste", "wecker", "timer", "alles", "es", "wieder"}:
                return f"streich {match['x']} von {dative}"
    if re.search(r"\b(?:grad|heizung|wärmer|kälter|kühler)\b", before) and (enough := re.fullmatch(r"(?:(?:ach|nee|nein|doch) )*(\d{2}(?:\.\d)?|[a-zäöüß]{4,})(?: grad)? (?:reichen|reicht|genügen|genügt)", said)):
        return f"nein, auf {enough[1]} grad"
    if re.search(r"\b(?:wie (?:warm|kalt)|temperatur|grad)\b", before) and not re.search(r"\b(?:draußen|außen|wetter|morgen|wasser)\b", before):
        if match := re.fullmatch(r"(?:(?:stell|stelle|mach|mache|heiz|heize)(?: es| sie)? )?(?:auf (?P<n>\d{2}(?:\.\d)?|[a-zäöüß]{4,})(?: grad)?|(?P<n2>\d{2}(?:\.\d)?|[a-zäöüß]{4,}) grad)", said):
            place = next((m[0] for r in sorted(rooms, key=len, reverse=True) if (m := re.search(rf"\b(?:im|in der|in dem|auf der|auf dem) {re.escape(r)}\b", before))), "")
            return f"heizung {place} auf {match['n'] or match['n2']} grad".replace("  ", " ")
    if (asked := _ASKED.fullmatch(before)) and (match := re.fullmatch(rf"(?:mach|mache) {_IT}(?: wieder)? (auf|zu|an|aus)", said)):
        return f"mach {asked['thing']} {match[1]}"
    return None
