"""The spoken confirmation of what Jarvis just did, in whole sentences.

Built from the actions that were really sent, never from the model's wording. While a device has not
reported its new state, the sentence describes the action ("Ich schalte das Licht im Esszimmer ein")
and never claims the result ("Das Licht ist an").
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Any, Iterable

from .. import persona

if TYPE_CHECKING:
    from ..loxone.catalog import Entry
    from .phrases import PhraseBook

# The lead before the action. Short, varied, in the manner of a butler.
LEADS = {
    "de": ["Sehr wohl{, anrede}.", "Gern{, anrede}.", "Selbstverständlich{, anrede}.", "Wie Sie wünschen{, anrede}.",
           "Natürlich{, anrede}.", "Sofort{, anrede}."],
    "en": ["Very good{, anrede}.", "Certainly{, anrede}.", "Of course{, anrede}.", "Right away{, anrede}."],
}

# Friday's: quick and easy-going, no bow.
FRIDAY_LEADS = {
    "de": ["Alles klar{, anrede}.", "Geht klar{, anrede}.", "Mach ich{, anrede}.", "Bin dran{, anrede}.",
           "Schon dabei{, anrede}.", "Verstanden{, anrede}."],
    "en": ["Got it{, anrede}.", "Sure thing{, anrede}.", "On it{, anrede}.", "You got it{, anrede}."],
}


def leads(lang: str) -> list[str]:
    return (FRIDAY_LEADS if persona.is_friday() else LEADS)["en" if lang == "en" else "de"]


def lead() -> str:
    """The plain word that an order was taken, without a name."""
    return persona.voiced("Sehr wohl.")


# Grammatical gender of the nouns device names usually end in. The last known noun of a name decides.
_GENDER = {
    "licht": "n", "lichter": "p", "lampe": "f", "lampen": "p", "leuchte": "f", "leuchten": "p", "beleuchtung": "f",
    "strahler": "m", "spot": "m", "spots": "p", "streifen": "m", "stripe": "m", "kronleuchter": "m", "pendel": "n",
    "steckdose": "f", "steckdosen": "p", "fernseher": "m", "rollo": "n", "rollos": "p", "rollladen": "m",
    "rolladen": "m", "jalousie": "f", "jalousien": "p", "raffstore": "m", "raffstores": "p", "markise": "f",
    "beschattung": "f", "fenster": "n", "dachfenster": "n", "tor": "n", "garagentor": "n", "heizung": "f",
    "lüftung": "f", "tür": "f", "haustür": "f", "alarmanlage": "f", "temperatur": "f", "außentemperatur": "f", "verbrauch": "m",
    "hausverbrauch": "m", "maschine": "f", "trockner": "m", "präsenz": "f", "bewegungsmelder": "m", "türen": "p", "ventilator": "m", "wallbox": "f", "pumpe": "f", "brunnen": "m", "sauna": "f",
}
_MODES = {"0": "Automatik", "1": "Heizen", "2": "Kühlen", "3": "Manuell"}
_ACCUSATIVE = {"m": "den", "f": "die", "n": "das", "p": "die"}
_NOMINATIVE = {"m": "der", "f": "die", "n": "das", "p": "die"}
_GENERIC_LIGHT = {"licht", "lichter", "beleuchtung", "lampe", "lampen", "leuchte", "leuchten", "hauptlicht",
                  "lichtsteuerung", "steuerung", "lichtbaustein", "lichtkreis", "lichtkreise"}
_LIGHT_WORDS = {"licht", "lichter", "lampe", "lampen", "leuchte", "leuchten", "beleuchtung", "strahler", "spot", "spots"}
# A Loxone name like "M34" or "L3" tells a listener nothing.
_CODE = re.compile(r"^(?:[A-Za-zÄÖÜ]{0,3}[-_ ]?\d+[a-z]?|[A-Z]{1,3})$")
_FEMININE_ROOMS = ("küche", "garage", "diele", "halle", "werkstatt", "sauna", "speisekammer", "waschküche", "galerie",
                   "bibliothek", "einfahrt", "lounge", "stube")
_ON_ROOMS = {"terrasse": "auf der", "dachterrasse": "auf der", "balkon": "auf dem", "dachboden": "auf dem",
             "speicher": "auf dem", "empore": "auf der"}


def room_phrase(room: str | None, lang: str = "de") -> str:
    """ "im Wohnzimmer", "in der Küche", "auf der Terrasse"."""
    if not room:
        return ""
    if lang == "en":
        return f"in the {room}"
    key = room.casefold().split()[-1]
    for ending, prep in _ON_ROOMS.items():
        if key.endswith(ending):
            return f"{prep} {room}"
    if key.endswith(_FEMININE_ROOMS):
        return f"in der {room}"
    return f"im {room}"


def _head(name: str) -> tuple[str, str] | None:
    """The noun that decides the article: the last known one, also at the end of a compound ("Stehlampe")."""
    words = re.findall(r"[a-zäöüß]+", name.casefold())
    for word in reversed(words):
        for noun in sorted(_GENDER, key=len, reverse=True):
            if word == noun or (len(word) > len(noun) + 2 and word.endswith(noun)):
                return noun, _GENDER[noun]
    return None


def _gender(name: str) -> str | None:
    head = _head(name)
    return head[1] if head else None


def _meaningful(entry: "Entry") -> str:
    """The device name without its room and without a code like "M34"."""
    name = entry.name.strip()
    if _CODE.fullmatch(name):
        return ""
    if entry.room:
        stripped = re.sub(rf"\b{re.escape(entry.room)}\b", "", name, flags=re.IGNORECASE).strip(" -–")
        name = stripped
    return re.sub(r"\s+", " ", name).strip()


def thing(entry: "Entry", case: str = "acc") -> str:
    """ "das Licht", "die Stehlampe", "das Licht Fernseher", "den Strahler Terrasse"."""
    articles = _ACCUSATIVE if case == "acc" else _NOMINATIVE
    name = _meaningful(entry)
    group = getattr(entry, "group", "")
    words = set(re.findall(r"[a-zäöüß]+", name.casefold()))
    if group == "light":
        if not name or words <= _GENERIC_LIGHT:
            return f"{articles['n']} Licht"
        head = _head(name)
        if head and head[0] in _LIGHT_WORDS | {"streifen", "stripe", "kronleuchter", "pendel", "steckdose", "steckdosen"}:
            return f"{articles[head[1]]} {name}"
        # A circuit called after what it lights ("Fernseher", "Esstisch"): the light at that place.
        return f"{articles['n']} Licht {name}"
    if group == "shading":
        if not name:
            return f"{articles['f']} Beschattung"
        return f"{articles[_gender(name) or 'f']} {name}"
    if group == "climate":
        return f"{articles['f']} Heizung"
    if not name:
        return f"{articles['n']} Gerät"
    gender = _gender(name)
    return f"{articles[gender]} {name}" if gender else name


def _plural(entry: "Entry") -> bool:
    return _gender(_meaningful(entry) or entry.name) == "p"


def _number(value: Any) -> str:
    try:
        return f"{float(value):g}".replace(".", ",")
    except (TypeError, ValueError):
        return str(value or "")


def clause(entry: "Entry", action: str, value: Any, place: str, lang: str = "de") -> str | None:
    """One action as a phrase without lead, e.g. "Ich schalte das Licht im Esszimmer ein"."""
    if lang == "en":
        return _clause_en(entry, action, value, place)
    where = f" {place}" if place else ""
    acc, nom = thing(entry, "acc"), thing(entry, "nom")
    nom = nom[:1].upper() + nom[1:]
    moves = "fahren" if _plural(entry) else "fährt"
    if action in ("up", "down") and "markise" in entry.name.casefold():
        return f"{nom}{where} {moves} {'ein' if action == 'up' else 'aus'}"
    if action == "on":
        return f"Ich schalte {acc}{where} ein"
    if action == "off":
        return f"Ich schalte {acc}{where} aus"
    if action == "dim":
        return f"Ich dimme {acc}{where} auf {_number(value)} Prozent"
    if action == "scene":
        return f"Ich aktiviere die Stimmung {value}{where}"
    if action == "color":
        return f"Ich ändere die Lichtfarbe{where}"
    if action == "white":
        return f"Ich stelle {acc}{where} auf {_number(value)} Kelvin"
    if action in ("up", "open") and getattr(entry, "group", "") in ("shading", "window", "gate"):
        return f"{nom}{where} {moves} {'hoch' if action == 'up' else 'auf'}"
    if action in ("down", "close") and getattr(entry, "group", "") in ("shading", "window", "gate"):
        return f"{nom}{where} {moves} {'herunter' if action == 'down' else 'zu'}"
    if action == "stop":
        return f"Ich halte {acc}{where} an"
    if action == "position":
        return f"{nom}{where} {moves} auf {_number(value)} Prozent"
    if action == "slat":
        return f"Ich stelle die Lamellen{where} auf {_number(value)} Prozent"
    if action == "shade":
        return f"Ich beschatte{where}"
    if action == "temperature":
        return f"Ich stelle die Heizung{where} auf {_number(value)} Grad"
    if action == "mode":
        mode = _MODES.get(_number(value))
        return f"Ich stelle die Heizung{where} auf {mode}" if mode else f"Ich stelle die Heizung{where} um"
    if action in ("press", "bound"):
        return f"Ich löse {_meaningful(entry) or entry.name}{where} aus"
    if action in ("arm", "disarm"):
        return f"Ich schalte die Alarmanlage {'scharf' if action == 'arm' else 'unscharf'}"
    if action in ("set", "select", "limit"):
        return f"Ich stelle {acc}{where} auf {_number(value)}" if value not in (None, "") else f"Ich stelle {acc}{where} um"
    return None


def _clause_en(entry: "Entry", action: str, value: Any, place: str) -> str | None:
    name = _meaningful(entry) or {"light": "the lights", "shading": "the blinds", "climate": "the heating"}.get(
        getattr(entry, "group", ""), "the device")
    where = f" {place}" if place else ""
    table = {
        "on": f"Turning {name}{where} on", "off": f"Turning {name}{where} off",
        "dim": f"Dimming {name}{where} to {_number(value)} percent", "scene": f"Setting the {value} mood{where}",
        "up": f"Raising {name}{where}", "down": f"Lowering {name}{where}", "stop": f"Stopping {name}{where}",
        "position": f"Moving {name}{where} to {_number(value)} percent",
        "temperature": f"Setting the heating{where} to {_number(value)} degrees",
    }
    return table.get(action)


def _aggregate(actions: list[tuple["Entry", str, Any]], house_wide: bool, lang: str) -> str | None:
    """Several lights or blinds with the same order: one sentence for all of them."""
    if (len(actions) < 2 and not house_wide) or lang != "de":
        return None
    groups = {getattr(e, "group", "") for e, _, _ in actions}
    kinds = {(a, str(v)) for _, a, v in actions}
    if len(groups) != 1 or len(kinds) != 1:
        return None
    group, (action, value) = groups.pop(), kinds.pop()
    rooms = {e.room for e, _, _ in actions if e.room}
    if not house_wide and len(actions) <= 3 and len(rooms) <= 1 and group == "light" and action in ("on", "off", "dim"):
        # Two or three named circuits in one room: name them, leave out codes like "M34".
        named = list(dict.fromkeys(thing(e) for e, _, _ in actions if _meaningful(e)))
        if named and named != ["das Licht"]:
            things = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " und " + named[-1]
            verb = {"on": "ein", "off": "aus"}.get(action)
            return f"Ich schalte {things} {verb}" if verb else f"Ich dimme {things} auf {_number(value)} Prozent"
    # "Alle außer im Flur" is not the whole house: only what was asked for as a whole is called that.
    names = [room_phrase(r) for r in dict.fromkeys(e.room for e, _, _ in actions if e.room)]
    where = (" im ganzen Haus" if house_wide else "" if not names else f" in {len(names)} Räumen" if len(names) > 3
             else " " + " und ".join(filter(None, [", ".join(names[:-1]), names[-1]])))
    if group == "light" and action in ("on", "off"):
        return f"Ich schalte das Licht{where} {'ein' if action == 'on' else 'aus'}"
    if group == "light" and action == "dim":
        return f"Ich dimme das Licht{where} auf {_number(value)} Prozent"
    if group == "climate" and action == "temperature":
        return f"Ich stelle die Heizung{where} auf {_number(value)} Grad"
    if group == "shading" and action in ("up", "down"):
        return f"Die Rollos{where} fahren {'hoch' if action == 'up' else 'herunter'}"
    if group == "shading" and action == "position":
        return f"Die Rollos{where} fahren auf {_number(value)} Prozent"
    return None


def confirmation(actions: Iterable[tuple["Entry", str, Any]], *, lang: str, anrede: str | None, book: "PhraseBook | None" = None,
                 style: str = "satz", local_rooms: Iterable[str] = (), named_room: bool = False,
                 house_wide: bool = False) -> str:
    """What was done, in the manner of whoever is at work. Repeated actions count once."""
    from .phrases import fill

    seen: set[tuple[str, str, str]] = set()
    unique: list[tuple["Entry", str, Any]] = []
    for entry, action, value in actions:
        key = (entry.uuid, action, str(value))
        if key not in seen:
            seen.add(key)
            unique.append((entry, action, value))
    key = "en" if lang == "en" else "de"
    lead_template = random.choice(leads(key))
    if style == "kurz" or not unique:
        return fill(lead_template, anrede=anrede)
    local = {r.casefold() for r in local_rooms}
    sentence = _aggregate(unique, house_wide, key)
    if sentence is None:
        parts = []
        for entry, action, value in unique[:3]:
            show = named_room or (entry.room and entry.room.casefold() not in local)
            part = clause(entry, action, value, room_phrase(entry.room, key) if show else "", key)
            if part and part not in parts:
                parts.append(part)
        if not parts:
            return fill(lead_template, anrede=anrede)
        if len(unique) > 3:
            parts.append("ich kümmere mich um den Rest" if key == "de" else "and the rest")
        rest = [_lower_first(part) for part in parts[1:]]
        joined = parts[0] if not rest else ", ".join([parts[0], *rest[:-1]]) + (" und " if key == "de" else " and ") + rest[-1]
        sentence = joined
    if random.random() < 0.5:
        return f"{fill(lead_template, anrede=anrede)} {sentence}."
    tail = f", {anrede}" if anrede else ""
    return f"{sentence}{tail}."


def _lower_first(text: str) -> str:
    """The second half of a joined sentence: articles and "Ich" are lowered, nouns keep their capital."""
    first = text.split(" ", 1)[0]
    if first in {"Die", "Der", "Das", "Den", "Ich"} or (first[:1].isupper() and first.endswith("ing")):
        return text[:1].lower() + text[1:]
    return text
