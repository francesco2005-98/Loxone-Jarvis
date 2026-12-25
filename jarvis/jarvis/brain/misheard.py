"""One misheard first word: "Scheiterte das Licht im Bad aus", "Fardi Jalousien im Wohnzimmer runter".

The recognition loses the verb far more often than the rest. When the rest is a complete order by itself, for light,
blinds or heating that exist, the word in front may go. Everything here is an allow list: each word of the rest has to
be known, and the word in front has to sound like the verb of an order. Gates, locks, alarm, windows and scenes never
come this way, and neither does a word that changes the meaning, a past tense or a report about somebody.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from . import normalize, slots
from .when import word_number

if TYPE_CHECKING:
    from ..house import House

_ORDERS = ("schalte", "schalt", "mache", "mach", "stelle", "stell", "fahre", "fahr", "dimme", "dimm", "drehe", "dreh", "ziehe", "zieh")
# "Fardi" is "fahr die": the article was swallowed as well.
_SOUNDS = tuple(verb + article for verb in _ORDERS for article in ("", "die", "das", "den"))
ALIKE = 0.66
_GROUPS = ("light", "shading", "climate")
_STATES = slots.ON | slots.OFF | slots.UP | slots.DOWN | {"heller", "dunkler", "wärmer", "kälter"}
_GLUE = {"zu", "das", "die", "den", "der", "dem", "im", "in", "auf", "alle", "prozent", "grad", "halb"}
# Words that turn the sentence into something else, however much they sound like a verb.
_MEANING = frozenset(
    "nicht nichts nie niemand kein keine keinen keiner wenn falls sobald ob warum wieso weshalb wer was wie wo wann welche welcher welches "
    "hat hatte habe haben hast ist sind war waren wäre wird wurde werden soll sollte kann konnte muss musste darf will wollte dass weil als "
    "ich du er sie es wir ihr man jemand nach vor ohne statt mit von vom bis seit nur auch schon noch erst oder aber außer sagte meinte "
    "halt halte haltet behalt behalte lass lasse lasst schade schau schaue achte dachte denk denke sag sage stimmt fast macht schaltet stellt "
    "daher dein deine deren die dies diesen durch ehe eher ihnen ihre immer jede jeden jeder manche manchmal mich nachdem nachher bevor während "
    "schlecht schlechtes still zehn zwischen sonst gestern heute morgen "
    # Verbs that report something or ask for something else.
    "schlaf schlafe schläft schlägt schreib schreibe schickt schick schieb schneit scheint schein schafft schaffe steh stehe stehen sieh zeige "
    "wache lache suche rede fahrt droht dumm ziemlich himmel dame marie michael matthias stella "
    "fährt dreht zieht dimmt nacht acht drei mal ja nein doch danke bitte spiel spiele stopp stoppe öffne schließ schließe".split())
_PAST = re.compile(r"(?:ge\w+t|ge\w+en|\w+ierte?n?|(?!sch(?!alt))\w+te[nt]?|schaltete[nt]?|fuhr\w*|zog\w*|ließ\w*)")


def _sounds_like_an_order(word: str, blinds: bool = True) -> bool:
    """blinds: nobody says "fahr" to a light. "Führer Licht an" was "Flurlicht an"."""
    if len(word) < 3 or word in _MEANING or _PAST.fullmatch(word) and word not in _ORDERS or word.endswith("halte"):
        return False
    # "Scheiterte" for "schalte": the beginning that no other order has may stand for a little more of the word.
    alike = 0.55 if re.match(r"sch\w*t", word) else ALIKE
    return any(SequenceMatcher(None, word, sound).ratio() >= alike for sound in _SOUNDS if blinds or not sound.startswith(("fahr", "zieh")))


_REPORT = re.compile(rf"\s*(?:{normalize.WAKE}\b[\s,.!]*)?(?:hat|hatten?|haben|machten?|schalteten?|stellten?|drehten?|dimmten?|"
                     r"fuhr(?:en)?|nachdem|nacht|bevor|während)\b", re.I)


def reports(text: str) -> bool:
    """ "Machte das Licht im Bad auf 50 Prozent": told, not ordered, even where the rest would fit a pattern."""
    return _REPORT.match(text) is not None


_ORDER_VERB = re.compile(r"\b(?:mach|schalt|stell|dreh|dimm|fahr|öffne|schließ|setz|lass|zieh|regel|tu|spiel|knips|kannst|könntest|soll|sollen|sollte|kann|können|darf|dürfen|muss|müssen|wenn|sobald|falls)\w*\b", re.I)
_STATE = (r"an|aus|ein|auf|zu|hoch|runter|herunter|oben|unten|offen|geöffnet|geschlossen|dicht|weiter|lauter|leiser|heller|dunkler|wärmer|kälter|"
          r"(?:(?:auf|bei) )?(?:\d+(?:[.,]\d+)?|[a-zäöüß]+)(?: ?%| prozent| grad)(?: ein)?|\w+ (?:helligkeit|stufe)(?: ein)?|(?:auf )?stufe \w+|eingeschaltet|ausgeschaltet|angeschaltet|gedimmt|an ?gegangen|aus ?gegangen|gelaufen")
# "Ich habe das Licht aus gemacht", "Oma hat die Rollos auf 30 Prozent gefahren", "Geht das Licht aus?"
_DONE_BY = re.compile(rf"(?!(?:habe?|hat|hast|haben|hatten?|wie|was|wer|wo|wann|warum|wieso|ob)\b)[^,;]*\b(?:habe?|hat|hast|haben|hatten?)\b [^,;]*\b(?:{_STATE}) ge\w{{2,}}[tn]", re.I)
_DOES_IT = re.compile(rf"(?:geht|gehen|ging(?:en)?|fährt|wurden?) (?!es\b)[^,;]*\b(?:{_STATE})", re.I)
_TOLD_STATE = re.compile(rf"(?![^,;]*\b(?:welche\w*|wie|was|wer|wo|wann|warum|wieso|ob)\b|(?:ist|sind|war|waren|geht|gehen|läuft|laufen|brennt|steht|stehen|fährt|fahren|wird|werden|wurden?|ging(?:en)?|bleibt|bleiben|liegt)\b|[^,;]*\b(?:wird es|es wird)\b)"
                         rf"[^,;]*\b(?:ist|sind|war|waren|wird|werden|wurden?|geht|gehen|ging(?:en)?|läuft|laufen|brennt|steht|stehen|stand|standen|bleibt|bleiben|fährt|fahren|liegt)\b (?:[^,;]* )?(?:{_STATE})", re.I)


def tells_state(text: str) -> bool:
    """ "Die Rollos gehen runter", "Im Büro ist das Licht aus": how it is, no order and no question.

    "Das Licht ist zu hell" wants something, "Das Licht ist an, mach es aus" and "Das Licht kann aus" are orders."""
    said = re.sub(rf"^\s*{normalize.WAKE}\b[\s,.!]*", "", text.strip(), flags=re.I).strip(" .!?")
    said = re.sub(r"^(?:ich|wir) [^,]*, (?=(?:da|dort) )", "", said, flags=re.I)  # "Ich bin im Büro, da ist das Licht aus"
    return (any(p.fullmatch(said) for p in (_TOLD_STATE, _DONE_BY, _DOES_IT)) and _ORDER_VERB.search(said) is None
            and not re.search(r"\b(?:zu|mir|uns|so) (?:\w+ )?(?:hell|dunkel|warm|kalt|laut|leise|heiß|kühl|grell)\b|\b(?:nicht|kein\w*)\b", said, re.I))


_ENDING = re.compile(rf"(\s*(?:{normalize.WAKE}\b[\s,.!]*)?)(mach|schalt|stell|dreh|dimm)(?:te|ete)(?= (?:das|die|den|alle)\b)", re.I)
_BACK_THEN = re.compile(r"\?|\b(?:gestern|vorhin|heute (?:früh|morgen)|damals|neulich|vorgestern|dann|danach|und)\b", re.I)


# "Streicht die Milch von der Liste", "Butter ist alle, setzt sie auf die Einkaufsliste": one sound too many.
_ONE_TOO_MANY = re.compile(rf"(^\s*(?:{normalize.WAKE}\b[\s,.!]*)?|, )(streich|schreib|setz|lösch|leg|pack|sag|merk|weck|erinner)t(?= )", re.I)
_TO_JARVIS = re.compile(r"\w*(?:liste|bescheid|notiz|erinnerung|timer|wecker)\w*\b", re.I)


_LAST_PARTS = ("anlage", "tor", "tür", "schloss", "schloß", "licht", "lampe", "jalousie", "rollladen", "rollo")


def trusted(heard: str, corrected: str, house: "House") -> str:
    """The corrected sentence, or the heard one when the correction would change what is meant.

    "Klimaanlage" is no "Alarmanlage" and "Gartentor" no "Garagentor", however alike they sound: a gate, a lock or the
    alarm needs its own name. And "Südjalousie" must not become "Jalousie", which would move the others too."""
    if heard == corrected:
        return heard
    before, after = (re.findall(r"[\wäöüß]+", t.lower()) for t in (heard, corrected))
    guarded = {w for e in house.catalog.entries() if e.critical or e.group in ("gate", "alarm")
               for name in (e.name, *e.aliases) for w in re.findall(r"[\wäöüß]+", name.lower())}
    for _, a1, a2, b1, b2 in (op for op in SequenceMatcher(None, before, after, autojunk=False).get_opcodes() if op[0] != "equal"):
        old = "".join(before[a1:a2])
        for new in after[b1:b2]:
            if len(old) - len(new) >= 3 and old.endswith(new):
                return heard
            if new not in guarded:
                continue
            tail = next((t for t in _LAST_PARTS if new.endswith(t) and len(new) > len(t) + 1), "")
            head = new[: len(new) - len(tail)]
            # The part that tells it from its neighbours may differ by one letter, no more.
            if not any(SequenceMatcher(None, old[:size], head).ratio() >= 1 - 1.01 / len(head) and abs(size - len(head)) <= 1
                       for size in range(len(head) - 1, len(head) + 2)):
                return heard
    return corrected


def as_order(text: str) -> str:
    """ "Machte das Licht im Bad aus" is "Mach das Licht im Bad aus": nobody tells a story without saying who did it."""
    if "?" not in text and (_TO_JARVIS.search(text) or re.search(r"t (?:mir|mich|uns)\b", text, re.I)):
        text = _ONE_TOO_MANY.sub(lambda m: m[1] + m[2] + ("e" if m[2].lower() == "erinner" else ""), text)
        text = re.sub(r"^ließ (?=(?:mir |uns )?(?:meine?|die|den) )", "Lies ", text, flags=re.I)
    return text if _BACK_THEN.search(text) else _ENDING.sub(lambda m: f"{m[1]}{m[2]}e", text)


def without_lead(text: str, house: "House", area) -> str | None:
    """The order without its misheard first word, or None when there is any doubt."""
    coordinator = house.coordinator
    text = re.sub(rf"^\s*{normalize.WAKE}\b[\s,.!]*", "", text, flags=re.I)
    if "?" in text or not (word := re.match(r"\s*([^\W\d]+)[,.!]?\s+(?=\S)", text)):
        return None
    lead, rest = word[1].lower(), text[word.end():].strip()
    rooms = coordinator.room_names()
    entries = [e for e in house.catalog.entries(only_allowed=True) if e.group in _GROUPS and not e.critical]
    kinds = {w for group in _GROUPS for w in slots.TYPE_WORDS.get(group, set()) | house.aliases.type_words(group)}
    places = {w for spoken in rooms for w in spoken.split()}
    names = {w for e in entries for name in (e.name, *e.aliases) for w in re.findall(r"[a-zäöüß]+", name.lower())} - places
    if lead in slots.VERBS | kinds | places | names or not _sounds_like_an_order(lead):
        return None
    if any(lead == part.lower() for person in house.people.list() for part in str(person.get("name", "")).split()):
        return None
    norm = coordinator.normalized(rest)
    words = re.findall(r"[a-zäöüß]+|\d+(?:\.\d+)?", norm)
    known = _GLUE | _STATES | kinds | places | names
    if not 2 <= len(words) <= 9 or any(w not in known and word_number(w) is None for w in words) or normalize.basic(rest).split()[0] in slots.VERBS:
        return None
    if not set(words) & (kinds | names) or not (set(words) & _STATES or words[-1] == "zu" or re.search(r"\bauf \d+(?:\.\d+)? (?:prozent|grad)\b|\bauf halb\b", norm)):
        return None
    found = coordinator._resolve_part(area, None, norm)
    if found is None or found[0].kind == "mood" or any(e.critical or e.group not in _GROUPS for e in found[1]):
        return None
    if not _sounds_like_an_order(lead, blinds=all(e.group == "shading" for e in found[1])):
        return None
    return rest
