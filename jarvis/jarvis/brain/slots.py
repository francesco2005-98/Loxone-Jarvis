"""Understanding an order by its parts, in any word order: action, device type, room, device, value.

The sentence patterns in quick.py come first: they are exact and keep open questions away. This is the
second stage for what they miss ("Mach im Bad die Heizung auf 23 Grad", "Pendelleuchte auf siebzig
Prozent", "Brennt in der Küche noch Licht?"). It answers with the same QuickCommand the quick path runs,
plus the devices it resolved, or with a question when the sentence is about the house but unclear.

Three rules keep it from switching what nobody asked for:
- A sentence with words of an open question ("warum", "gestern", "kostet", "funktioniert" ...) is never
  read as an order.
- An order needs an action word, a status question needs a state word or one of a few question forms.
- A device is only taken when its name fits clearly; two equally good devices lead to a question.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from . import quick

if TYPE_CHECKING:
    from ..areas import Area
    from ..house import House
    from ..loxone.catalog import Entry

# Words of an open question or of talk about the world: such a sentence goes to Gemini, never to the house.
OPEN = {
    "warum", "wieso", "weshalb", "gestern", "morgen", "übermorgen", "letzte", "letzten", "funktioniert", "funktionieren",
    "kostet", "kosten", "preis", "gesund", "besser", "beste", "besten", "sollte", "sollten", "man", "bedeutet",
    "heißt", "unterschied", "erfunden", "gegründet", "schlimm", "empfiehlst", "empfehlen", "englisch", "englische",
    "englischen", "übersetze", "übersetzen", "erkläre", "erklär", "erzähl", "erzähle", "witz", "gedicht", "lied", "singt",
    "mond", "sonne", "nordpol", "auto", "ampel", "stromausfall", "pflanze", "zimmerpflanze", "italien", "york",
    "spielt", "fußball", "kochen", "rezept", "vorschlag", "sorgen", "gang", "jahr", "welt", "geschichte",
    "muss", "müssen", "musst", "darf", "dürfen", "laut", "gesetz",
    "meisten", "durch", "normal", "schädlich", "augen", "lebens", "sinn", "normalerweise", "schimmel", "feucht",
}
_QUESTION_START = re.compile(r"^(?:wird|werden|was|wer|wann|wo|wofür|wozu|welcher tag|hast du|bist du|kannst du mir|kann man|wie geht|wie oft|wie lange|wie viel kostet)\b")
# "Wie ..." is a question about the house only in a few fixed forms (see STATUS_START); otherwise it is for Gemini.
_HOW = re.compile(r"^wie\b")
STATUS_START = re.compile(
    r"^(?:ist|sind|brennt|brennen|leuchtet|leuchten|läuft|laufen|hab ich|habe ich|haben wir|hast du|steht|stehen|"
    r"wie warm|wie kalt|wie hell|wie dunkel|welche temperatur|wie ist die temperatur|wie viel grad|wieviel grad|"
    r"auf wie viel grad|auf wieviel grad|auf welcher stufe|auf welche stufe|welche fenster|welches fenster|wie weit)\b")
STATE_WORDS = {"an", "aus", "offen", "auf", "zu", "geschlossen", "oben", "unten", "scharf", "unscharf", "gekippt", "warm",
               "kalt", "hell", "dunkel", "angelassen", "angeschaltet", "eingeschaltet", "ausgeschaltet", "noch"}

ON = {"an", "ein", "einschalten", "anschalten", "anmachen", "anknipsen", "aktivieren", "aktiviere"}
OFF = {"aus", "ausschalten", "ausmachen", "ausknipsen", "abschalten", "deaktivieren", "löschen", "lösche"}
UP = {"hoch", "rauf", "hochfahren", "rauffahren", "hochziehen", "aufziehen"}
DOWN = {"runter", "herunter", "runterfahren", "herunterfahren", "runterlassen", "herunterlassen", "zuziehen"}
OPEN_WORDS = {"auf", "öffnen", "öffne", "aufmachen", "aufmache"}
CLOSE_WORDS = {"zu", "schließen", "schließ", "schließe", "zumachen"}
STOP = {"stopp", "stop", "anhalten", "halt", "stoppe", "stoppen"}
VERBS = {"mach", "mache", "macht", "schalte", "schalt", "schaltet", "stell", "stelle", "stellt", "fahr", "fahre", "fahrt", "dreh",
         "drehe", "dimm", "dimme", "lass", "lasse", "setz", "setze", "regel", "regle", "heiz", "heize", "heizen", "knips", "knipse"}
# Function words that are neither a device nor a room.
FILLER = {"das", "die", "der", "den", "dem", "des", "ein", "eine", "einen", "einem", "es", "im", "in", "am", "an", "auf", "zu",
          "bei", "beim", "vom", "von", "mit", "und", "noch", "mal", "bitte", "doch", "ganz", "etwas", "bisschen", "wenig", "stück",
          "ich", "wir", "mir", "uns", "hier", "jetzt", "auch", "alle", "alles", "sämtliche", "überall", "grad", "prozent", "stufe",
          "ist", "sind", "hab", "habe", "haben", "steht", "stehen", "läuft", "brennt", "irgendwo", "wie", "welche", "welches",
          "hat", "genug", "angelassen", "gerade", "heller", "dunkler", "wärmer", "kälter", "kühler", "mehr", "weniger", "halb",
          "maximum", "minimum", "voll", "stimmung", "szene", "lichtstimmung", "modus", "oben", "unten", "offen", "geschlossen",
          "welcher", "welchem", "welchen", "viel", "wieviel", "weit", "steht", "läuft", "laufen", "leuchtet",
          "wieder", "nochmal", "gleich", "sofort", "schnell", "dann", "eben", "nun", "gern", "gerne", "hätte", "beide", "beiden"}
FLOOR_WORDS = {"unten", "oben", "erdgeschoss", "obergeschoss", "dachgeschoss", "untergeschoss", "eg", "og", "dg", "ug"}
MODES = {"automatik": 0, "auto": 0, "heizen": 1, "kühlen": 2, "manuell": 3}

TYPE_WORDS = {
    "light": {"licht", "lichter", "lampe", "lampen", "leuchte", "leuchten", "beleuchtung", "strahler", "spots"},
    "shading": {"rollo", "rollos", "rollladen", "rollläden", "rolladen", "rolläden", "jalousie", "jalousien", "raffstore",
                "raffstores", "beschattung", "markise", "lamellen"},
    "climate": {"heizung", "heizungen", "temperatur", "raumregler", "thermostat", "fußbodenheizung"},
    "window": {"fenster", "dachfenster", "oberlicht"},
    "gate": {"tor", "garagentor", "garage", "einfahrt", "hoftor", "gartentor"},
}


@dataclass
class Understood:
    command: quick.QuickCommand | None = None
    entries: list["Entry"] | None = None
    question: str | None = None
    choices: list["Entry"] = field(default_factory=list)
    reason: str = ""
    confidence: float = 0.0
    # What the question asks for and the order it completes, see dialog.fill.
    gap: dict | None = None


def _types(words: list[str], house: "House") -> set[str]:
    found = set()
    if _about_light(words):
        words = [w for w in words if w != "markise"]  # The light at the awning: here the awning is a place.
    for group, base in TYPE_WORDS.items():
        known = base | house.aliases.type_words(group)
        for word in words:
            if word in known or any(word.endswith(w) and len(word) - len(w) >= 3 for w in known if len(w) >= 5):
                found.add(group)
    if _about_light(words):
        found -= {"gate"}  # "Das Licht am Hoftor": whoever asks for light never gets a gate.
    return found


def _about_light(words: list[str]) -> bool:
    return any(w in TYPE_WORDS["light"] or w.endswith(("licht", "lampe", "lampen", "leuchte", "leuchten", "beleuchtung", "strahler")) for w in words)


def _rooms(text: str, room_names: dict[str, str], area: "Area") -> tuple[list[str], list[str], set[str]]:
    """(rooms named, unknown places named with a preposition like "im Keller", the words that named a room)."""
    found: list[str] = []
    spoken_words: set[str] = set()
    for spoken in sorted(room_names, key=len, reverse=True):
        if re.search(rf"\b{re.escape(spoken)}\b", text):
            room = room_names[spoken]
            if room not in found:
                found.append(room)
            spoken_words |= set(spoken.split())
            text = re.sub(rf"\b{re.escape(spoken)}\b", " ", text)
    if re.search(r"\bhier\b", text) and not found:
        found.extend(area.rooms[:1])
    unknown = [m for m in re.findall(r"\b(?:im|in der|in dem|auf der|auf dem)\s+([a-zäöüß]{3,})", text)]
    return found, unknown, spoken_words


def _value(text: str):
    """(number, unit) or (None, None). "auf halb" is 50."""
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(prozent|grad)\b", text) or re.search(r"\bauf (\d+(?:\.\d+)?)\b", text) \
        or re.search(r"\bstufe (\d+)\b", text) or re.search(r"(?:^| )(\d+(?:\.\d+)?)$", text)
    if match:
        unit = match.group(2) if match.lastindex and match.lastindex >= 2 else None
        return float(match.group(1)), unit
    if re.search(r"\b(?:auf )?halb\b", text):
        return 50.0, "prozent"
    if re.search(r"\b(?:maximum|volle helligkeit|ganz hell|volle pulle|voll)\b", text):
        return 100.0, "prozent"
    if re.search(r"(?:lüftung|lüfter|ventilator)\b.*\bminimum\b", text):
        return 0.0, "prozent"  # Not for a light: is its minimum off, or as dark as it can be?
    return None, None


def _content(words: list[str], rooms: list[str]) -> list[str]:
    room_words = {w for room in rooms for w in room.lower().split()}
    skip = FILLER | ON | OFF | UP | DOWN | OPEN_WORDS | CLOSE_WORDS | STOP | VERBS | room_words | STATE_WORDS
    return [w for w in words if w not in skip and not re.fullmatch(r"\d+(?:\.\d+)?", w)]


def _devices(house: "House", area: "Area", query_words: list[str], rooms: list[str], groups: set[str] | None,
             with_sensors: bool = False):
    """(clear devices, equally good devices) for the spoken name parts."""
    if not query_words:
        return [], []
    query_words = [w for w in query_words if not quick._NO_NAME.fullmatch(w)]
    query = quick._tokens(" ".join(query_words))
    if not any(t not in quick._WEAK for t in query):
        return [], []
    pool = [e for e in house.catalog.entries(only_allowed=True) if (with_sensors or e.group != "sensor")
            and (not groups or e.group in groups or e.group in {"other", "custom"})]
    if rooms:
        local = [e for e in pool if e.room in rooms]
        pool = local or pool
    else:
        local = [e for e in pool if e.room in area.rooms]
        found, ambiguous = quick._pick_named(house, " ".join(query_words), query, local)
        if found or ambiguous:
            return found, ambiguous
    return quick._pick_named(house, " ".join(query_words), query, pool)


def understand(text: str, house: "House", area: "Area", room_names: dict[str, str]) -> Understood | None:
    """The order in a normalised sentence, a question about it, or None for Gemini."""
    if not text:
        return None
    words = text.split()
    if any(w in OPEN for w in words) or _QUESTION_START.match(text):
        return None
    if re.search(r"\b(?:und|oder|aber|sondern|dann)\b", text):
        return None  # several orders are split by the caller; what is left is for Gemini
    if change := re.search(r"(?<!auf )\b(?:[1-4](?:\.5)?|0\.5) grad (?P<way>mehr|höher|hoch|rauf|weniger|niedriger|runter)\b", text):
        # "Ein Grad mehr": nobody means one degree.
        text = f"{text[:change.start('way')]}{'wärmer' if change['way'] in {'mehr', 'höher', 'hoch', 'rauf'} else 'kälter'}{text[change.end():]}"
        words = text.split()
    groups = _types(words, house)
    if groups & {"shading", "window", "gate"} and re.search(r"\b(?:etwas|bisschen|wenig|stück(?:chen)?|leicht|minimal|spalt)\b", text) and not re.search(r"\d", text):
        return None  # "Etwas schließen" must not close it all the way. blocks.py knows the step, where there is one.
    if by := re.search(r"\bum (?:etwa |ca )?(?=\d)", text):
        # "um 20 Prozent heller", "um 2 Grad hoch": a change, never a target.
        if "shading" in groups or not re.search(r"\d(?: grad| prozent)? (?:wärmer|kälter|kühler|heller|dunkler|hoch|höher|runter|niedriger|tiefer|rauf)\b", text):
            return None
        text = text[:by.start()] + text[by.end():]
        up = "wärmer" if "climate" in groups else "heller"
        down = "kälter" if "climate" in groups else "dunkler"
        text = re.sub(r"(?<=\d)( grad| prozent)? (?:hoch|höher|rauf)\b", rf"\1 {up}", text)
        text = re.sub(r"(?<=\d)( grad| prozent)? (?:runter|niedriger|tiefer)\b", rf"\1 {down}", text)
        if "climate" in groups:
            text = re.sub(r"(\d)(?! grad| prozent|[\d.])", r"\1 grad", text)
        words = text.split()
    rooms, unknown_places, room_words = _rooms(text, room_names, area)
    content = [w for w in _content(words, rooms) if w not in room_words]
    if STATUS_START.match(text):
        return _status(text, words, house, area, rooms, groups, content)
    if _HOW.match(text) or re.match(r"(?:welche\w*|was|wer|wen|wem|wo|wohin|woher)\b", text):
        return None
    if re.search(r"\b(?:ist|sind|steht|stehen|liegt|war|waren)\b", text) and re.search(r"\d", text) and "zu" not in words:
        return None  # "Im Büro sind es 20 Grad" tells how it is.
    return _order(text, words, house, area, rooms, unknown_places, groups, content)


# ----------------------------------------------------------------------------- orders
def _action(words: list[str], groups: set[str], value, unit) -> tuple[str | None, object]:
    word_set = set(words)
    if value is not None and unit == "prozent" and word_set & {"heller", "dunkler"}:
        return "brighter", value if "heller" in word_set else -value
    step = quick.BIG_STEP if word_set & {"viel", "deutlich", "wesentlich", "viel zu"} else quick.STEP
    if word_set & {"heller", "mehr"} and "licht" in " ".join(words) or "heller" in word_set:
        return "brighter", step
    if word_set & {"dunkler", "weniger"}:
        return "brighter", -step
    if "zu" in word_set and ("dunkel" in word_set):
        return "brighter", step
    if "zu" in word_set and ("hell" in word_set):
        return "brighter", -step
    if word_set & {"wärmer", "kälter", "kühler"}:
        amount = value if unit == "grad" and value is not None else 1.0
        return "warmer", amount if "wärmer" in word_set else -amount
    for mode in MODES:
        # "heizen" alone is the verb in "auf 20 Grad heizen"; as a mode it needs the heating named.
        if mode in word_set and (mode != "heizen" or ("climate" in groups and value is None)):
            return "mode", mode
    if value is not None:
        return "value", value
    if word_set & STOP:
        return "stop", None
    if word_set & DOWN:
        return "down", None
    if word_set & UP:
        return "up", None
    if word_set & CLOSE_WORDS:
        return "close", None
    if word_set & OFF:
        return "off", None
    if word_set & OPEN_WORDS:
        return "open", None
    if word_set & ON:
        return "on", None
    return None, None


def _order(text, words, house, area, rooms, unknown_places, groups, content) -> Understood | None:
    value, unit = _value(text)
    action, detail = _action(words, groups, value, unit)
    scene = re.search(r"\b(?:stimmung|lichtstimmung|szene)\s+([a-zäöüß]+)", text) or re.search(r"\b([a-zäöüß]{3,})modus\b", text)
    if scene:
        return _scene(house, area, rooms, scene.group(1))
    if action is None:
        return None
    if not groups:
        # The order itself says what is meant: "zu dunkel" is light, "ein Grad kälter" and "auf 21 Grad" the heating.
        if action == "brighter":
            groups = {"light"}
        elif action in {"warmer", "mode"} or (action == "value" and unit == "grad"):
            groups = {"climate"}
    floor = next((w for w in words if w in FLOOR_WORDS), None)
    if floor and not rooms:
        configured = house.aliases.floor(floor)
        if not configured:
            return Understood(question=f"Welche Räume gehören zu „{floor_name(floor)}“?", gap={"wants": "floor", "word": floor, "text": text},
                              reason=f"Stockwerk „{floor}“ ist nicht eingerichtet")
        rooms = [r for r in configured]
    if "lamellen" in words and action == "value":
        command = quick.QuickCommand("slat", rooms[0] if rooms else None, "im" if rooms else None, "slat", int(detail))
        entries, _ = quick.targets(house, area, command)
        if entries:
            return Understood(command=command, entries=entries, reason="Lamellen über Slots", confidence=0.85)
    device_groups = groups or None
    found, ambiguous = _devices(house, area, content, rooms, device_groups)
    awning = "markise" in words and not _about_light(words)
    if awning and not found and not ambiguous:
        # The names said nothing, so the kind of the block decides. A blind is never an awning.
        known = [e for e in house.catalog.entries(only_allowed=True) if house.catalog.is_awning(e) and (not rooms or e.room in rooms)]
        if not known:
            return Understood(question=f"Eine Markise finde ich {_where(rooms[0]) if rooms else 'in diesem Haus'} nicht. Ich habe nichts bewegt.",
                              reason="keine Markise im Haus")
        found, ambiguous = (known, []) if len(known) == 1 else ([], known)
    if ambiguous and {"beide", "beiden"} & set(words) and len(ambiguous) == 2 and len({e.group for e in ambiguous}) == 1:
        found, ambiguous = ambiguous, []  # "Beide Nachttischlampen an"
    if ambiguous:
        names = ", ".join(e.name for e in ambiguous[:4])
        planned = _for_devices(ambiguous[:1], action, detail, unit, rooms)
        return Understood(question=f"Welches Gerät ist gemeint: {names}?", choices=ambiguous,
                          command=planned.command if planned else None, reason="mehrere Geräte passen gleich gut")
    if unknown_places and not rooms and not found and (groups or content):
        place = unknown_places[0].capitalize()
        return Understood(question=f"Einen Raum „{place}“ kenne ich nicht. Welchen Raum meinen Sie?",
                          gap={"wants": "room", "text": re.sub(rf"\b(?:im|in der|in dem|auf der|auf dem)\s+{unknown_places[0]}\b", "{}", text, count=1)},
                          reason=f"unbekannter Raum „{place}“")
    if found:
        if words[0] in {"ich", "er", "sie", "wir", "ihr"}:
            return None  # "Ich Decke der Stufe aus" tells or was misheard; wishes ("ich möchte") are gone from the normal form.
        if (limits := _out_of_range(house, found[0], action, detail, unit, words)) is not None:
            if isinstance(limits, Understood):
                return limits
            detail, unit = limits, None
        return _for_devices(found, action, detail, unit, rooms)
    # Only a bare type word is no name. "Wandstrahler" names something ("Wand"), even though it ends in "Strahler".
    plain_types = {w for group in (groups or TYPE_WORDS) if group in TYPE_WORDS for w in TYPE_WORDS[group] | house.aliases.type_words(group)}
    leftover = [w for w in content if w not in plain_types]
    fits = any(_command_for(g, action, detail, unit, None) is not None for g in groups)
    if leftover and groups and fits:
        # A name was said that fits no device ("Gartenstrahler" spelt differently, "Nachttischlampe"). Falling back
        # to "the light of this room" would switch something nobody named.
        name = " ".join(leftover)
        if groups == {"light"} and (spot := re.search(r"\b((?:am|an der|beim|bei der|über dem|über der) )(\S+)", text)) and spot[2] == name:
            return Understood(question=f"Ein Licht {spot[1]}{name.capitalize()} finde ich nicht. Welches Licht meinen Sie?",
                              gap=_device_gap(text, leftover, groups), reason=f"kein Licht für „{name}“")
        return Understood(question=_unknown(f"Jalousie {name.capitalize()}" if name in _SIDES and groups == {"shading"} else name.capitalize()),
                          gap=_device_gap(text, leftover, groups), reason=f"kein Gerät für „{name}“")
    if not groups and action == "value" and unit != "grad" and rooms:
        # "Küche auf 25 Prozent": the light or the blinds? Only one of them in that room settles it.
        present = {e.group for e in house.catalog.entries(only_allowed=True) if e.room in rooms} & {"light", "shading"}
        if unit is None and 15 <= detail <= 28 and any(e.type == "IRoomControllerV2" and e.room in rooms for e in house.catalog.entries(only_allowed=True)):
            # "Bad auf 23" is far more often the heating than the light, but not surely.
            return Understood(question=f"Meinen Sie die Heizung oder das Licht {_where(rooms[0])}?", gap={"wants": "kind", "text": "{} " + text},
                              reason="Heizung oder Licht offen")
        if len(present) == 1:
            groups = present
        elif present:
            return Understood(question=f"Meinen Sie das Licht oder die Beschattung {_where(rooms[0])}?", gap={"wants": "kind", "text": "{} " + text},
                              reason="Licht oder Beschattung offen")
    if not groups:
        if len(content) == 1 and (action in {"on", "off"} and any(w in VERBS for w in words) and words[-1] in ON | OFF
                                  or action in {"on", "off", "open", "close"} and not rooms and _TECHNICAL.fullmatch(content[0])):
            name = content[0].capitalize()
            return Understood(question=_unknown(name),
                              gap=_device_gap(text, content, groups), reason=f"kein Gerät „{name}“")
        if content or not ({"alles"} & set(words)):
            return None
        groups = {"light"}  # "Alles aus": every light of this area
    group = "light" if "light" in groups else "climate" if "climate" in groups and unit == "grad" else sorted(groups)[0]
    return _for_group(house, area, group, action, detail, unit, rooms, words)


# "Klimaanlage aus", "Scheunentor zu": surely a device, so a missing one is named as missing.
_TECHNICAL = re.compile(r"(?!stereo|musik|hifi)\w{3,}(?:anlage|tor|tür|gerät|maschine|pumpe|steckdose|schloss|ventilator|trockner|brunnen)")
_SIDES = {"nord", "süd", "ost", "west"}
_VALUE_BLOCKS = ("Slider", "ValueSelector", "UpDownAnalog")


def _out_of_range(house, entry, action, detail, unit, words) -> "Understood | float | None":
    """ "Lüftung auf 10" where the block knows 0 to 3: the range as a question, never a silent 3. "Maximum" is its highest value."""
    if entry.type not in _VALUE_BLOCKS or action != "value":
        return None
    limits = house.catalog.limits(entry, house.miniserver.state)
    if limits is None:
        return None
    low, high = limits
    if "minimum" in words:
        return low
    if {"maximum", "voll", "volle", "pulle"} & set(words):
        return high
    if low <= detail <= high and unit != "prozent" or unit == "prozent" and (low, high) == (0.0, 100.0):
        return None
    return Understood(question=f"{entry.name} geht nur von {low:g} bis {high:g}. Welcher Wert soll es sein?".replace(".5", ",5"),
                      gap={"wants": "percent", "text": f"{entry.name.lower()} auf {{}}"}, reason="Wert außerhalb des Bereichs")


def floor_name(word: str) -> str:
    """ "oben", "Erdgeschoss", "EG"."""
    return word if word in {"oben", "unten"} else word.upper() if len(word) == 2 else word.capitalize()


# Words that stand for something said before, or only hold a sentence together: never the name of a device.
_NO_NAMES = frozenset(
    "ich du er sie es wir ihr mich dich ihn uns euch mir dir ihm ihnen sich mein meine meinen dein deine ihre ihren sein seine unser unsere "
    "der die das den dem des ein eine einen einem einer dieser diese dieses diesen diesem jener jene welche welcher welches was wer etwas "
    "alle alles beide beides beiden davon damit dort da hier und oder aber denn dass ob wenn falls weil als wie so zu für mit ohne von vom bei "
    "beim nach vor über unter seit bis um im in ins an am auf aus ab ist sind war waren hat haben wird werden bin sehr ganz nur auch schon noch "
    "wieder immer nie mehr dann jetzt gleich".split())


def no_name(understood: Understood, said: str) -> bool:
    """ "Kein", "Zieht", "Brauche": a word the recognition wrote small is no device to ask for. That sentence is for Gemini.

    said is the sentence as it was heard. One without any capital inside tells nothing.
    """
    if not (asked := re.match(r"kein Gerät für „(.+)“", understood.reason or "")) or understood.choices:
        return False
    first, *others = re.findall(r"[A-Za-zÄÖÜäöüß-]+", said)
    if not any(w[0].isupper() for w in others):
        return False
    capitals = {w.lower() for w in others if w[0].isupper()} | ({first.lower()} - _SMALL_FIRST)
    return not any(word in capital for word in asked[1].split() for capital in capitals)


_SMALL_FIRST = frozenset("kein keine keinen keiner es ich wir du er sie man das die der den mach schalt stell fahr dreh lass bitte im in auf hier da jetzt".split())


def _unknown(name: str) -> str:
    """The question for a word that fits no device. A pronoun or a little word is no name to repeat."""
    if set(name.lower().split()) & _NO_NAMES:
        return "Was genau meinen Sie?"
    if " " in name and not name.lower().startswith("jalousie "):
        return "Dazu finde ich kein Gerät. Ich habe nichts geschaltet."  # Half a sentence is no name to repeat, and no answer could fill it.
    return f"Ein Gerät „{name}“ finde ich nicht. Welches Gerät meinen Sie?"


def _device_gap(text: str, name: list[str], groups: set[str]) -> dict | None:
    if len(name) != 1 or text.count(name[0]) != 1:
        return None
    noun = {"light": "licht", "shading": "rollo", "climate": "heizung"}.get(next(iter(groups), "light"), "") if len(groups) < 2 else ""
    return {"wants": "device", "text": re.sub(rf"(?:\b(?:das|die|den|der|dem) )?\S*\b{re.escape(name[0])}\b", "{}", text), "noun": noun}


def _where(room: str) -> str:
    from .saying import room_phrase

    return room_phrase(room)


def _command_for(group: str, action: str, detail, unit, room: str | None, scope: str | None = None) -> quick.QuickCommand | None:
    prep = "im" if room else None
    if group == "light":
        if action in {"on", "off"}:
            return quick.QuickCommand(action, room, prep, "light", scope=scope)
        if action == "value" and unit != "grad":
            return quick.QuickCommand("dim", room, prep, "dim", int(detail))
        if action == "brighter":
            return quick.QuickCommand("rel", room, prep, "dim", int(detail))
    if group == "shading":
        if action in {"up", "open"}:
            return quick.QuickCommand("up", room, prep, "shade", scope=scope)
        if action in {"down", "close"}:
            return quick.QuickCommand("down", room, prep, "shade", scope=scope)
        if action == "stop":
            return quick.QuickCommand("stop", room, prep, "shade")
        if action == "value" and unit != "grad":
            return quick.QuickCommand("position", room, prep, "shade", int(detail))
    if group == "climate":
        if action == "value" and unit in (None, "grad"):
            return quick.QuickCommand("temperature", room, prep, "climate", value=float(detail))
        if action == "warmer":
            return quick.QuickCommand("warmer", room, prep, "climate", value=float(detail))
        if action == "mode":
            return quick.QuickCommand("mode", room, prep, "climate", MODES[detail], scene=detail)
    if group == "window":
        if action in {"open", "up", "on"}:
            return quick.QuickCommand("open", room, prep, "window")
        if action in {"close", "down", "off"}:
            return quick.QuickCommand("close", room, prep, "window")
        if action == "stop":
            return quick.QuickCommand("stop", room, prep, "window")
        if action == "value":
            return quick.QuickCommand("position", room, prep, "window", int(detail))
    if group == "gate":
        if action in {"open", "up", "on"}:
            return quick.QuickCommand("open", room, prep, "gate")
        if action in {"close", "down", "off"}:
            return quick.QuickCommand("close", room, prep, "gate")
        if action == "stop":
            return quick.QuickCommand("stop", room, prep, "gate")
    return None


def _for_group(house, area, group, action, detail, unit, rooms, words) -> Understood | None:
    scope = "house" if {"überall"} & set(words) or "ganzen haus" in " ".join(words) else None
    if group == "light" and {"alle", "alles", "sämtliche"} & set(words) and not scope:
        scope = "all"
    if len(rooms) > 1:
        return None  # several rooms are split into one order per room by the caller
    room = rooms[0] if rooms else None
    command = _command_for(group, action, detail, unit, room, scope)
    if command is None:
        return None
    if command.kind == "climate" and action == "warmer":
        return Understood(command=command, reason="Heizung relativ", confidence=0.8)
    entries, _ = quick.targets(house, area, command)
    if not entries:
        from .saying import room_phrase

        where = f" {room_phrase(room)}" if room else ""
        return Understood(question=f"Dafür finde ich{where} kein freigegebenes Gerät. Was soll ich schalten?",
                          reason="kein passendes Gerät")
    return Understood(command=command, entries=entries, reason=f"{group} über Slots", confidence=0.85)


def _for_devices(found, action, detail, unit, rooms) -> Understood | None:
    entry = found[0]
    room = rooms[0] if rooms else None
    prep = "im" if room else None
    if entry.type in _VALUE_BLOCKS and action == "off":
        return Understood(command=quick.QuickCommand("set", room, prep, "named", value=0.0, device=entry.name), entries=found, reason="Wertbaustein auf null", confidence=0.9)
    if entry.type in _VALUE_BLOCKS and action == "value":
        return Understood(command=quick.QuickCommand("set", room, prep, "named", value=detail, device=entry.name),
                          entries=found, reason="Wertbaustein über Namen", confidence=0.9)
    group = entry.group if entry.group in TYPE_WORDS else "light" if entry.group in {"other", "custom"} else entry.group
    if entry.type == "Jalousie" and action == "value" and unit == "prozent" and "lamellen" in entry.name.lower():
        group = "shading"
    command = _command_for(group, action, detail, unit, room)
    if command is None:
        return None
    if command.kind == "light":
        command = quick.QuickCommand(command.action, room, prep, "named", device=entry.name)
    elif command.kind == "dim" and command.action == "dim":
        command = quick.QuickCommand("dim", room, prep, "named", value=command.value, device=entry.name)
    return Understood(command=command, entries=found, reason="Gerät über Namen", confidence=0.9)


def _scene(house, area, rooms, name: str) -> Understood | None:
    command = quick.QuickCommand("scene", rooms[0] if rooms else None, "im" if rooms else None, "mood", scene=name)
    entries, _ = quick.targets(house, area, command)
    if entries:
        return Understood(command=command, entries=entries, reason="Stimmung über Slots", confidence=0.9)
    available = []
    for entry in house.catalog.entries(only_allowed=True):
        if entry.type == "LightControllerV2" and (not rooms and entry.room in area.rooms or entry.room in rooms):
            available += [str(m.get("name")) for m in house.catalog.moods(entry.uuid, house.miniserver.state)
                          if m.get("name") and m.get("id") != 778]
    hint = f" Verfügbar sind: {', '.join(dict.fromkeys(available))}." if available else ""
    return Understood(question=f"Die Stimmung „{name.capitalize()}“ kenne ich hier nicht.{hint} Welche soll es sein?",
                      gap={"wants": "scene", "text": "stimmung {}" + (f" {_where(rooms[0])}" if rooms else ""), "names": [n.casefold() for n in available]},
                      reason=f"Stimmung „{name}“ nicht gefunden")


# ----------------------------------------------------------------------------- status
def _status(text, words, house, area, rooms, groups, content) -> Understood | None:
    word_set = set(words)
    template = re.match(r"^(?:wie warm|wie kalt|welche temperatur|wie ist die temperatur|wie viel grad|wieviel grad|wie hell|"
                        r"wie dunkel|auf wie viel grad|auf wieviel grad|auf welcher stufe|auf welche stufe|welche fenster|"
                        r"welches fenster|wie weit)\b", text)
    if not template and not (word_set & STATE_WORDS) and not (word_set & {"läuft", "laufen", "brennt", "brennen", "leuchtet"}):
        return None
    room = rooms[0] if rooms else None
    prep = "im" if room else None
    # A named device first: "Ist das Dachfenster offen", "Auf welcher Stufe läuft die Lüftung".
    found, ambiguous = _devices(house, area, content, rooms, None, with_sensors=True)
    if ambiguous and not groups:
        return Understood(question="Welches Gerät ist gemeint: " + ", ".join(e.name for e in ambiguous[:4]) + "?",
                          choices=ambiguous, reason="mehrere Geräte passen")
    if found and content:
        entry = found[0]
        if not groups or entry.group in groups or entry.group in {"sensor", "other", "custom"}:
            return Understood(command=quick.QuickCommand("read", None, None, "read_device", device=entry.name),
                              reason="Zustand eines Geräts", confidence=0.9)
    if re.search(r"\b(?:warm|kalt|temperatur|grad)\b", text) and not word_set & {"heizung"} or "warm genug" in text:
        if re.search(r"\b(?:draußen|draussen|außen|aussen)\b", text):
            return Understood(command=quick.QuickCommand("temp", None, None, "temp", device="outside"), reason="Außentemperatur")
        if not rooms and content:
            return None  # "wie warm ist es in Rom": a place Jarvis does not know is not a room of the house
        return Understood(command=quick.QuickCommand("temp", room, prep, "temp"), reason="Raumtemperatur", confidence=0.9)
    if "climate" in groups:
        topic = "target" if re.search(r"\bgrad\b", text) else "climate"
        return Understood(command=quick.QuickCommand("read", room, prep, "status", device=topic), reason="Heizung", confidence=0.85)
    if ("window" in groups or re.search(r"\bfenster\b", text)) and word_set & {"offen", "auf", "zu", "geschlossen", "gekippt"}:
        scope = None if room else "house"
        return Understood(command=quick.QuickCommand("read", room, prep, "status", device="window", scope=scope),
                          reason="Fenster", confidence=0.85)
    if "gate" in groups:
        return Understood(command=quick.QuickCommand("read", None, None, "status", device="gate", scene=" ".join(content)),
                          reason="Tor", confidence=0.85)
    if "shading" in groups:
        return Understood(command=quick.QuickCommand("read", room, prep, "status", device="shade"), reason="Beschattung",
                          confidence=0.85)
    if "light" in groups or re.search(r"\b(?:hell|dunkel|brennt|brennen|leuchtet)\b", text):
        if not rooms and content and not word_set & {"irgendwo", "überall", "noch"}:
            return None
        scope = "house" if not room and word_set & {"irgendwo", "überall", "alle"} else None
        return Understood(command=quick.QuickCommand("read", room, prep, "status", device="light", scope=scope),
                          reason="Licht", confidence=0.85)
    return None
