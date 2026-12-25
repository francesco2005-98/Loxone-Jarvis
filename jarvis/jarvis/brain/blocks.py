"""One order, whatever the order of its words: the building blocks of a sentence, put into the form Jarvis knows.

"die Helligkeit im Bad auf maximale Stufe dimmen", "Bad Helligkeit 100", "dreh im Bad das Licht voll auf": light, a room, a
value. The patterns elsewhere know sentences, this knows only words: room, kind of device, name, action, value. It is asked
last, for a sentence nothing local has understood, and gives back a plain one ("licht im bad auf 100 prozent") that takes the
usual way with all its questions and checks. Nothing is switched here.

The one rule that keeps it safe: every word has to be a known block. One that is not ("nicht", "wenn", "außer", "Oma") and the
sentence stays with Gemini.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import TYPE_CHECKING

from . import normalize, saying
from .when import parse_duration

if TYPE_CHECKING:
    from ..house import House

_FILL = (r"ganz|komplett|bitte|mal|doch|eben|kurz|jetzt|einfach|mir|uns|also|gerne?|dann|wieder|einmal|mein(?:e[nmr]?)?|unser(?:e[nmr]?)?|"
         r"die|der|das|den|dem|des|du|(?:kannst|könntest|würdest|magst) du|(?:kannst|könntest|würdest)|"
         r"(?:ich|wir) (?:möchten?|will|wollen|hätten? gerne?|würden? gerne?)|von|vom|bei|beim|für")
_HERE = r"(?:hier )?(?:im|in diesem|in dem|diesen|dieses) (?:raum|zimmer|bereich)|hier(?: drin| drinnen)?"
_HOUSE = r"überall|im (?:ganzen|gesamten) haus|in (?:allen räumen|allen zimmern|der ganzen wohnung)"
_OUTSIDE = r"draußen|im außenbereich"
_IN = r"(?:(?:im|in der|in dem|in den|ins|auf der|auf dem|am|an der|vom|von der|von dem|der|des|das|die|den|dem|beim|bei der|für das|für die) )?"
# What a word says about the kind of device.
_KINDS = {
    "light": r"lichte?(?:s|r|rn)?|lampen?|leuchten?|beleuchtung|helligkeit(?:sstufe)?",
    "shade": r"rollos?|roll?l?[aä]den|jalousien?|raffstores?|beschattung|verschattung",
    "heat": r"heizung(?:en)?|heizkörpers?|thermostat(?:e|s)?|(?:raum|soll|ziel)?temperatur",
    "music": r"musik|lautstärke|ton|radio",
    "window": r"fensters?",
    "gate": r"tore?s?",
}
_COLOUR = r"(?:licht)?farbe|farbtemperatur"
_COLOURS = r"rot|grün|blau|gelb|orange|lila|violett|rosa|pink|türkis|weiß|(?:kalt|warm|neutral)wei(?:ß|ss)|\d{4} ?(?:kelvin|k)"
_LEVEL = r"(?: (?:helligkeitsstufe|helligkeit|stufe|position|lautstärke|kraft|pulle|stärke))?"
_VALUES = (
    ("top", rf"(?:(?:auf|zu|volle) )?(?:(?:die|das|den) )?(?:maxim\w+|höchster? ?|höchsten?|volle[rs]?|voll){_LEVEL}"),
    ("low", rf"(?:(?:auf|zu) )?(?:(?:die|das|den) )?(?:minim\w+|niedrigsten?|kleinsten?|geringsten?){_LEVEL}"),
    ("half", r"(?:(?:auf|zur|nur) )?(?:die )?(?:hälfte|halbe(?: (?:kraft|helligkeit|stärke|höhe))|halb)(?: (?:hoch|runter|herunter|auf|zu|offen|geschlossen))?"),
    ("by", r"um (?P<by>\d+(?:\.\d+)?) ?(?P<byunit>prozent|grad)"),
    ("number", r"(?:(?:auf|zu|nur|bei) )?(?P<n>\d+(?:\.\d+)?)(?: (?P<unit>prozent|grad(?: celsius)?))?(?: helligkeit)?"),
)
_BIT = r"etwas|ein bisschen|ein bissl|bisschen|bissl|ein wenig|ein stück|ein kleines stück|leicht|ein klein wenig"
_MORE = r"heller|wärmer|lauter|höher|mehr|erhöhe?n?|steiger[en]?n?|anheben"
_LESS = r"dunkler|kälter|kühler|leiser|niedriger|tiefer|weniger|verringer[en]?n?|reduzier(?:en?)?|senke?n?|absenken|herunterdimmen|runterdimmen|abdunkeln"
_PARTICLE = {"an": "on", "ein": "in", "auf": "up", "hoch": "high", "rauf": "high", "herauf": "high", "hinauf": "high", "nach oben": "high", "aus": "off", "ab": "ab",
             "zu": "shut", "runter": "low", "herunter": "low", "hinunter": "low", "nach unten": "low"}
_VERB = (r"mache?n?|schalte?n?|drehe?n?|stelle?n?|setze?n?|fahre?n?|ziehe?n?|dimme?n?|änder[en]?n?|veränder[en]?n?|reg(?:el|le|eln)|bringe?n?|knipse?n?|"
         r"laufen|spielen?")
_INFINITIVE = re.compile(r"(?!runter|unten|oben)(?:\w*(?:mach|schalt|dreh|stell|setz|fahr|zieh|dimm|knips|öffn|schließ|start|stopp|beend|lösch|heiz|kühl|senk|laufe?|heb)en|(?:ver)?ändern|\w*ieren|spielen|pausieren)")
_SPLIT = r"(?:mach|schalt|dreh|knips|fahr|zieh|geh|kurbel|klapp|leg)(?:en|n)"
_WORDS = (  # (what it is, how it is said). The first that fits counts.
    ("open", r"öffne?n?|aufmachen"), ("close", r"schließe?n?"),
    ("on", r"aktivier(?:en?)?|starte?n?|anlassen(?= bitte)"), ("off", r"deaktivier(?:en?)?|stoppe?n?|stopp|beende?n?|abstellen|löschen|lösche?"),
    ("run", r"ausführen|führe?"),
    ("pause", r"pausier(?:en?)?|pause|anhalten|halte?"), ("play", r"fortsetzen|fort|weiter(?:laufen|spielen|abspielen)?|wieder (?:abspielen|laufen|spielen|starten)|abspielen"),
    ("heat", r"(?:auf)?heize?n?"), ("cool", r"(?:ab|herunter|runter)?kühle?n?"),
    ("lit", r"beleuchten?|erleuchten?|erhellen?"), ("neutral", r"einstellen|einregeln"),
)


@dataclass
class _Part:
    kind: str = ""
    noun: str = ""                                  # the word for it, "jalousie"
    name: list[str] = field(default_factory=list)   # words that belong to the name of a device
    room: str = ""                                  # "im bad", "im ganzen haus", "" for the room of the microphone
    here: bool = False
    outside: bool = False
    all: bool = False
    everything: bool = False
    does: str = ""
    verb: str = ""
    value: str = ""
    unit: str = ""
    by: str = ""
    way: str = ""
    bit: bool = False
    scene: str = ""
    colour: str = ""
    only: bool = False
    keep: bool = False
    too: bool = False
    aim: bool = False  # "auf 20", not just "20"


@lru_cache(maxsize=8)
def _reader(rooms: tuple[str, ...], names: tuple[str, ...], scenes: tuple[str, ...]):
    def any_of(words) -> str:
        return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) or r"(?!)"

    room = any_of(rooms)
    kinds = [(f"kind:{kind}", said) for kind, said in _KINDS.items()]
    table = [
        ("join", r"szene|stimmung|lichtstimmung|modus"), ("scene", any_of(scenes)),
        ("colour", rf"(?:(?:auf|zu|in) )?(?:{_COLOURS})"), ("tint", rf"{_COLOUR}|färbe?n?|einfärben"),
        ("place", r"position"),
        ("house", _HOUSE), ("outside", _OUTSIDE), ("here", _HERE),
        ("room", rf"{_IN}(?P<room>{room})(?:e?s)?"), ("table", r"(?:am|über dem|überm|über den) esstisch"),
        ("name", any_of(names)),
        *[(f"in:{kind}", rf"(?P<{kind}>{room})(?:n|s)?(?:{said})") for kind, said in _KINDS.items()],
        *kinds,
        ("all", r"alle[rsn]?(?! \w+ (?:nicht|außer))|sämtliche[rn]?"),
        *_VALUES,
        ("only", r"nur"),
        ("bit", _BIT), ("much", r"viel|deutlich"), ("more", _MORE), ("less", _LESS),
        *_WORDS,
        ("split", rf"(?P<particle>an|ein|aus|ab|auf|zu|hoch|rauf|herauf|runter|herunter|hinunter|hinauf)(?:zu)?{_SPLIT}"),
        ("fill", _FILL), ("too", r"auch|ebenso|genauso"),
        ("keep", r"lasse?n?"),  # "Lass das Licht an" changes nothing. Only music is let go on.
        ("verb", _VERB),
        ("do", any_of(_PARTICLE)),
    ]
    return [(what, re.compile(rf"(?:{said})(?= |$)")) for what, said in table]


def _read(words: str, reader, names: dict[str, str]) -> _Part | None:
    """The blocks of one order, None when a word is left over or two of them do not fit together."""
    part, at = _Part(), 0
    while at < len(words):
        hit = next(((what, m) for what, pattern in reader if (m := pattern.match(words, at)) and m.end() > at), None)
        if hit is None:
            return None
        what, match = hit
        said, at = match[0], match.end() + 1
        if _INFINITIVE.fullmatch(said) and not re.fullmatch(r"(?:(?:bitte|mal|jetzt|lassen|laufen|(?:im|in der|in diesem|auf der) [a-zäöüß\0]+) ?)*", words[at:]):
            return None  # "Die Rollos fahren runter" tells. In an order this form stands at the end.
        if what == "split":
            part.verb = part.verb or re.sub(r"^(?:zu)", "", said[len(match["particle"]):])
        if what in {"fill", "verb", "neutral", "join"}:
            if what == "verb":
                part.verb = part.verb or said
                part.kind = part.kind or ("light" if said.startswith("dimm") else "")
            elif what == "join":
                part.does = part.does or "run"
            continue
        if what.startswith("in:"):
            if part.room or part.kind and part.kind != what[3:]:
                return None
            part.kind, part.room = what[3:], "\0" + match[what[3:]]
            part.noun = said[len(match[what[3:]]):]
        elif what.startswith("kind:"):
            kind = what[5:]
            if part.kind and part.kind != kind:
                return None
            part.kind = kind
            if not part.noun or part.noun in {"helligkeit", "temperatur"}:
                part.noun = said
        elif what in {"room", "table", "house"}:
            if part.room:
                return None
            part.room = {"room": "\0" + (match.groupdict().get("room") or ""), "table": "\0esszimmer", "house": "im ganzen haus"}[what]
            part.kind = part.kind or ("light" if what == "table" else "")
        elif what == "place":
            if part.kind not in {"", "shade"}:
                return None
            part.kind = "shade"
        elif what == "name":
            if (kind := names.get(said, "")) and part.kind not in {"", kind}:
                return None
            part.kind = part.kind or kind
            part.name.append(said)
        elif what == "scene":
            if part.scene:
                return None
            part.scene = said
        elif what == "tint":
            part.colour, part.kind = part.colour or "?", part.kind or "light"
        elif what == "colour":
            part.colour, part.kind = re.sub(r"^(?:auf|zu|in) ", "", said).replace("weiss", "weiß"), part.kind or "light"
        elif what in {"here", "outside", "all", "only", "bit", "keep", "too"}:
            setattr(part, what, True)
            part.everything |= said == "alles"
        elif what in {"top", "low", "half", "number", "by"}:
            if part.value or part.by:
                return None
            if what == "by":
                part.by, part.unit = match["by"], match["byunit"]
            else:
                part.value = {"top": "100", "low": "5", "half": "50"}.get(what) or match["n"]
                part.unit = "" if what != "number" else (match["unit"] or "").split(" ")[0]
                if "helligkeit" in said:
                    if part.kind not in {"", "light"}:
                        return None
                    part.kind = "light"
                part.aim = what != "number" or re.match(r"(?:auf|zu|bei) ", said) is not None
                part.only |= said.startswith("nur ")
                part.colour = part.colour or ("low" if what == "low" else "top" if what == "top" else "")
        elif what in {"more", "less"}:
            if part.way and part.way != what:
                return None
            part.way = what
            felt = next((k for k, w in (("music", "lau|leis"), ("heat", "wärm|kält|kühl"), ("light", "hell|dunk|dimm")) if re.match(w, said)), "")
            if felt and part.kind not in {"", felt}:
                return None
            part.kind = part.kind or felt
        elif what == "lit":
            if part.kind not in {"", "light"} or part.does:
                return None
            part.kind, part.does = "light", "on"
        elif what == "much":
            return None  # How much "viel" is, comfort.py knows.
        else:
            does = _PARTICLE[match["particle"]] if what == "split" else _PARTICLE[said] if what == "do" else what
            if what == "split" and match["particle"] == "auf" and "dreh" not in said:
                does = "open"
            if part.does and does != part.does:
                pair = (part.does, does)
                if does == "in" or pair in {("run", "off"), ("run", "on"), ("open", "up"), ("close", "shut"), ("heat", "up"), ("cool", "low"), ("cool", "ab"), ("play", "ab"), ("play", "low")}:
                    continue  # "Führe … aus", "öffne … auf 20 Prozent", "heize … auf"
                if pair == ("pause", "on"):
                    continue  # "Halt … an"
                if pair == ("run", "run"):
                    continue
                return None
            part.does = does
    return part


_DOING = ("does", "value", "unit", "aim", "by", "way", "bit", "colour", "verb")  # what is to happen, not where or with what
_ON, _OFF, _UP, _DOWN = {"on", "in", "run"}, {"off", "ab"}, {"high", "up", "open"}, {"low", "shut", "close"}


def _said(part: _Part, house: "House") -> str | None:
    """The plain sentence for these blocks, None when they are no complete order."""
    if part.does == "ab" and not part.verb.startswith(("dreh", "schalt")) or part.does == "up" and part.verb.startswith(("stell", "setz")):
        return None  # "Licht ab …", "Stell die Rollos auf …": the time or the value was not heard.
    if part.value and part.way and part.aim and part.unit:
        part = replace(part, way="")  # "Senke das Licht auf 20 Prozent" names the goal.
    if part.value and part.way:  # "10 Prozent lauter" is a step and never the new value.
        if not part.unit:
            return None
        part = replace(part, by=part.value, value="", colour="")
    if (part.by or part.bit) and (part.value or part.everything or part.outside or part.scene):
        return None
    level = part.colour if part.colour in {"low", "top"} else ""
    colour = "" if level else part.colour
    where, does = part.room, part.does
    name = " ".join(part.name)
    kind = part.kind
    if does in {"pause", "play"} and kind != "music":
        return None  # "Halte die Heizung auf 25 Grad" is no change.
    if part.scene:
        if name or part.value or part.way or colour or kind not in {"", "light"} or does not in _ON:
            return None
        return f"szene {part.scene} {where}".strip()
    if does in {"heat", "cool"}:
        if kind not in {"", "heat"} or not part.value:
            return None
        kind, does = "heat", ""
    if part.unit == "grad" and kind == "" and not name:
        kind = "heat"
    if does == "up" and kind in {"heat", "music"} and not (part.bit or part.verb.startswith("dreh")):
        return None  # "Stell die Heizung im Bad auf …": the number was not heard.
    if kind == "heat":
        if name or colour or level or part.unit == "prozent" or part.all and part.noun not in {"heizungen", "thermostate"}:
            return None
        if part.value:
            return f"heizung {where} auf {part.value} grad" if part.unit == "grad" or 12 <= float(part.value) <= 28 else None
        way = part.way or ("more" if does in {"high", "up"} else "less" if does == "low" or part.bit and does == "shut" else "")
        if part.by and (part.unit != "grad" or not way):
            return None
        if not way:
            return None if part.bit else f"heizung aus {where}".strip() if does in _OFF else None
        size = f"um {part.by} grad" if part.by else "etwas" if part.bit else ""
        return f"heizung {where} {size} {'wärmer' if way == 'more' else 'kälter'}"
    if part.keep and (kind != "music" or does != "play"):
        return None
    if kind == "music":
        if name or colour and not level or part.by:  # There is no step of a given size for music.
            return None
        if part.value and not part.aim and does in _UP | _DOWN:
            return None  # "Dreh die Musik 10 Prozent auf" is a step.
        if part.value:
            return f"musik auf {part.value} prozent {where}" if part.unit != "grad" else None
        way = part.way or ("more" if does in {"high", "up"} else "less" if does == "low" else "")
        if way:
            return f"musik {'lauter' if way == 'more' else 'leiser'} {where}"
        if part.bit:
            return None
        does = {"on": "an", "in": "an", "off": "pause", "pause": "pause", "play": "weiter"}.get(does)
        return f"musik {does} {where}" if does and part.noun not in {"lautstärke", "ton"} else None
    if does in {"pause", "play", "run"}:
        return None
    if kind == "shade" and part.bit and does in _UP | _DOWN and not name:
        return f"rollos {where} etwas {'hoch' if does in _UP else 'runter'}"
    if (part.by or part.bit) and not (part.way and (kind == "light" or name and not kind) and part.unit != "grad"):
        return None  # "Rollos leicht schließen", "Fenster um 20 Prozent auf": without a form for the step nothing moves, least of all all the way.
    if part.outside and not (kind == "gate" and name):  # "Mach draußen alles aus": the lamps out there, each by its name. No gate, no socket.
        lamps = [e for e in house.catalog.entries(only_allowed=True) if e.group == "light" and not e.critical and not e.parent
                 and re.search(r"garten|terrasse|außen|hof|balkon|einfahrt|carport", (e.room or "").casefold())]
        if where or name or part.value or part.way or not (part.everything or kind == "light") or not lamps or does not in _ON | _OFF:
            return None
        return " und ".join(f"{e.name.lower()} {'aus' if does in _OFF else 'an'}" for e in lamps[:4])
    if part.everything:
        if name or kind or part.value or part.way:
            return None
        if does in {"shut", "close"} and where:
            there = {e.group for e in house.catalog.entries(only_allowed=True) if e.room == part.noun}
            return " und ".join(said for group, said in (("shading", f"rollos {where} runter"), ("window", f"fenster {where} zu")) if group in there) or None
        return f"alles aus {where}" if does in _OFF and where else None
    if kind in {"gate", "window"} or name and not kind and not part.verb.startswith("dreh") and does in {"up", "open", "shut", "close"}:
        if part.value or part.way or colour or does not in _UP | _DOWN:
            return None
        return f"{name or part.noun.removesuffix('e').removesuffix('s')} {where} {'auf' if does in _UP else 'zu'}"
    if kind == "shade":
        thing = f"{part.noun if name else 'rollos'} {name}".strip()
        if part.value and not level:
            return f"{thing} {where} auf {part.value} prozent" if part.unit != "grad" and not (does == "open" and part.value != "50") else None
        return f"{thing} {where} {'hoch' if does in _UP else 'runter'}" if does in _UP | _DOWN and not (part.value or part.way) else None
    if kind == "light" or name:
        thing = name or ("alle lichter" if part.all and not where else "licht")
        if colour:
            return f"licht {where} auf {colour}" if colour != "?" and not name and not part.value else None
        if part.value:
            return f"{thing} {where} auf {part.value} prozent" if part.unit != "grad" else None
        if part.way:
            size = f"um {part.by} prozent" if part.by else "etwas" if part.bit else ""
            return f"{thing} {where} {size} {'heller' if part.way == 'more' else 'dunkler'}"
        turned = re.match(r"dreh", part.verb)
        if does in {"high", "low"} or does == "up" and not turned:
            return None
        return f"{thing} {where} {'an' if does in _ON or does == 'up' else 'aus'}" if does in _ON | _OFF | {"up"} else None
    if where and not does and (part.unit == "prozent" or level):  # Light or blinds: the usual way asks.
        return f"{where} auf {part.value} prozent"
    return None


def _order(words: str, reader, names: dict[str, str], house: "House", rooms: dict[str, str]) -> str | None:
    """One order or several in one breath: "Küche auf 30 % und Esszimmer auf 60 %", "Rollos auf, aber nur halb"."""
    parts = []
    for said in re.split(r" ?, (?:und |aber |dann )?| (?:und dann|und|aber|dann) ", words):
        if not said.strip():
            continue
        if (part := _read(said.strip(), reader, names)) is None:
            return None
        if parts and part.only and part.value and not (part.kind or part.room or part.name or part.does):
            parts[-1] = replace(parts[-1], value=part.value, unit=part.unit, does="")  # "… aber nur halb"
            continue
        parts.append(part)
    if not parts or len(parts) > 4:
        return None
    last = None
    for part in parts:  # "Licht in der Küche an und im Bad aus": the kind goes on until another one is named.
        if not (part.kind or part.name or part.scene or part.everything) and last is not None:
            part.kind, part.noun = last.kind, last.noun
        last = part if part.kind else last
    for before, part in zip(parts, parts[1:]):  # "Licht im Bad an, im Flur auch und in der Küche aus"
        if part.too and not (part.does or part.value or part.way or part.scene):
            for key in _DOING:
                setattr(part, key, getattr(before, key))
    following = None
    for part in reversed(parts):  # "Küche und Bad auf 30 Prozent": what comes at the end counts for all.
        done = part.does or part.value or part.way or part.scene or part.colour
        if not done:
            if following is None:
                return None
            for key in _DOING:
                setattr(part, key, getattr(following, key))
            part.kind, part.noun = part.kind or following.kind, part.noun or following.noun
        elif part.value and not part.unit and following is not None and following.value:
            part.unit = following.unit  # "Im Bad 23 und im Büro 20 Grad"
        following = part
    if len(parts) > 1 and len({bool(p.room or p.name) for p in parts}) > 1:
        return None  # "Licht im Bad an und Rollos hoch": which room the second one means is not said.
    spoken = {r: saying.room_phrase(room).lower() for r, room in rooms.items()}
    entries = house.catalog.entries(only_allowed=True)
    for part in parts:
        if part.room.startswith("\0"):
            real = rooms.get(part.room[1:])
            if real is None:
                return None
            part.room = spoken[part.room[1:]]
            part.noun = real if part.everything else part.noun
    if any(p.value and (p.unit == "prozent" or p.colour in {"low", "top"}) and not (p.kind or p.name) for p in parts):
        # "Küche auf 30 % und Esszimmer auf 60 %": a room without blinds settles that the light is meant.
        shaded = {saying.room_phrase(e.room).lower() for e in entries if e.group == "shading" and e.room}
        if any(p.room and p.room not in shaded for p in parts):
            parts = [p if p.kind or p.name else replace(p, kind="light") for p in parts]
    told = [_said(part, house) for part in parts]
    return " und ".join(" ".join(t.split()) for t in told) if all(told) else None


# ------------------------------------------------------------------ questions: which words may stand in them, in any order
def _only(words: list[str], allowed: str) -> bool:
    return all(re.fullmatch(allowed, w) for w in words)


_ASK_FILL = r"wie|hoch|niedrig|ist|sind|hat|haben|habe|wir|es|die|der|das|den|dem|des|von|vom|denn|gerade|aktuelle?r?|aktuell|jetzt|momentan|heute|noch|mir|uns|bitte|mal|derzeit"
_TELL = r"sage?|nenne?|gib|gebe|verrate?|zeige?"
_WARM = rf"{_ASK_FILL}|{_TELL}|warm|kalt|viel|wieviel|grad|(?:raum|außen|soll|ziel)?temperatur|welche[rs]?|auf|thermostats?|heizung|eingestellt|gestellt|steht|was|wert|zustand"
_LAMPS = r"lichter|licht|lampen?"


def _question(words: str, where: str, outside: bool) -> str | None:
    bag = words.split()
    has = set(bag)
    if not bag:
        return None
    if _only(bag, rf"{_ASK_FILL}|{_TELL}|spät|viel|wieviel|uhr|uhrzeit|zeit") and has & {"uhrzeit", "uhr", "spät"} and not where:
        return "wie spät ist es"
    if _only(bag, rf"{_ASK_FILL}|{_TELL}|was|für|ein|welche[rsn]?|datum|tag") and ("datum" in has or "tag" in has and has & {"welcher", "welchen", "was"}) and not where:
        return "welches datum haben wir"
    if _only(bag, _WARM) and has & {"warm", "kalt", "grad", "temperatur", "außentemperatur", "raumtemperatur", "solltemperatur", "zieltemperatur"}:
        if outside or "außentemperatur" in has:
            return "wie warm ist es draußen"
        if has & {"eingestellt", "gestellt", "solltemperatur", "zieltemperatur"}:
            return f"auf wie viel grad steht die heizung {where}".strip()
        return f"wie warm ist es {where}".strip()
    any_ = r"irgendein(?:e[rs]?)?|irgendwelche|irgendwo|ein|noch|alle|alles|welche[rs]?|wie|viele|was|gerade|denn|die|das|sind|ist|brennen|brennt|leuchten|überall"
    if _only(bag, rf"{any_}|{_LAMPS}|an|aus") and (has & {"lichter", "licht", "lampen", "lampe"} and has & {"sind", "ist", "brennen", "brennt", "leuchten"} or has >= {"was", "an"} and has & {"ist"} and where):
        return f"ist das licht {where} an" if where else "welche lichter brennen"
    if _only(bag, rf"{any_}|fenster|offen|auf|zu|geschlossen") and "fenster" in has and has & {"offen", "auf", "zu", "geschlossen"} and has & {"sind", "ist"}:
        return f"welche fenster sind {where} offen".replace("  ", " ")
    return None


# ------------------------------------------------------------------ music: from one title to the next
_TITLE = r"lied(?:es)?|titel|song|stück|track"
_TRACK = (rf"{_TITLE}|ein(?:en|s)?|das|den|dem|diese[sn]?|zum|zu|musik|spring[en]?n?|spul[en]?n?|vor|starte?n?|spiele?n?|abspielen|ab|hören|ich|wir|will|wollen|möchten?|würden?|"
          r"gerne?|bitte|mal|weiter(?:springen|spulen|schalten)?|vorspulen|überspring(?:en?)?|nächste[rsn]?|(?:vorherige|letzte)[rsn]?|nochmal|wieder|andere[rsn]?|zurück(?:spulen|springen)?|rückwärts")


def _track(words: str, where: str) -> str | None:
    bag = words.split()
    if not _only(bag, _TRACK) or not re.search(rf"\b(?:{_TITLE})\b", words):
        return None
    back = re.search(r"\b(?:zurück\w*|(?:vorherige|letzte)\w*|rückwärts)\b", words)
    on = re.search(r"\b(?:nächste\w*|weiter\w*|(?:spul|spring)\w* .*vor|vorspulen|überspring\w*|andere\w*)\b", words)
    if bool(back) == bool(on) or re.fullmatch(r"(?:(?:das|den|dem) )?letzte\w* \w+", words):  # "Das letzte Lied" may only be named.
        return None
    return f"{'vorheriges' if back else 'nächstes'} lied {where}".strip()


# ------------------------------------------------------------------ timers and lists: a name that may be any word
_SPAN = r"(?:\d+(?:\.\d+)?|eine[rn]?|anderthalb|eineinhalb)(?: (?:halbe[n]?|viertel))? (?:stunden?|minuten?|sekunden?)(?: und \d+ (?:minuten?|sekunden?))?|(?:halbe |viertel)stunde"
_TIMER = (
    ("extend", r"verlänger\w*|mehr|länger|dazu"), ("shorten", r"verkürz\w*|verringer\w*|reduzier\w*|weniger|kürzer|kürzen?"),
    ("stop", r"stopp?e?n?|beende?n?|lösch(?:en?)?|br[ei]che?|abbrechen|abstellen|ausschalten|ausmachen|deaktivier(?:en?)?|aus|streiche?n?|entfern(?:en?)?"),
    ("hold", r"pausier(?:en?)?|anhalten|halte?|pause"), ("resume", r"fortsetzen|fort|weiter(?:laufen)?"),
    ("left", r"status|restzeit|lange|endet|fertig|ende|macht|wann|läuft|dauert|braucht"),
)


def _timer(words: str) -> str | None:
    if not re.search(r"\btimers?\b", words):
        return None
    words = re.sub(r"\b(?:eine[rn]?|1) viertel stunde\b|\b(?:einer? )?viertelstunde\b", "15 minuten", words)
    span = next(iter(re.findall(rf"\b(?:{_SPAN})\b", words)), "")
    rest = re.sub(rf"\b(?:(?:um|auf|für|von|über) )?{re.escape(span)}\b", " ", words, count=1) if span else words
    name = ""
    called = (r"\btimer (?:für|mit)(?: die| den| das| der)? (?P<x>[a-zäöüß]{3,20})\b(?P<keep>)", r"\b(?:namens|genannt) (?P<x>[a-zäöüß]{3,20})\b(?P<keep>)",
              r"\b(?:und )?(?:nenne?|taufe?) ihn (?P<x>[a-zäöüß]{3,20})\b(?P<keep>)", r"\bund ihn (?P<x>[a-zäöüß]{3,20}) nennen\b(?P<keep>)")
    rest = " ".join(rest.split())
    for pattern in called:
        if match := re.search(pattern, rest):
            name, rest = match["x"], f"{rest[:match.start()]} {'timer' if match[0].startswith('timer') else ''} {rest[match.end():]}"
            break
    rest = re.sub(r"\btimers\b", "timer", rest)
    known = "|".join(p for _, p in _TIMER)
    small = r"ein(?:en|er)?|der|den|die|das|dem|des|mein(?:e[nmrs]?)?|unser(?:e[nmrs]?)?|bitte|mal|ab|an|zu|noch|vom|von|wie|was|ist|geht|um|alle|sämtliche|starte?n?|stelle?n?|setze?n?|mache?n?|lasse?n?|timers?|pizza-timer"
    if not name and (match := re.search(rf"\b(?!(?:{small}|{known})\b)(?P<x>[a-zäöüß]{{3,20}}) timers?\b", rest)):
        name, rest = match["x"], rest[:match.start("x")] + rest[match.end("x"):]
    if re.search(r"\b(?:ist|sind|war|geht|läuft|wie|was|wann|macht|dauert|braucht|endet|fertig|lange|status|restzeit)\b", rest):
        # Asked or told: "Ist der Timer aus?" stops none, "Der Timer ist zehn Minuten" sets none.
        asks = re.search(r"\b(?:wie|was|wann|status|restzeit)\b", rest) or re.match(r"(?:ist|geht|läuft)\b", rest)
        return f"wie lange läuft der {name} timer noch".replace("  ", " ") if asks and not span and _only(rest.split(), rf"{small}|{known}") else None
    if not _only(rest.split(), rf"{small}|{known}"):
        return None
    does = {what for word in rest.split() for what, pattern in _TIMER if re.fullmatch(pattern, word)}
    if "stop" in does and does <= {"stop"} or "hold" in does or "resume" in does:
        what = next(w for w in ("resume", "hold", "stop") if w in does)
        if span:
            return None  # "Den 5 Minuten Timer stoppen" names it by its length.
        if what == "stop" and re.search(r"\b(?:alle|sämtliche)\b", rest):
            return "stopp alle timer"
        thing = f"den {name} timer" if name else "den timer"
        return {"stop": f"stopp {thing}", "hold": "pausiere den timer", "resume": "timer fortsetzen"}[what]
    thing = f"den {name} timer" if name else "den timer"
    if does in ({"extend"}, {"shorten"}) and span:
        return f"{'verlängere' if 'extend' in does else 'verkürze'} {thing} um {span}"
    if does == {"left"} and not span:
        return f"wie lange läuft der {name} timer noch".replace("  ", " ")
    if not does and span and parse_duration(span):
        return f"stell einen timer für {name} auf {span}" if name else f"timer {span}"
    return None


_LIST = (r"(?:(?:auf|zu|zur|zum|in|von|vom|aus) )?(?:(?:der|die|den|dem|das|meine[rn]?|meinem|unsere[rn]?|unserem) )*(?P<list>(?:einkaufs?[ -]?)?liste|einkaufszettel|einkauf)")
_PUT = r"füge?|hinzu(?:fügen)?|setzt?|setzen?|schreibt?|schreiben?|ergänzen?|packe?n?|auf|dazu|rauf|drauf|bitte|noch|mal|mir|uns"
_TAKE = r"entferne?n?|lösche?n?|streiche?n?|hake?|abhaken|nimm|nehmen|raus|runter|rausnehmen|runternehmen|weg|ab|bitte|mal|wieder|mir|uns|die|den|das"


def _list(text: str) -> str | None:
    """ "Füge der Einkaufsliste Milch hinzu". The item keeps the way it was said and may be any words between the verb parts."""
    if not (match := re.search(rf"(?:^|(?<= )){_LIST}(?= |$)", text, re.I)):
        return None
    if match["list"].casefold() == "einkauf" and not re.search(r"(?:auf|zu|zum|von|vom|aus|dem|meinem|unserem) (?:\w+ )?einkauf", match[0], re.I):
        return None
    words = f"{text[:match.start()]} {text[match.end():]}".split()
    taken = re.search(r"\b(?:raus|runter|weg|entferne?|streiche?|lösche?|hake?|abhaken)\b|\b(?:von|vom|aus) ", f"{' '.join(words)} {match[0]} ", re.I)
    for allowed, needs, form in ((_PUT, r"hinzu\w*|ergänz\w*|setz\w*|schreib\w*|pack\w*|nimm", "setz {} auf die einkaufsliste"),
                                 (_TAKE, r"entfern\w*|lösch\w*|streich\w*|hake?|abhaken|raus\w*|runter\w*|weg|nehmen", "streich {} von der einkaufsliste")):
        # "Schreib Oma die Liste", "Pack die Tasche zum Einkauf", "auf die Liste der Gäste": no entry.
        if allowed == _PUT and (taken or not (re.match(r"(?:auf|zu|zur|zum|in)\b", match[0], re.I) or re.search(r"\bhinzu|\bergänz", text, re.I))
                                or re.match(r" (?:der|des|für|von|mit)\b", text[match.end():], re.I)
                                or match["list"].casefold() == "einkauf" and re.match(r"\w+ (?:die|den|das|der|meine\w*|unsere\w*|dein\w*)\b", text, re.I)):
            continue
        left, right = 0, len(words)
        while left < right and re.fullmatch(allowed, words[left], re.I):
            left += 1
        while right > left and re.fullmatch(allowed, words[right - 1], re.I):
            right -= 1
        item, used = words[left:right], words[:left] + words[right:]
        if item and len(item) < 6 and any(re.fullmatch(needs, w, re.I) for w in used) and not re.search(r"\b(?:nicht|kein\w*|liste|ob|wenn|was|wie|dass|mich|dich|dir|sich|ihn|ihm|ihr|sie|es|er|ich|wir|du|ist|sind|war|hat|habe|haben|hast|steht|stehen|alles)\b", " ".join(item), re.I):
            return form.format(" ".join(item))
    return None


# ------------------------------------------------------------------ the way in
def _names(house: "House", rooms: dict[str, str]) -> dict[str, str]:
    """The words that name a device of the house and its kind, "" when several kinds share the word. The alarm is none of them: it has its own fixed sentences."""
    out: dict[str, str] = {}
    groups = {"light": "light", "shading": "shade", "gate": "gate", "window": "window"}
    plain = re.compile("|".join(_KINDS.values()))
    for entry in house.catalog.entries(only_allowed=True):
        if entry.type in {"Alarm", "SmokeAlarm"}:
            continue
        for word in re.findall(r"[a-zäöüß]{3,}", " ".join((entry.name, *entry.aliases)).lower()):
            if word not in rooms and not plain.fullmatch(word) and entry.group in groups and word not in {"und", "fernseher", "türen", "der", "die", "das"}:
                out[word] = groups[entry.group] if out.get(word, groups[entry.group]) == groups[entry.group] else ""
    return out


def names_device(text: str, house: "House", rooms: dict[str, str]) -> bool:
    """Does the sentence name something of the house that could be switched?"""
    words = re.findall(r"[a-zäöüß]+", text.lower())
    own = {w for e in house.catalog.entries(only_allowed=True) for w in re.findall(r"[a-zäöüß]{4,}", " ".join((e.name, *e.aliases)).lower())} | set(rooms)
    plain = re.compile(rf"(?:\w*(?:{'|'.join(_KINDS.values())}|tür|garage|alarm\w*|lüftung|szene|\w*stimmung|lamellen|alles))")
    return any(w in own or plain.fullmatch(w) for w in words)


_EXCEPT = re.compile(rf"^(?P<verb>(?:bitte )?\w+ )?(?P<first>überall )?(?:(?:das|die|den|alle|sämtliche) )*(?P<thing>lichte?r?|lampen|rollos?|roll?l[aä]den|jalousien?|raffstores?)(?: (?P<house>{_HOUSE}))? (?P<does>an|aus|hoch|runter|auf|zu),? "
                     rf"(?:(?:aber|nur) )?(?P<but>außer|ausser|bis auf|(?:lasse? (?:es|sie|das licht|die) )?(?=(?:im|in der|auf der|bei) ))(?P<where>[\wäöüß ]+?)"
                     rf"(?P<rest> (?:nicht|an|aus|oben|unten|offen|zu)(?:lassen)?)?[.! ]*$", re.I)


def exception(text: str) -> str:
    """ "Licht überall aus, aber lass es im Kinderzimmer an" -> "Alle Lichter aus außer im Kinderzimmer", which comfort.py knows."""
    match = _EXCEPT.match(text)
    if match is None or not (match["house"] or match["first"] or re.search(r"\b(?:alle|sämtliche)\b", text, re.I)):
        return text
    plainly = match["but"].lower().strip() in {"außer", "ausser", "bis auf"}
    if plainly == bool(match["rest"]) or not plainly and not match["but"] and match["rest"].strip().lower() != "nicht":
        return text
    if match["but"].lower().startswith("lass") and match["rest"].strip().lower() == match["does"].lower():
        return text  # "Alle Lichter aus, aber lass es im Bad aus" contradicts itself.
    thing = "Lichter" if match["thing"].lower().startswith(("li", "la")) else "Rollos"
    return f"Alle {thing} {match['does']} außer {match['where'].strip()}"


_CUT_OFF = re.compile(r"\b(?:der|die|das|den|dem|des|im|in|vom|von|um|und|oder|aber|beim|bei|eine[nmr]?)[ .!?…]*$", re.I)
_PLAY = re.compile(r"(?:bitte )?spiele? (?:mal )?(?:bitte )?(?:den |das )?(?P<which>nächste|vorherige|letzte)[ns]? (?:lied|titel|song|stück)(?: nochmal| noch einmal)?(?: ab)?[.! ]*", re.I)


def titled(text: str) -> str:
    """ "Spiele das nächste Stück" is no title to look for."""
    match = _PLAY.fullmatch(text)
    return text if match is None else "Nächstes Lied" if match["which"].lower() == "nächste" else "Vorheriges Lied"


PLURAL = re.compile(r"\b(?:rollos|roll?l[aä]den|jalousien|raffstores|lichter|lampen|leuchten)\b", re.I)


def plain(text: str, house: "House", room_names: dict[str, str]) -> str | None:
    """The same order in plain words, None when a word in it is unknown or the blocks make no order."""
    if len(text.split()) > 18 or _CUT_OFF.search(text):
        return None
    clean = " ".join(re.sub(r"[!?.;:„“\"'()]+(?=\s|$)", " ", text.replace("%", " Prozent ").replace("°", " Grad ").replace("-", " ")).replace(",", " , ").split())
    words = normalize.numbers(re.sub(r"(\d) , (\d)", r"\1.\2", clean.lower()))
    asked = text.rstrip().endswith("?") and not re.match(r"(?:bitte )?(?:kannst|könntest|würdest|magst|können|könnten|würden)\b", words)
    if (done := _timer(words)) and not (asked and not done.startswith("wie lange")):
        return done
    if not asked and (done := _list(clean)):
        return done
    names = tuple(sorted(room_names, key=len, reverse=True))
    # A question and a title have one place at most, and the rest of the words in any order.
    places = rf"(?:^|(?<= ))(?:(?:{_HERE})|(?P<out>draußen|draussen|außen)|{_IN}(?P<room>{'|'.join(map(re.escape, names)) or '(?!)'})(?:e?s)?)(?= |$)"
    found = list(re.finditer(places, words))
    if len(found) < 2:
        spot = found[0] if found else None
        rest = " ".join((words[:spot.start()] + words[spot.end():]).split()) if spot else words
        where = saying.room_phrase(room_names[spot["room"]]).lower() if spot and spot["room"] else ""
        outside = bool(spot and spot["out"])
        if done := _question(rest, where, outside) or (None if outside else _track(rest, where)):
            return done
    if asked:
        return None  # "Rollos im Bad hoch?" may be a question about them.
    if re.match(r"(?:ist|sind|war|hat|haben|wie|was|wer|wo|wann|warum|welche\w*)\b", words):
        return None
    called = _names(house, room_names)
    moods = {name.lower() for name in _scenes(house)} - {"hell", "aus", "viel licht"}
    return _order(words, _reader(names, tuple(sorted(called)), tuple(sorted(moods))), called, house, room_names)


def _scenes(house: "House") -> list[str]:
    return [name for entry in house.catalog.entries(only_allowed=True) if entry.type == "LightControllerV2"
            for m in house.catalog.moods(entry.uuid, house.miniserver.state) if (name := str(m.get("name", "")))]
