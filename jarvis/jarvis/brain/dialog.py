"""Sentences that only make sense after the last one: an answer, a correction, "the same in the hall".

"Das linke", "das im Bad", "beide" answer a question. "Nein, in der Küche", "ich meinte die Stehlampe", "doch nicht"
correct what was just done. "Und im Flur auch" repeats it elsewhere. Only the wording is read here; the coordinator
decides with the devices of the house whether it fits, and otherwise treats it as a sentence of its own.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import normalize, quick
from .when import parse_duration, word_number

if TYPE_CHECKING:
    from ..house import House
    from ..loxone.catalog import Entry

# "Nein, im Flur" belongs to the order just given, not to one from a quarter of an hour ago.
VALID_S = 120.0
HOUSE = "*"
OUTSIDE = "draußen"

# An order beside a remark: "Ich will gleich duschen, stell das Bad auf 24 Grad".
ORDER_START = re.compile(r"(?:(?:dann|also|bitte|und|kannst du|könntest du|würdest du) )*(?:mache?|schalte?|stelle?|fahre?|drehe?|dimme?|ziehe?|licht|rollos?|heizung)\b"
                         r"|(?:kannst|könntest|würdest) du\b", re.I)
# A condition, a refusal, another moment or somebody's words: then the order is not meant as it stands.
MEANS_MORE = re.compile(r"\b(?:nicht|nie|kein\w*|wenn|falls|sobald|solange|ob|dass|oder|aber|außer|ausser|sondern|nur|erst|bevor|nachdem|bis|weil|sonst|sag\w*|gesagt|mein\w*|ruf\w*|rief\w*|gerufen|schrei\w*|schrieb\w*|sprach|sprich\w*|erzähl\w*|glaub\w*|dachte?n?|denk\w*|woll\w*|bat|bittet|behaupt\w*|"
                        r"frag\w*|sing\w*|heiß\w*|hieß|steht|les\w*|film|buch|lied|später|nachher|morgen|minuten?|stunden?|uhr|wer|was|wie|wo|wann|warum|wieso|welche\w*|tor|garage\w*|alarm\w*|wecker|timer)\b", re.I)
# "Hat jemand gerufen, …": asked, not remarked.
ASKS = re.compile(r"(?:hat|hast|haben|habt|war|waren|kann\w*|könn\w*|wird|werden|soll\w*|darf|ist(?! (?:es |ja |hier )?(?:\w+ ){0,2}dunkel)|sind)\b", re.I)
# A second order in the words around the first one. Dropping it silently would leave half the wish undone.
MORE_TO_DO = re.compile(r"^(?:und|auch|dann|dazu|danach|sowie|noch)\b|\b(?:an|aus|ein|auf|zu|hoch|rauf|runter|herunter|heller|dunkler|wärmer|kälter|lauter|leiser|prozent|%|grad)$|"
                        r"\b(?:licht\w*|lampen?|\w*leuchten?|rollos?|rol{2,3}[aä]den|jalousien?|raffstores?|heizung(?:en)?|musik|radio|fernseher|fenster|tür|spiel\w*|setz\w*|schreib\w*|erinner\w*|weck\w*|stopp\w*)\b", re.I)
TOLD = re.compile(r"\b(?:ist|sind|war|waren|brennt|brennen)\b", re.I)
DARK = re.compile(r"\bdunkel\b|\bseh\w* (?:hier |ja |fast |gar )*(?:nichts|kaum)\b", re.I)
_ORDINALS = {"erste": 0, "zweite": 1, "dritte": 2, "vierte": 3, "fünfte": 4, "letzte": -1}
_LEAD = re.compile(r"^(?:(?:nein|nee|nö|ja|ach|also|na|gut|ok|okay|ich mein(?:e|te)|ich will|ich möchte|ich nehme|nimm|dann|die|der|das|den|dem|natürlich|"
                   r"lieber|doch|eher|am besten|und|bitte) )+")
_ALL = re.compile(r"(?:beide|beides|alle|alles)(?: beide| zusammen| drei| vier| davon)?|(?:die|alle) (?:zwei|drei|vier)")
_NONE = re.compile(r"(?:gar )?kein(?:s|e|en|er|es)(?: davon| von beiden| der beiden)?|gar nicht(?:s)?|nichts(?: davon)?|weder noch|vergiss es|egal|lass es|lass mal|lass|lass gut sein|schon gut|abbrechen")
_SIDES = {"link": "link", "recht": "recht", "ober": "ober", "unter": "unter", "vorder": "vorder", "vorne": "vorder", "hinter": "hinter", "hinten": "hinter",
          "mittler": "mitt", "mitte": "mitt", "gross": "groß", "groß": "groß", "klein": "klein"}

_BACK = re.compile(r"(?:(?:nein|ach|nee|oh|stopp|halt|moment|quatsch) )*(?:(?:doch|lieber|bitte) (?:doch |lieber )?nicht|(?:das )?war (?:falsch|nicht (?:richtig|gemeint|so gemeint)|"
                   r"(?:ein |aus )?versehen|ein fehler|ein irrtum)|so nicht|das (?:meinte|wollte) ich nicht|das nicht|(?:nein )?zurück)")
_NO = re.compile(r"(?:nein|nee|nö|falsch|quatsch|nein nein|nicht das|das falsche|das ist falsch)(?: sir)?")
_SONDERN = re.compile(r"(?:(?:nein|nee) )?nicht (?P<not>.+?) sondern (?P<rest>.+)")
_INSTEAD = re.compile(r"(?P<mark>(?:(?:nein|nee|falsch|quatsch|ach|stopp|halt|moment|entschuldigung|sorry|verzeihung|ich mein(?:e|te)|ich habe|gemeint (?:war|ist)|sondern|lieber|"
                      r"besser|doch|eher|warte) )+)(?P<rest>.+)")
_MEANT = re.compile(r"(?:(?:nein|nee|falsch|quatsch|ach) )*(?P<rest>.+?) (?:meinte ich|habe ich gemeint|war gemeint|hatte ich gemeint)")
_AGAIN = re.compile(r"(?P<mark>(?:(?:und|auch|noch|genauso|ebenso|das|das ?selbe|gleiche|dann|jetzt|bitte) )+)(?P<rest>.+?)(?P<tail>(?: (?:auch|noch|genauso|ebenso|bitte))*)")
_ALSO = re.compile(r"(?P<rest>.+?) (?:auch(?: noch)?|genauso|ebenso)")
_AGAIN_WORDS = {"und", "auch", "noch", "genauso", "ebenso", "dasselbe", "selbe", "gleiche"}
_PLACE_LEAD = r"(?:(?:im|in der|in dem|in|ins|auf der|auf dem|am|beim|das|die|den|der|dem|fürs|für das|für die|für den) )?"


@dataclass
class LastOrder:
    """What the last sentence did or asked, to repeat it elsewhere or to correct it."""

    # None when several orders, a taught sentence or Gemini did it: it can be taken back, but not repeated elsewhere.
    command: quick.QuickCommand | None = None
    person_id: str | None = None
    area_id: str = ""
    # False for a question about the house: nothing was switched, so there is nothing to take back.
    switched: bool = True
    targets: list[str] = field(default_factory=list)
    block: Any = None
    at: float = field(default_factory=time.monotonic)

    def valid(self, person_id: str | None, area_id: str) -> bool:
        """A voice that was not recognised may go on, a different known person starts afresh."""
        return (time.monotonic() - self.at < VALID_S and self.area_id == area_id
                and (person_id is None or self.person_id is None or self.person_id == person_id))


@dataclass
class Step:
    kind: str  # back | no | instead | again
    rest: str = ""
    # "nein", "ich meinte": plainly about the last order. "Doch", "lieber" or "stopp" may begin a sentence of its own.
    sure: bool = True


def plain(text: str) -> str:
    """Lower case without punctuation, name and polite words, but with every word that carries a correction."""
    text = re.sub(r"(\d),(\d)", r"\1.\2", (text or "").lower())
    text = re.sub(r"\.(?!\d)|(?<!\d)\.|[!?;:„“”\"',()]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(rf"^{normalize.WAKE}\b\s*|\s*\b{normalize.WAKE}$", "", text)
    return re.sub(r"\s+", " ", re.sub(r"\b(?:bitte|mal|äh|ähm|hm|sir)\b", " ", text)).strip()


def stops(text: str, last: LastOrder | None) -> bool:
    """ "Stopp" while the blinds he just moved are still running is about the blinds, not about his voice."""
    return (last is not None and last.switched and last.command is not None and last.command.kind == "shade"
            and last.command.action != "stop" and time.monotonic() - last.at < VALID_S
            and re.fullmatch(r"(?:stopp?|halt|halt an|anhalten|stehen bleiben|das reicht|reicht|genug|so ist gut)", plain(text)) is not None)


def step(text: str) -> Step | None:
    """How a sentence continues the last one, or None when it stands on its own."""
    said = plain(text)
    if not said or len(said) > 80:
        return None
    if _BACK.fullmatch(said):
        return Step("back")
    if _NO.fullmatch(said):
        return Step("no")
    if match := _SONDERN.fullmatch(said):
        return Step("instead", match["rest"])
    if match := _MEANT.fullmatch(said):
        return Step("instead", match["rest"])
    if match := _INSTEAD.fullmatch(said):
        marks = set(match["mark"].split())
        return Step("instead", match["rest"], sure=not marks <= {"lieber", "besser", "doch", "eher", "ach", "stopp", "halt", "moment", "warte", "ich", "habe"})
    if match := _AGAIN.fullmatch(said):
        if (set(match["mark"].split()) | set(match["tail"].split())) & _AGAIN_WORDS:
            return Step("again", match["rest"])
    if match := _ALSO.fullmatch(said):
        return Step("again", match["rest"])
    return None


def places(text: str, room_names: dict[str, str], here: str | None = None) -> list[str] | None:
    """The rooms when the words name nothing but rooms: "in der Küche und im Flur", "das Bad"."""
    found: list[str] = []
    known = {normalize.fold(spoken): room for spoken, room in room_names.items()}
    text = re.sub(r"^(?:und |auch |nur )+|(?: auch| gemeint)$", "", text.strip())
    if re.fullmatch(r"(?:überall|im ganzen haus|im haus|in allen räumen|in allen zimmern)", text):
        return [HOUSE]
    for part in re.split(r"(?:,| und| sowie) ?(?:auch )?", text):
        part = part.strip()
        if not part:
            continue
        bare = re.sub(rf"^{_PLACE_LEAD}", "", part)
        if bare in {"draußen", "draussen", "außen"} and normalize.fold(bare) not in known:
            found.append(OUTSIDE)
        elif bare == "hier" and here:
            found.append(here)
        elif room := known.get(normalize.fold(bare)):
            found.append(room)
        else:
            return None
    return list(dict.fromkeys(found)) or None


def ordinal(said: str) -> int | None:
    """ "das zweite" -> 1, "Nummer drei" -> 2, "das letzte" -> -1."""
    if match := re.fullmatch(r"(?:(?:das|die|der|den|dem) )?(" + "|".join(_ORDINALS) + r")(?:[nrs])?(?: \w+)?", said):
        return _ORDINALS[match[1]]
    if match := re.fullmatch(r"(?:die )?(?:nummer |regel |ablauf )?(\w+)", said):
        number = word_number(match[1]) if match[1] not in {"ein", "eine", "einen", "einer"} else None
        return int(number) - 1 if number and number == int(number) and 0 < number < 20 else None
    return None


def choose(text: str, entries: list["Entry"], house: "House", room_names: dict[str, str]) -> list["Entry"] | None:
    """The devices an answer picks from the offered ones, [] for "keins davon", None when it is no answer to that."""
    said = plain(text)
    rest = _LEAD.sub("", said)
    if _NONE.fullmatch(rest) or _NONE.fullmatch(said):
        return []
    if _ALL.fullmatch(rest) or _ALL.fullmatch(said):
        return list(entries)
    rest = re.sub(r" (?:an|aus|ein|natürlich|glaube ich|denke ich)$", "", rest)
    exact = [e for e in entries if rest in {n.casefold() for n in quick.names_of(e, house)}]
    if len(exact) == 1:
        return exact
    if (rooms := places(rest, room_names)) and len(rooms) == 1:
        there = [e for e in entries if e.room == rooms[0]]
        return there if len(there) == 1 else None
    index = ordinal(said if said.startswith(("nummer", "das ", "die ", "der ", "den ")) else rest)
    if index is not None and index < len(entries) and not any(re.search(r"\d", e.name) for e in entries):
        return [entries[index]]
    words = [w for w in re.findall(r"[a-zäöüß0-9]+", rest) if w not in quick._STOP]
    if not words or len(words) > 5:
        return None

    def fits(word: str, entry: "Entry") -> bool:
        known = " ".join([*quick.names_of(entry, house), entry.room or ""]).casefold()
        side = next((stem for lead, stem in _SIDES.items() if word.startswith(lead)), None)
        if side:
            return re.search(rf"\b{side}", known) is not None
        if word in quick._WEAK:
            return True
        tokens = quick._words_of(entry, house) + quick._tokens(entry.room or "")
        return any(quick._match(t, w) for t in quick._tokens(word) for w in tokens) or (len(word) >= 4 and word in known)

    hits = [e for e in entries if all(fits(w, e) for w in words)]
    return hits if len(hits) == 1 else None


# ------------------------------------------------------------------ filling a gap
# Words of a whole sentence, of a value or of courtesy: no name of a device.
_NO_DEVICE = re.compile(r"\b(?:ich|wir|du|er|ihr|es|man|ist|sind|bin|war|hat|hab\w*|komm\w*|geh\w*|dank\w*|gut|okay|ok|schon|gleich|später|moment|grad|prozent|mehr|weniger|"
                        r"wärmer|kälter|kühler|heller|dunkler|lauter|leiser)\b")
_KINDS = (r"licht\w*|lampen?|\w*leuchten?|\w*lampe", r"heizung\w*|temperatur", r"\w*rollos?|\w*roll?[aä]den|\w*jalousien?|\w*raffstores?", r"musik|radio", r"timer|wecker")
_STATES = {"an": "an", "ein": "an", "aus": "aus", "hoch": "auf", "rauf": "auf", "auf": "auf", "runter": "zu", "herunter": "zu", "zu": "zu"}


def _other_order(said: str, template: str) -> bool:
    """The answer says another state or another kind of device than the order it was asked for."""
    asked = {_STATES[w] for w in template.split() if w in _STATES}
    if (last := said.split()[-1:]) and last[0] in _STATES and asked and _STATES[last[0]] not in asked:
        return True
    kinds = [next((i for i, kind in enumerate(_KINDS) if re.search(rf"\b(?:{kind})\b", words)), None) for words in (said, template)]
    return None not in kinds and kinds[0] != kinds[1]


def fill(state: dict[str, Any], text: str, room_names: dict[str, str], phrase, here: str | None = None) -> str | None:
    """The sentence a question was asked about, completed by the answer. None when the answer does not fill the gap."""
    said = plain(text)
    rest = _LEAD.sub("", said + " ").strip()
    wants, template = state["wants"], state["text"]
    if wants == "room":
        rooms = places(rest, room_names, here)
        if not rooms or OUTSIDE in rooms:
            return None
        if rooms == [HOUSE]:
            return template.replace("{}", "im ganzen haus")
        return template.replace("{}", " und ".join(phrase(r).lower() for r in rooms))
    if wants == "kind":
        for word, pattern in (("licht", r"licht\w*|lampen?|beleuchtung"), ("heizung", r"heizung|temperatur|wärme"), ("rollo", r"beschattung|\w*rollos?|\w*jalousien?|\w*raffstores?|\w*rolll?[aä]den")):
            if re.fullmatch(pattern, rest):
                return template.replace("{}", word)
        return None
    if wants == "scene":
        name = re.sub(r"^(?:(?:stimmung|szene|lichtszene|auf) )+", "", rest)
        return template.replace("{}", name) if name in state["names"] else None
    if wants == "percent":
        number = word_number(re.sub(r"^auf | ?(?:prozent|%)$", "", rest))
        return template.replace("{}", f"{number:g}") if number is not None and 0 <= number <= 100 else None
    if wants == "timer":
        name = re.sub(r"[- ]?timer$", "", re.sub(r"^(?:für|bei|mit) ", "", rest)).strip()
        name = re.sub(r"^(?:die|der|das|den|dem) ", "", name)
        return template.replace("{}", name) if re.fullmatch(r"[a-zäöüß]{2,20}", name) else None
    if wants == "duration":
        span = re.sub(r"^um ", "", rest)
        return template.replace("{}", span) if re.search(r"(?:minuten?|stunden?|sekunden?)$", span) and len(span.split()) < 5 and parse_duration(span) else None
    if wants == "clock":
        clock = re.sub(r"^(?:um|gegen|so um) ", "", rest)
        if not re.fullmatch(r"(?:halb |viertel (?:vor|nach) |\w+ (?:vor|nach) (?:halb )?)?(?:\d{1,2}(?:[:.]\d{2})?|[a-zäöüß]+)(?: uhr(?: \w+)?)?(?: (?:früh|morgens|vormittags|mittags|nachmittags|abends|nachts))?", clock):
            return None
        core = re.sub(r"\b(?:halb|viertel|vor|nach|uhr|früh|morgens|vormittags|mittags|nachmittags|abends|nachts)\b", " ", clock).split()
        if not core and "mitternacht" not in clock or not all(re.fullmatch(r"\d{1,2}(?:[:.]\d{2})?|mitternacht|mittag", w) or word_number(w) is not None for w in core):
            return None
        if re.fullmatch(r"\w+", clock) and clock not in {"mitternacht", "mittag"}:
            clock = f"{clock} uhr"  # "Um sieben" alone is clear as the answer, inside an order only with "Uhr".
        return template.replace("{}", f"um {clock}")
    if wants == "number":
        index = ordinal(said)
        return template.replace("{}", str(index + 1)) if index is not None and index >= 0 else None
    if wants == "device":
        if ASKS.match(rest):
            return None  # "Ist das Garagentor offen?" is a new question, not the device somebody was asked for.
        if _NONE.fullmatch(rest) or re.search(r"\b(?:im|in|am|der|die|das|den|dem|beim)$", said) or _NO_DEVICE.search(said) or _other_order(said, template):
            return None  # "Rollos im Bad hoch" and "Wir sind im Bad" name a room, but do not answer "Welches Licht?".
        if len(rest.split()) > 6 or re.search(r"\b(?:mach|schalt|stell|fahr|dreh|dimm|spiel|wie|was|wann|wer|warum|erinner|timer|wecker)\w*\b", rest):
            return None
        rest = re.sub(r" (?:an|aus|ein|hoch|runter|auf|zu)$", "", rest)
        if (rooms := places(rest, room_names, here)) and len(rooms) == 1 and OUTSIDE not in rooms:
            if state.get("noun") and rooms != [HOUSE]:
                return template.replace("{}", f"{state['noun']} {phrase(rooms[0]).lower()}")
            return None
        return template.replace("{}", rest) if rest else None
    return None
