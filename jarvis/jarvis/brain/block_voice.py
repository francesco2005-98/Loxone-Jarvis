"""Resolve a spoken device name and action against the actual installation."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from ..loxone.catalog import ACTIONS, Entry

from .when import word_number

# Explicit action names for less frequent functions. Catalog.commands validates parameters.
WORDS = {
    "einschalten": "on", "ausschalten": "off", "drücken": "press", "öffnen": "open",
    "schließen": "close", "hochfahren": "up", "herunterfahren": "down", "anhalten": "stop",
    "beschatten": "shade", "position": "position", "lamellen": "slat", "dimmen": "dim",
    "farbton": "color", "weißtemperatur": "white", "szene": "scene", "solltemperatur": "temperature",
    "betriebsart": "mode", "scharf": "arm", "unscharf": "disarm", "quittieren": "quit",
    "auswählen": "select", "wert": "set", "ladeleistung": "limit", "automatik": "automatic", "filtern": "filter",
    "heizen": "heat", "kühlen": "cool", "lauter": "louder", "leiser": "quieter",
    "wiedergabe": "play", "umwälzen": "circulate", "rückspülen": "backwash",
}
_PATTERNS = [
    (r"(?:drücke?|betätige|taste) (.+)", "press"),
    (r"(?:starte|aktiviere) (.+)", "on"), (r"(?:stoppe|beende|deaktiviere) (.+)", "stop"),
    (r"(?:öffne) (.+)", "open"), (r"(?:schließe|schliesse) (.+)", "close"),
    (r"(?:schalte |schalt |mach |mache )?(.+) (aus|an|ein)", "switch"),
    (r"(?:stell|stelle|setz|setze|schalte|schalt|regel|regle) (.+?) auf (.+)", "set"),
    (r"(?:wähle|waehle) (.+?) (?:bei|am) (.+)", "choose"),
    (r"(.+) (hoch|runter|anhalten|beschatten|filtern|umwälzen|rückspülen)", "suffix"),
]


@dataclass
class Request:
    actions: list[tuple[Entry, str, object, object]]
    group: bool = False


@dataclass(frozen=True)
class RoomAction:
    name: str
    device_type: str
    operation: str
    value: object
    value2: object

    def in_room(self, catalog, room: str) -> Request:
        return Request([(e, self.operation, self.value, self.value2)
                        for e in catalog.by_speech_name.get(self.name.casefold(), [])
                        if e.type == self.device_type and (e.room or "").casefold() == room.casefold()])


FAMILIES = {
    "rollos": {"Jalousie"}, "jalousien": {"Jalousie"}, "fenster": {"Window"},
    "wallboxen": {"CarCharger"}, "bewässerungen": {"Irrigation"}, "lüftungen": {"Ventilation"},
}
GROUP = re.compile(r"(?:(?:schalte|schalt|mach|stelle|stell|fahr|fahre|öffne|schließe) )?"
                   r"(?:alle|sämtliche) (\w+)(?: (im ganzen haus|im haus|überall|im [\w -]+?|in der [\w -]+?))?"
                   r" (an|ein|aus|hoch|runter|auf|zu|auf automatik|anhalten)")


@lru_cache(maxsize=256)
def _wording(text):
    spoken = " ".join(text.casefold().strip(" .!?").split())
    spoken = re.sub(r"^(?:(?:hey|hallo|ok|okay) )?(?:jarvis|javis|jarwis|friday)\b[ ,.!]*", "", spoken)
    if re.search(r"\b(nicht|kein\w*|außer|ausser|statt|wenn|falls|niemals|später|morgen)\b", spoken):
        return None
    plain = re.sub(r"^(?:kannst du|könntest du|würdest du) ", "", spoken)
    plain = re.sub(r"\b(?:bitte|mal)\b", "", plain)
    plain = " ".join(plain.split())
    return spoken, plain


def resolve(catalog, area, text):
    wording = _wording(text)
    if wording is None:
        return None
    spoken, plain = wording
    grouped = GROUP.fullmatch(plain)
    if grouped and grouped[1] in FAMILIES:
        family, place, verb = grouped.groups()
        op = {"an": "on", "ein": "on", "aus": "off", "hoch": "up", "runter": "down",
              "auf": "open", "zu": "close", "auf automatik": "automatic", "anhalten": "stop"}[verb]
        if family in {"rollos", "jalousien"}:
            op = {"open": "up", "close": "down"}.get(op, op)
        rooms = None if place in {"überall", "im ganzen haus", "im haus"} else (
            {re.sub(r"^(?:im|in der) ", "", place)} if place else {r.casefold() for r in area.rooms})
        entries = [e for e in catalog.entries(only_allowed=True) if e.type in FAMILIES[family]
                   and (rooms is None or (e.room or "").casefold() in rooms) and op in ACTIONS.get(e.type, ())]
        return Request([(e, op, None, None) for e in entries if not catalog.is_awning(e)], group=True)
    phrase = spoken if spoken in catalog.by_phrase else plain
    bound = catalog.by_phrase.get(phrase)
    if bound:
        local = [e for e in bound if e.room in area.rooms]
        return Request([(e, "bound", phrase, e.voice_commands[phrase]) for e in local or bound])
    qualified = re.fullmatch(r"(.+) (?:im|in der|in dem) (.+)", plain)
    if qualified and qualified[1] in catalog.by_phrase:
        phrase, room = qualified.groups()
        return Request([(e, "bound", phrase, e.voice_commands[phrase]) for e in catalog.by_phrase[phrase]
                        if (e.room or "").casefold() == room])
    explicit = re.fullmatch(r"(?:gerät|baustein) (.+?) aktion ([\w-]+)(?: (.+))?", plain)
    value = value2 = None
    reading = re.fullmatch(r"(?:status von|was meldet|was zeigt|welchen wert hat) (.+)", plain)
    if reading:
        device, action = reading[1], "read"
    elif explicit:
        device, action, value = explicit.groups()
        action = WORDS.get(action, action)
        if value and " mit helligkeit " in value:
            value, value2 = value.split(" mit helligkeit ", 1)
    else:
        for pattern, action in _PATTERNS:
            match = re.fullmatch(pattern, plain)
            if match:
                break
        else:
            tail = re.fullmatch(r"(.+) (einschalten|anschalten|ausschalten|abschalten|starten|stoppen|drücken)", plain)
            if not tail:
                return None
            match = tail
            action = {"einschalten": "on", "anschalten": "on", "ausschalten": "off", "abschalten": "off",
                      "starten": "on", "stoppen": "stop", "drücken": "press"}[tail[2]]
        device = match[1]
        if action == "switch":
            action = "off" if match[2] == "aus" else "on"
        elif action == "set":
            value = match[2]
        elif action == "choose":
            value, device, action = device, match[2], "select"
        elif action == "suffix":
            action = {"hoch": "up", "runter": "down"}.get(match[2], WORDS.get(match[2]))
    device = re.sub(r"^(?:den|die|der|das|dem) ", "", device)
    match = None if device in catalog.by_speech_name else re.fullmatch(r"(.+?) (?:im|in der|in dem) (.+)", device)
    room = match[2] if match else None
    if match:
        device = match[1]
    matches = catalog.by_speech_name.get(device, [])
    if room:
        matches = [e for e in matches if (e.room or "").casefold() == room]
    else:
        local = [e for e in matches if e.room in area.rooms]
        matches = local or matches
    if reading and (matches or room or plain.startswith("status von")):
        return Request([(entry, "read", None, None) for entry in matches])
    if not explicit and not any(e.group in ("custom", "other") for e in matches):
        return None
    actions = []
    for entry in matches:
        op = action
        supported = ACTIONS.get(entry.type, ())
        arg = value
        if not explicit:
            if op == "stop" and "stop" not in supported:
                op = "off"
            if op == "set" and arg == "automatik" and "automatic" in supported:
                op, arg = "automatic", None
            elif op == "set" and arg in {"heizen", "kühlen"} and WORDS[arg] in supported:
                op, arg = WORDS[arg], None
            elif op == "set" and "limit" in supported and re.search(r" (?:kilowatt|kw)$", arg):
                op, arg = "limit", arg.rsplit(" ", 1)[0].replace(",", ".")
            elif op == "set" and "select" in supported:
                op = "select"
        if op in supported:
            if op in ("set", "dim", "position", "slat", "temperature", "mode", "color", "white"):
                number = re.sub(r"\s*(?:prozent|%|grad|kelvin)$", "", str(arg or ""))
                arg = number.replace(",", ".") if re.fullmatch(r"-?\d+(?:[.,]\d+)?", number) else word_number(number)
            actions.append((entry, "set_exact" if op == "set" else op, arg, value2))
    if actions or explicit or matches:
        return Request(actions)
    return None
