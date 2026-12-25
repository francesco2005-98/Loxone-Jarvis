"""The allowlist: which Loxone controls Jarvis may switch, under which names.

Gemini only ever sees short ids like L3 and the speech names. UUIDs stay
server-side. Every action is validated here before a command is built.
"""

from __future__ import annotations

import json
import math
import logging
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from ..db import Database, dumps, loads
from .protocol import LOX_EPOCH
from .structure import LoxControl, Structure

log = logging.getLogger(__name__)

# "Heizung auf 23 Grad" outside the comfort times holds this long, then the schedule of the house is back.
HEAT_NOW_S = 3 * 3600

StateGetter = Callable[[str, str], Any]

LIGHT_TYPES = {"LightControllerV2", "LightsceneRGB", "ColorPickerV2", "Dimmer", "EIBDimmer"}
SWITCH_TYPES = {"Switch", "Pushbutton", "TimedSwitch"}
SHADING_TYPES = {"Jalousie", "CentralJalousie"}
CLIMATE_TYPES = {"IRoomControllerV2"}
GATE_TYPES = {"Gate", "CentralGate"}
ALARM_TYPES = {"Alarm"}
OTHER_TYPES = {"Radio", "Slider", "ValueSelector", "UpDownAnalog", "UpDownDigital"}
WINDOW_TYPES = {"Window"}
# Read-only blocks: Jarvis can answer questions about them but never switches anything.
SENSOR_TYPES = {"InfoOnlyAnalog", "InfoOnlyDigital", "InfoOnlyText", "TextState", "Meter", "PresenceDetector", "WindowMonitor"}
# Fixed commands from Loxone Structure File v17.0, keyed by the exported control type.
PROFILE_COMMANDS = {
    "CarCharger": {"on": "charge/on", "off": "charge/off"},
    "Irrigation": {"on": "start", "off": "stop"},
    "Ventilation": {"automatic": "setTimer/0"},
    "Sauna": {"on": "on", "off": "off"},
    "PoolController": {"filter": "filter", "circulate": "circulate", "backwash": "backwash"},
    "Sequential": {"stop": "triggerSequence/0"},
    "CentralWindow": {"open": "fullopen", "close": "fullclose", "stop": "stop"},
    "CentralLightController": {"on": "on", "off": "reset"},
    "CentralAudioZone": {"play": "play", "pause": "pause", "louder": "volup", "quieter": "voldown"},
    "CentralAlarm": {"arm": "on", "disarm": "off", "quit": "quit"},
    "ClimateController": {"automatic": "autoMode/0", "heat": "autoMode/1", "cool": "autoMode/2", "off": "autoMode/-1"},
}
PROFILE_STATES = {
    "CarCharger": ("charging", "power", "energySession"), "Irrigation": ("currentZone",),
    "Ventilation": ("humidityIndoor", "temperatureIndoor", "temperatureOutdoor"),
    "Sauna": ("active", "tempActual", "tempTarget"), "PoolController": ("error",),
    "ClimateController": ("currentMode", "autoMode"), "Sequential": ("activeSequence",),
}
STATE_LABELS = {
    "charging": ("Ladevorgang aktiv", ""), "power": ("Leistung", "kW"),
    "energySession": ("Energie dieses Ladevorgangs", "kWh"), "currentZone": ("Bewässerungszone", ""),
    "humidityIndoor": ("Luftfeuchte innen", "%"), "temperatureIndoor": ("Innentemperatur", "°C"),
    "temperatureOutdoor": ("Außentemperatur", "°C"), "tempActual": ("Temperatur", "°C"),
    "tempTarget": ("Solltemperatur", "°C"), "activeSequence": ("Aktive Sequenz", ""),
}
SUPPORTED = (
    LIGHT_TYPES | SWITCH_TYPES | SHADING_TYPES | CLIMATE_TYPES | GATE_TYPES | ALARM_TYPES | OTHER_TYPES
    | WINDOW_TYPES | SENSOR_TYPES | PROFILE_COMMANDS.keys()
)

ACTIONS: dict[str, tuple[str, ...]] = {
    "Switch": ("on", "off"),
    "Pushbutton": ("on", "off", "press"),
    "TimedSwitch": ("on", "off"),
    "Dimmer": ("on", "off", "dim"),
    "EIBDimmer": ("on", "off", "dim"),
    "LightControllerV2": ("on", "off", "dim", "scene"),
    "ColorPickerV2": ("on", "off", "dim", "color", "white"),
    "LightsceneRGB": ("on", "off", "scene"),
    "Jalousie": ("up", "down", "stop", "shade", "position", "slat"),
    "CentralJalousie": ("up", "down", "stop", "shade"),
    "Gate": ("open", "close", "stop"),
    "CentralGate": ("open", "close", "stop"),
    "IRoomControllerV2": ("temperature", "mode"),
    "Alarm": ("arm", "disarm", "quit"),
    "Radio": ("select", "off"),
    "Slider": ("set",),
    "ValueSelector": ("set",),
    "UpDownAnalog": ("set",),
    "UpDownDigital": ("up", "down"),
    "Window": ("open", "close", "stop", "position"),
    **{t: () for t in SENSOR_TYPES},
    **{t: tuple(commands) for t, commands in PROFILE_COMMANDS.items()},
    "Sequential": ("select", "stop"),
    "Ventilation": ("select", "automatic"),
    "CarCharger": ("on", "off", "limit"),
}

# Words Gemini (or a person) may use for an action, per block family. Mapped before validation.
_COMMON_ALIASES = {
    "an": "on", "ein": "on", "einschalten": "on", "anschalten": "on", "turn_on": "on", "switch_on": "on", "activate": "on",
    "aus": "off", "ausschalten": "off", "turn_off": "off", "switch_off": "off", "deactivate": "off",
    "halt": "stop", "anhalten": "stop", "stopp": "stop",
}
_TYPE_ALIASES: dict[str, dict[str, str]] = {
    "shading": {
        "open": "up", "raise": "up", "hoch": "up", "rauf": "up", "auf": "up", "fullup": "up", "öffnen": "up",
        "close": "down", "lower": "down", "runter": "down", "zu": "down", "fulldown": "down", "schließen": "down",
        "set": "position", "move": "position", "lamelle": "slat", "lamellen": "slat", "tilt": "slat", "beschatten": "shade",
    },
    "window": {"auf": "open", "öffnen": "open", "up": "open", "zu": "close", "schließen": "close", "down": "close", "set": "position", "move": "position"},
    "gate": {"up": "open", "auf": "open", "on": "open", "down": "close", "zu": "close", "off": "close"},
    "dimmable": {"set": "dim", "brightness": "dim", "level": "dim", "value": "dim", "helligkeit": "dim", "position": "dim"},
    "color": {"hue": "color", "farbe": "color", "temperature": "white", "kelvin": "white", "weiß": "white", "white_temp": "white"},
    "climate": {"set": "temperature", "temp": "temperature", "setpoint": "temperature", "heat": "temperature", "betriebsart": "mode"},
    "value": {"dim": "set", "position": "set", "value": "set", "level": "set"},
    "alarm": {"on": "arm", "activate": "arm", "scharf": "arm", "off": "disarm", "unscharf": "disarm", "acknowledge": "quit"},
    "radio": {"set": "select", "on": "select", "choose": "select"},
    "updown": {"open": "up", "raise": "up", "close": "down", "lower": "down"},
}

ALL_ACTIONS = sorted({a for actions in ACTIONS.values() for a in actions})

GROUP_PREFIX = {"custom": "U", "light": "L", "climate": "K", "shading": "B", "gate": "T", "alarm": "A", "window": "F", "sensor": "S", "other": "X"}
GROUP_LABEL = {
    "custom": "Projektbausteine",
    "light": "Licht",
    "climate": "Klima",
    "shading": "Beschattung",
    "gate": "Tor",
    "alarm": "Alarm",
    "window": "Fenster",
    "sensor": "Sensor",
    "other": "Sonstiges",
}

_LIGHT_WORDS = re.compile(r"licht|light|lampe|leuchte|beleuchtung|spot|led|strahler|lamp", re.I)
_CRITICAL_WORDS = re.compile(r"schloss|lock|garage|\btor\b|garagentor|alarm", re.I)
# A push button for a gate or a door is often called after it ("Hoftor", "Haustür"). A lamp of that name is no gate.
_ACCESS_WORDS = re.compile(
    r"(?:hof|garten|einfahrts?|zufahrts?|roll|schiebe|sektional|schwing|flügel|haupt|carport|scheunen)[- ]?tore?\b|\btore\b|"
    r"\bschranke|(?:haus|eingangs|wohnungs|neben|keller)[- ]?tür|riegel|\bgate\b", re.I)

LIGHT_KINDS = ("auto", "direct", "indirect")
_INDIRECT = re.compile(
    r"indirekt|indirect|\bled\b|led[- ]?streifen|streifen|stripe?|ambient|ambiente|akzent|accent|sockel|voute|"
    r"hinterleucht|backlight|schrank|nische|kontur|cove|deko",
    re.I,
)
_DIRECT = re.compile(r"\bdirekt|direct|decke|ceiling|spot|pendel|pendant|haupt|main|einbau|downlight|strahler", re.I)


def detect_light_kind(control: LoxControl | None, name: str, aliases: list[str]) -> str:
    """Direct or indirect light from what Loxone holds for the block, then from its names."""
    if control is not None:
        for key, value in (control.details or {}).items():
            text = (f"{key} {value}" if isinstance(value, (str, int, float, bool)) else str(key))[:200]
            if _INDIRECT.search(text) and not re.search(r"\bdirect\b", text, re.I):
                return "indirect"
            if re.search(r"\bdirect\b|\bdirekt\b", text, re.I):
                return "direct"
    words = " ".join([name, *aliases])
    if _INDIRECT.search(words):
        return "indirect"
    if _DIRECT.search(words):
        return "direct"
    return "unknown"
_DOOR_OPENER = re.compile(r"t(ü|ue)r\s*(ö|oe)ffn|door\s*open|summer|buzzer|t(ü|ue)r\s*auf", re.I)

MOOD_OFF = 778
MOOD_BRIGHT = 777

ROOM_MODES = {0: "Automatik", 1: "Automatik Heizen", 2: "Automatik Kühlen", 3: "Manuell", 4: "Manuell Heizen", 5: "Manuell Kühlen"}

# Usage hints per block type for the device list Gemini reads.
TYPE_HINTS = {
    "Dimmer": "dim 0-100 %",
    "EIBDimmer": "dim 0-100 %",
    "LightControllerV2": "dim 0-100 % für alle Kreise, scene = Stimmung",
    "ColorPickerV2": "color = Farbton 0-360 (0 rot, 30 orange, 60 gelb, 120 grün, 180 türkis, 240 blau, 300 lila), white = 2700-6500 K, value2 = Helligkeit",
    "TimedSwitch": "on startet den Nachlauf",
    "Pushbutton": "press = Tastendruck",
    "Jalousie": "position 0 = ganz offen, 100 = ganz zu; slat = Lamellen 0 offen bis 100 zu; shade = Beschattungsposition",
    "CentralJalousie": "wirkt auf mehrere Rollos zugleich",
    "Window": "position 0 = zu, 100 = ganz offen",
    "Gate": "open, close, stop",
    "CentralGate": "wirkt auf mehrere Tore",
    "IRoomControllerV2": "temperature = Komfort-Solltemperatur 5-30 °C; mode 0 Automatik, 1 Auto Heizen, 2 Auto Kühlen, 3 Manuell, 4 Manuell Heizen, 5 Manuell Kühlen",
    "Alarm": "arm, disarm, quit",
    "UpDownDigital": "up/down als kurzer Impuls",
    **{t: "nur zum Ablesen" for t in SENSOR_TYPES},
}


class ActionError(ValueError):
    pass


def group_of(control: LoxControl) -> str | None:
    t = control.type
    if t not in SUPPORTED:
        return "custom" if t and t != "AudioZoneV2" else None
    if t in SHADING_TYPES:
        return "shading"
    if t in CLIMATE_TYPES:
        return "climate"
    if t in GATE_TYPES:
        return "gate"
    if t in ALARM_TYPES:
        return "alarm"
    if t in WINDOW_TYPES:
        return "window"
    if t in SENSOR_TYPES:
        return "sensor"
    if t in LIGHT_TYPES:
        return "light"
    if t in SWITCH_TYPES:
        if (control.cat_type or "").lower() == "lights":
            return "light"
        if _LIGHT_WORDS.search(control.name) or _LIGHT_WORDS.search(control.category or ""):
            return "light"
        return "other"
    return "other"


def is_door_opener(control: LoxControl) -> bool:
    return bool(_DOOR_OPENER.search(control.name))


def default_critical(control: LoxControl, group: str) -> bool:
    if group in ("gate", "alarm") or control.type == "CentralAlarm":
        return True
    if group not in ("light", "sensor", "shading", "window", "climate") and _ACCESS_WORDS.search(control.name):
        return True
    return bool(_CRITICAL_WORDS.search(control.name))


def _confirm_first(control: LoxControl, group: str) -> bool:
    return default_critical(control, group) or group == "custom" or control.type in {"Sauna", "PoolController"}


@dataclass
class Entry:
    uuid: str
    short_id: str
    name: str
    type: str
    group: str
    room: str | None
    category: str | None
    parent: str | None
    allowed: bool
    critical: bool
    secured: bool
    aliases: list[str] = field(default_factory=list)
    light_kind: str = "auto"
    kind: str = "unknown"
    voice_commands: dict[str, str] = field(default_factory=dict)

    voice_feedback: dict = field(default_factory=dict)

    def public(self) -> dict:
        return {
            "id": self.short_id,
            "name": self.name,
            "type": self.type,
            "group": self.group,
            "room": self.room,
            "category": self.category,
            "allowed": self.allowed,
            "critical": self.critical,
            "secured": self.secured,
            "aliases": self.aliases,
            "actions": list(ACTIONS.get(self.type, ())),
            "voice_commands": dict(self.voice_commands),
            "voice_feedback": self.voice_feedback,
            "configurable_commands": self.group == "custom" or bool(ACTIONS.get(self.type)),
            "native_commands": self.group == "custom" or self.type in PROFILE_COMMANDS,
            "child": self.parent is not None,
            "light_kind": self.light_kind,
            "kind": self.kind,
        }


class Catalog:
    def __init__(self, db: Database):
        self._db = db
        self.structure = Structure()
        self._secured: set[str] = set()
        self._by_id: dict[str, Entry] = {}
        self._by_uuid: dict[str, Entry] = {}
        self._allowed: tuple[Entry, ...] = ()
        self.revision = 0
        self._local: dict[tuple[str, str], list[Entry]] = {}
        self._room_names: set[str] = set()
        self.by_speech_name: dict[str, list[Entry]] = {}
        self.by_phrase: dict[str, list[Entry]] = {}

    # ------------------------------------------------------------------ sync
    def sync(self, structure: Structure) -> None:
        self.structure = structure
        existing = {r["uuid"]: r for r in self._db.all("SELECT * FROM controls")}
        used = {r["short_id"] for r in existing.values()}
        counters: dict[str, int] = {}
        for short in used:
            prefix, number = short[0], short[1:]
            if number.isdigit():
                counters[prefix] = max(counters.get(prefix, 0), int(number))
        seen: set[str] = set()
        new: list[tuple] = []
        changed: list[tuple] = []
        checked: list[tuple] = []
        self._secured = set()
        for control in structure.controls.values():
            if control.uuid.endswith(("/masterValue", "/masterColor")):
                continue
            group = group_of(control)
            if group is None or is_door_opener(control):
                continue
            seen.add(control.uuid)
            if control.secured:
                self._secured.add(control.uuid)
            row = existing.get(control.uuid)
            if row is None:
                prefix = GROUP_PREFIX[group]
                counters[prefix] = counters.get(prefix, 0) + 1
                short = f"{prefix}{counters[prefix]}"
                while short in used:
                    counters[prefix] += 1
                    short = f"{prefix}{counters[prefix]}"
                used.add(short)
                # Written in one go below: a row by itself waits for the disk, and a house has hundreds.
                new.append(
                    (
                        control.uuid,
                        short,
                        control.name,
                        control.type,
                        control.room,
                        control.category,
                        control.parent,
                        int(group == "sensor"),
                        int(_confirm_first(control, group)),
                    )
                )
            else:
                if row["type"] != control.type:
                    self._db.execute("UPDATE controls SET allowed=0, voice_commands='{}', voice_feedback='{}', critical=? WHERE uuid=?",
                                     (int(_confirm_first(control, group)), control.uuid))
                elif row["name"] != control.name and default_critical(control, group) and not default_critical(
                        replace(control, name=row["name"]), group):
                    # "Taster 4" was renamed to "Hoftor": from now on it needs a spoken yes.
                    self._db.execute("UPDATE controls SET critical=1 WHERE uuid=?", (control.uuid,))
                elif not row["access_checked"] and not row["critical"] and default_critical(control, group):
                    # Released before Jarvis knew that "Hoftor" on a push button is a gate. Checked once; the owner's
                    # own choice after that stays.
                    log.info("%s fragt ab jetzt vor dem Schalten nach", control.name)
                    self._db.execute("UPDATE controls SET critical=1 WHERE uuid=?", (control.uuid,))
                if not row["access_checked"]:
                    checked.append((control.uuid,))
                fresh = (control.name, control.type, control.room, control.category, control.parent)
                if fresh != tuple(row[key] for key in ("name", "type", "room", "category", "parent")) or not row["present"]:
                    changed.append((*fresh, control.uuid))
        self._db.executemany(
            "INSERT INTO controls(uuid, short_id, name, type, room, category, parent, allowed, critical, aliases, present, access_checked) "
            "VALUES(?,?,?,?,?,?,?,?,?,'[]',1,1)", new)
        self._db.executemany("UPDATE controls SET access_checked=1 WHERE uuid=?", checked)
        self._db.executemany("UPDATE controls SET name=?, type=?, room=?, category=?, parent=?, present=1 WHERE uuid=?", changed)
        # A user that sees no block at all lost its rights in Loxone, or the project is only half there. The owner's
        # releases outlive that; a single block that is gone loses its release.
        gone = "UPDATE controls SET present=0 WHERE uuid=?" if not seen else "UPDATE controls SET present=0, allowed=0 WHERE uuid=?"
        self._db.executemany(gone, [(uuid,) for uuid in set(existing) - seen if existing[uuid]["present"] or (seen and existing[uuid]["allowed"])])
        # A secured block needs the visualisation password, which Jarvis never holds. Written only where something
        # changes: signing in again to an unchanged house must also work with a full disk.
        self._db.executemany("UPDATE controls SET allowed=0 WHERE uuid=?", [
            (uuid,) for uuid in self._secured if uuid not in existing or existing[uuid]["allowed"]])

        self._reindex()

    def _reindex(self) -> None:
        rows = self._db.all("SELECT * FROM controls WHERE present=1 ORDER BY room, name")
        entries = [self._entry(row) for row in rows if row["uuid"] in self.structure.controls]
        self.revision += 1
        self._by_id = {entry.short_id: entry for entry in entries}
        self._by_uuid = {entry.uuid: entry for entry in entries}
        self._allowed = tuple(entry for entry in entries if entry.allowed)
        self._local = {}
        self.by_speech_name = {}
        self.by_phrase = {}
        self._room_names = {name.casefold() for name in self.structure.rooms.values() if name}
        for entry in self._allowed:
            for name in {name.casefold() for name in [entry.name, *entry.aliases]}:
                self.by_speech_name.setdefault(name, []).append(entry)
            for phrase in entry.voice_commands:
                self.by_phrase.setdefault(phrase, []).append(entry)
            if entry.room:
                self._local.setdefault((entry.room.casefold(), entry.group), []).append(entry)

    def has_room(self, room: str) -> bool:
        return room.casefold() in self._room_names

    def allowed_in(self, room: str, group: str) -> list[Entry]:
        return list(self._local.get((room.casefold(), group), ()))

    # --------------------------------------------------------------- queries
    def _entry(self, row: dict) -> Entry:
        control = self.structure.controls.get(row["uuid"])
        group = group_of(control) if control else None
        aliases = loads(row["aliases"], [])
        override = row.get("light_kind") or "auto"
        kind = "unknown"
        if group == "light":
            kind = override if override in ("direct", "indirect") else detect_light_kind(control, row["name"], aliases)
        return Entry(
            uuid=row["uuid"],
            short_id=row["short_id"],
            name=row["name"],
            type=row["type"],
            group=group or "other",
            room=row["room"],
            category=row["category"],
            parent=row["parent"],
            allowed=bool(row["allowed"]),
            critical=bool(row["critical"]),
            secured=row["uuid"] in self._secured,
            aliases=aliases,
            light_kind=override or "auto",
            kind=kind,
            voice_commands=loads(row.get("voice_commands"), {}),
            voice_feedback=loads(row.get("voice_feedback"), {}),
        )

    def entries(self, only_allowed: bool = False) -> list[Entry]:
        return list(self._allowed if only_allowed else self._by_id.values())

    def get(self, short_id: str) -> Entry | None:
        return self._by_id.get(short_id.strip().upper())

    def find(self, uuid: str | None) -> Entry | None:
        """The device with this Loxone id as it is right now, enabled or not. No database access."""
        return self._by_uuid.get(uuid or "")

    def by_uuid(self, uuid: str) -> Entry | None:
        row = self._db.one("SELECT * FROM controls WHERE uuid = ?", (uuid,))
        return self._entry(row) if row else None

    def update(
        self,
        short_id: str,
        *,
        allowed: bool | None = None,
        critical: bool | None = None,
        aliases: list[str] | None = None,
        light_kind: str | None = None,
        voice_commands: dict[str, str] | None = None,
        voice_feedback: dict | None = None,
    ) -> Entry:
        entry = self.get(short_id)
        if entry is None:
            raise KeyError(short_id)
        if critical is False and (entry.group in ("gate", "alarm") or entry.type == "CentralAlarm"):
            raise ActionError("Tor und Alarm bleiben hinter der gesprochenen Bestätigung.")
        if light_kind is not None and light_kind not in LIGHT_KINDS:
            raise ActionError("Lichtart ist auto, direct oder indirect")
        if voice_commands is not None:
            if entry.secured or not (entry.group == "custom" or ACTIONS.get(entry.type)):
                raise ActionError("Für diesen Baustein sind keine eigenen Befehle vorgesehen.")
            clean_commands = {}
            for phrase, target in voice_commands.items():
                label = " ".join(phrase.casefold().split())
                suffix = target.removeprefix("io:") if entry.type in PROFILE_COMMANDS else target
                if (len(clean_commands) >= 32 or not re.fullmatch(r"[\w -]{3,80}", label)
                        or label in clean_commands or not re.fullmatch(
                            r"[A-Za-z0-9_+-]+(?:\.[0-9]+)?(?:/[A-Za-z0-9_=+,-]+(?:\.[0-9]+)?)*", suffix)
                        or len(target) > 160):
                    raise ActionError("Ungültige Sprechweise oder ungültiger gerätebezogener Befehl.")
                if entry.group != "custom" and not (entry.type in PROFILE_COMMANDS and target.startswith("io:")):
                    action, *params = target.split("/")
                    if action not in ACTIONS.get(entry.type, ()) or len(params) > 2:
                        raise ActionError("Eine der angezeigten Aktionen mit optionalem Wert angeben.")
                clean_commands[label] = target
        if voice_feedback is not None:
            device = self.structure.controls.get(entry.uuid)
            bindings = clean_commands if voice_commands is not None else entry.voice_commands
            for phrase, mapping in voice_feedback.items():
                if (phrase not in bindings or not isinstance(mapping, dict) or not device
                        or not isinstance(mapping.get("state"), str) or mapping["state"] not in device.states
                        or not isinstance(mapping.get("target"), (float, int))
                        or not math.isfinite(mapping["target"])):
                    raise ActionError("Sprechweise, gemeldeten Zustand und numerischen Zielwert angeben.")
            voice_feedback = {key: {"state": m["state"], "target": m["target"], "command": bindings[key]}
                              for key, m in voice_feedback.items()}
        elif voice_commands is not None:
            voice_feedback = {key: m for key, m in entry.voice_feedback.items()
                              if clean_commands.get(key) == m["command"]}
        if voice_feedback is not None:
            self._db.execute("UPDATE controls SET voice_feedback=? WHERE uuid=?", (dumps(voice_feedback), entry.uuid))
        if allowed is not None:
            if allowed and entry.secured:
                raise ActionError("Dieser Baustein verlangt das Visualisierungspasswort und bleibt gesperrt.")
            self._db.execute("UPDATE controls SET allowed=? WHERE uuid=?", (int(allowed), entry.uuid))
        if critical is not None:
            self._db.execute("UPDATE controls SET critical=? WHERE uuid=?", (int(critical), entry.uuid))
        if aliases is not None:
            clean = []
            for alias in aliases:
                alias = str(alias).strip()
                if alias and alias.lower() not in (a.lower() for a in clean) and len(alias) <= 60:
                    clean.append(alias)
            self._db.execute("UPDATE controls SET aliases=? WHERE uuid=?", (dumps(clean[:20]), entry.uuid))
        if light_kind is not None:
            self._db.execute("UPDATE controls SET light_kind=? WHERE uuid=?", (light_kind, entry.uuid))
        if voice_commands is not None:
            self._db.execute("UPDATE controls SET voice_commands=? WHERE uuid=?", (dumps(clean_commands), entry.uuid))
        self._reindex()
        return self.get(short_id)  # type: ignore[return-value]

    def children(self, entry: Entry, only_allowed: bool = True) -> list[Entry]:
        return [e for e in self.entries(only_allowed=only_allowed) if e.parent == entry.uuid]

    def add_alias(self, short_id: str, alias: str) -> Entry:
        entry = self.get(short_id)
        if entry is None:
            raise KeyError(short_id)
        return self.update(short_id, aliases=entry.aliases + [alias])

    def rooms(self) -> list[str]:
        return sorted({r for r in self.structure.rooms.values() if r})

    def zones(self) -> list[dict]:
        return [
            {"uuid": z.uuid, "name": z.name, "room": z.room, "player_id": z.details.get("playerid")}
            for z in self.structure.zones()
        ]

    def moods(self, uuid: str, state: StateGetter) -> list[dict]:
        raw = state(uuid, "moodList")
        if not raw:
            return []
        try:
            moods = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return []
        return [m for m in moods if isinstance(m, dict) and "id" in m]

    def counts(self, state: StateGetter) -> dict[str, int]:
        entries = self.entries()
        scenes = 0
        for entry in entries:
            if entry.type == "LightControllerV2":
                scenes += len([m for m in self.moods(entry.uuid, state) if m.get("id") != MOOD_OFF])
        return {
            "light": sum(1 for e in entries if e.group == "light"),
            "climate": sum(1 for e in entries if e.group == "climate"),
            "shading": sum(1 for e in entries if e.group == "shading"),
            "scenes": scenes,
            "allowed": sum(1 for e in entries if e.allowed),
            "rooms": len(self.rooms()),
        }

    # ------------------------------------------------------------- describe
    def describe_state(self, entry: Entry, state: StateGetter) -> str:
        t = entry.type
        get = lambda name: state(entry.uuid, name)  # noqa: E731
        primary = {"Switch": "active", "Pushbutton": "active", "TimedSwitch": "deactivationDelay",
                   "Dimmer": "position", "EIBDimmer": "position", "InfoOnlyDigital": "active",
                   "PresenceDetector": "active", "Alarm": "armed", "LightsceneRGB": "activeScene", "Radio": "activeOutput"}
        if t in primary and get(primary[t]) is None:
            return ""
        if t in PROFILE_COMMANDS or entry.group == "custom":
            keys = PROFILE_STATES.get(t, ())
            if not keys:
                control = self.structure.controls.get(entry.uuid)
                keys = tuple(control.states) if control else ()
            values = []
            for key in keys:
                raw = get(key)
                if isinstance(raw, (float, int)) and math.isfinite(raw):
                    label, unit = STATE_LABELS.get(key, (key, "")) if t in PROFILE_STATES else (key, "")
                    values.append(f"{label} {_plain(raw)} {unit}".strip())
                if len(values) == 5:
                    break
            return ", ".join(values)
        try:
            if t in ("Switch", "Pushbutton"):
                return "an" if (get("active") or 0) > 0 else "aus"
            if t == "TimedSwitch":
                return "an" if (get("deactivationDelay") or 0) != 0 else "aus"
            if t in ("Dimmer", "EIBDimmer"):
                pos = get("position")
                return "aus" if not pos else f"{pos:.0f} %"
            if t == "LightControllerV2":
                active = get("activeMoods")
                ids = json.loads(active) if isinstance(active, str) and active else active
                if not isinstance(ids, list):
                    return ""
                if not ids or ids == [MOOD_OFF]:
                    # Dimmed by hand: no mood is active, the light is on all the same.
                    master = self.structure.child(entry.uuid, "/masterValue")
                    level = state(master.uuid, "position") if master is not None else None
                    lit = isinstance(level, (int, float)) and math.isfinite(level) and level > 0
                    return f"an, {level * 100 if level <= 1 else level:.0f} %" if lit else "aus"
                names = {m["id"]: m.get("name", "") for m in self.moods(entry.uuid, state)}
                return "Szene " + ", ".join(names.get(i, str(i)) for i in ids)
            if t == "ColorPickerV2":
                return _describe_color(get("color"))
            if t == "Jalousie":
                pos = get("position")
                if pos is None:
                    return ""
                if self.is_awning(entry):
                    return "eingefahren" if pos <= 0.01 else "ganz ausgefahren" if pos >= 0.99 else f"{pos * 100:.0f} % ausgefahren"
                slat = get("shadePosition")
                text = "ganz offen" if pos <= 0.01 else "ganz zu" if pos >= 0.99 else f"{pos * 100:.0f} % geschlossen"
                return text + (f", Lamellen {slat * 100:.0f} %" if slat is not None else "")
            if t == "Window":
                pos = get("position")
                if pos is None:
                    return ""
                return "zu" if pos <= 0.01 else "ganz offen" if pos >= 0.99 else f"{pos * 100:.0f} % offen"
            if t == "InfoOnlyAnalog":
                value = get("value")
                return "" if value is None else _format(self._details(entry).get("format"), value)
            if t == "InfoOnlyDigital":
                active = bool(get("active"))
                texts = self._details(entry).get("text") or {}
                return str(texts.get("on" if active else "off") or ("an" if active else "aus"))
            if t in ("InfoOnlyText", "TextState"):
                return _plain_text(get("textAndIcon") or get("text"))
            if t == "Meter":
                d = self._details(entry)
                actual, total = get("actual"), get("total")
                parts = []
                if actual is not None:
                    parts.append("aktuell " + _format(d.get("actualFormat"), actual))
                if total is not None:
                    parts.append("gesamt " + _format(d.get("totalFormat"), total))
                return ", ".join(parts)
            if t == "PresenceDetector":
                return "Anwesenheit erkannt" if get("active") else "niemand erkannt"
            if t == "WindowMonitor":
                counts = [(get("numOpen"), "offen"), (get("numTilted"), "gekippt"), (get("numClosed"), "zu")]
                return ", ".join(f"{int(n)} {label}" for n, label in counts if n is not None)
            if t == "LightsceneRGB":
                active = get("activeScene")
                if active in (None, "", "0", 0):
                    return "aus"
                scenes = self._details(entry).get("sceneList") or {}
                return "Szene " + str(scenes.get(str(active), active))
            if t == "CentralJalousie":
                return ""
            if t == "Gate":
                pos = get("position")
                if pos is None:
                    return ""
                return "offen" if pos >= 0.99 else "geschlossen" if pos <= 0.01 else f"{pos * 100:.0f} % offen"
            if t == "IRoomControllerV2":
                actual, target = get("tempActual"), get("tempTarget")
                if actual is None:
                    return ""
                text = f"ist {actual:.1f} °C, Soll {target:.1f} °C" if target is not None else f"ist {actual:.1f} °C"
                mode = get("operatingMode")
                return text + (f", {ROOM_MODES.get(int(mode), '')}" if mode is not None and int(mode) in ROOM_MODES else "")
            if t == "Alarm":
                if (get("level") or 0) > 0:
                    return "ausgelöst"
                return "scharf" if (get("armed") or 0) > 0 else "unscharf"
            if t == "Radio":
                active = int(get("activeOutput") or 0)
                outputs = self._details(entry).get("outputs") or {}
                return outputs.get(str(active), "aus" if active == 0 else str(active))
            if t in ("Slider", "ValueSelector", "UpDownAnalog"):
                value = get("value")
                return "" if value is None else _format(self._details(entry).get("format"), value)
        except (TypeError, ValueError, KeyError, AttributeError):
            return ""
        return ""

    def has_slats(self, entry: Entry) -> bool:
        return entry.type == "Jalousie" and str(self._details(entry).get("animation", "")) in {"0", "5"}

    def is_awning(self, entry: Entry) -> bool:
        """An awning is out when a blind would be down, and nobody means it with "alle Rollos"."""
        return entry.type == "Jalousie" and (str(self._details(entry).get("animation")) == "6" or "markise" in entry.name.casefold())

    def limits(self, entry: Entry, state: StateGetter) -> tuple[float, float] | None:
        """Lowest and highest value of a block that takes a number."""
        d = self._details(entry)
        lo = _number(state(entry.uuid, "min") if entry.type == "ValueSelector" else d.get("min"))
        hi = _number(state(entry.uuid, "max") if entry.type == "ValueSelector" else d.get("max"))
        return None if lo is None or hi is None or lo > hi else (lo, hi)

    def _details(self, entry: Entry) -> dict:
        control = self.structure.controls.get(entry.uuid)
        return control.details if control else {}

    def extras(self, entry: Entry, state: StateGetter) -> str:
        t = entry.type
        hint = TYPE_HINTS.get(t, "")
        try:
            more = self._extras(entry, state)
        except (TypeError, ValueError, KeyError, AttributeError):
            more = ""  # One block with odd details must not take the whole device list with it.
        return "; ".join(x for x in (more, hint) if x)

    def _extras(self, entry: Entry, state: StateGetter) -> str:
        if entry.type == "LightControllerV2":
            moods = [m.get("name", "") for m in self.moods(entry.uuid, state) if m.get("id") != MOOD_OFF]
            return "Szenen: " + ", ".join(m for m in moods if m) if moods else ""
        if entry.type == "LightsceneRGB":
            scenes = self._details(entry).get("sceneList") or {}
            return "Szenen: " + ", ".join(f"{k}={v}" for k, v in scenes.items()) if scenes else ""
        if entry.type == "Radio":
            outputs = self._details(entry).get("outputs") or {}
            return "Auswahl: " + ", ".join(f"{k}={v}" for k, v in outputs.items()) if outputs else ""
        if entry.type in ("Slider", "ValueSelector", "UpDownAnalog"):
            d = self._details(entry)
            lo, hi = _number(d.get("min")), _number(d.get("max"))
            if lo is not None and hi is not None:
                unit = _unit(d.get("format"))
                return f"Wert {_plain(lo)}..{_plain(hi)}{' ' + unit if unit else ''}"
        return ""

    def is_on(self, entry: Entry, state: StateGetter) -> bool:
        text = self.describe_state(entry, state)
        return bool(text) and not re.match(r"^(aus|zu|ganz offen|eingefahren|unscharf|geschlossen|niemand)\b", text)

    def normalize(self, entry: Entry, action: str, value: Any, state: StateGetter) -> tuple[str, Any]:
        """Map the many ways to say an action onto what this block understands."""
        t = entry.type
        allowed = ACTIONS.get(t, ())
        action = str(action or "").strip().lower().replace(" ", "_")
        if action in allowed:
            pass
        else:
            action = _COMMON_ALIASES.get(action, action)
            family = _family(t)
            for name in family:
                action = _TYPE_ALIASES.get(name, {}).get(action, action)
        if t == "LightControllerV2" and action in ("mood", "stimmung", "szene"):
            action = "scene"
        if action == "toggle":
            action = "off" if self.is_on(entry, state) else "on"
            action = _TYPE_ALIASES.get("gate", {}).get(action, action) if t in GATE_TYPES else action
        number = _number(value)
        if action == "dim" and number == 0 and "off" in allowed:
            action = "off"
        elif action == "on" and number is not None and 0 < number < 100 and "dim" in allowed:
            action = "dim"
        return action, value

    # -------------------------------------------------------------- commands
    def commands(self, entry: Entry, action: str, value: Any, value2: Any, state: StateGetter) -> list[tuple[str, str]]:
        strict_value = action == "set_exact"
        if strict_value:
            action = "set"
        if action == "bound":
            if not isinstance(value, str) or not isinstance(value2, str) or entry.voice_commands.get(value) != value2:
                raise ActionError("Diese Sprachzuordnung hat sich geändert.")
            if entry.group == "custom":
                return [(entry.uuid, value2)]
            if entry.type in PROFILE_COMMANDS and value2.startswith("io:"):
                return [(entry.uuid, value2[3:])]
            operation, *params = value2.split("/")
            return self.commands(entry, operation, (params + [None])[0], (params + [None, None])[1], state)
        allowed = ACTIONS.get(entry.type, ())
        if not allowed:
            raise ActionError(f"{entry.name} ist nur zum Ablesen da: {self.describe_state(entry, state) or 'kein Wert'}")
        action, value = self.normalize(entry, action, value, state)
        if action not in allowed:
            raise ActionError(f"{entry.name} kann '{action}' nicht. Möglich: {', '.join(allowed)}")
        t = entry.type
        uuid = entry.uuid

        def number(lo: float, hi: float, v: Any = value, what: str = "Wert") -> float:
            n = _number(v)
            if n is None:
                raise ActionError(f"{what} fehlt")
            return max(lo, min(hi, n))

        if t == "CarCharger" and action == "limit":
            limit = _number(value)
            lo, hi = _number(state(uuid, "minLimit")), _number(state(uuid, "maxLimit"))
            if lo is None or hi is None or limit is None or not lo <= limit <= hi:
                raise ActionError("Ladeleistung außerhalb der gemeldeten Grenzen oder Grenzen fehlen.")
            return [(uuid, f"limit/{_plain(limit)}")]
        if action == "select" and t in ("Ventilation", "Sequential"):
            key = "sequences" if t == "Sequential" else "timerProfiles"
            profiles = self._details(entry).get(key) or []
            matches = [(i, p) for i, p in enumerate(profiles) if isinstance(p, dict) and value
                       and str(p.get("name", "")).casefold() == str(value).strip().casefold()]
            if len(matches) != 1:
                raise ActionError("Bitte einen eindeutigen Profilnamen aus dem Miniserver verwenden.")
            i, profile = matches[0]
            if t == "Sequential":
                ident = profile.get("id")
                if type(ident) is not int or ident <= 0:
                    raise ActionError("Ungültige Sequenz.")
                return [(uuid, f"triggerSequence/{ident}")]
            speed = (profile.get("speed") or {}).get("value")
            mode, seconds = profile.get("defaultMode"), profile.get("interval")
            if (type(speed) is not int or not 0 <= speed <= 100 or type(seconds) is not int or seconds <= 0
                    or type(mode) is not int or mode not in (profile.get("modes") or [])):
                raise ActionError("Dieses Lüftungsprofil ist unvollständig.")
            return [(uuid, f"setTimer/{seconds}/{speed}/{mode}/{i}")]
        if t == "ClimateController":
            d = self._details(entry)
            if int(d.get("connectedParameters") or 0) & 1:
                raise ActionError("Die Betriebsart wird durch die Loxone-Logik vorgegeben.")
            capability = int(d.get("capabilities") or 0)
            if (action == "heat" and not capability & 1) or (action == "cool" and not capability & 2):
                raise ActionError("Der Klimabaustein unterstützt diese Betriebsart nicht.")
        if t in PROFILE_COMMANDS:
            return [(uuid, PROFILE_COMMANDS[t][action])]
        if t == "Switch":
            return [(uuid, action)]
        if t == "Pushbutton":
            return [(uuid, "pulse" if action == "press" else action)]
        if t == "TimedSwitch":
            return [(uuid, "pulse" if action == "on" else "off")]
        if t in ("Dimmer", "EIBDimmer"):
            if action == "dim":
                return [(uuid, f"{number(0, 100):.0f}")]
            return [(uuid, "on" if action == "on" else "off")] if t == "Dimmer" else [(uuid, "On" if action == "on" else "Off")]
        if t == "LightControllerV2":
            moods = self.moods(uuid, state)
            ids = {m["id"] for m in moods}
            if action == "on":
                return [(uuid, f"changeTo/{MOOD_BRIGHT}" if MOOD_BRIGHT in ids else "plus")]
            if action == "off":
                return [(uuid, f"changeTo/{MOOD_OFF}" if MOOD_OFF in ids or not ids else "changeTo/0")]
            if action == "dim":
                master = self.structure.child(uuid, "/masterValue")
                if master is None:
                    raise ActionError("Dieser Lichtbaustein hat keinen Gesamtdimmer.")
                return [(master.uuid, f"{number(0, 100):.0f}")]
            mood = _find_mood(moods, value)
            if mood is None:
                names = ", ".join(m.get("name", "") for m in moods if m.get("id") != MOOD_OFF)
                raise ActionError(f"Szene nicht gefunden. Vorhanden: {names}")
            return [(uuid, f"changeTo/{mood['id']}")]
        if t == "ColorPickerV2":
            white = _white(state(uuid, "color"))
            if white is not None and action in ("on", "off", "dim"):
                level = {"on": 100.0, "off": 0.0}.get(action)
                return [(uuid, f"temp({number(0, 100) if level is None else level:.0f},{white[1]})")]
            h, s, v = _hsv(state(uuid, "color"))
            if white is not None:
                v = white[0]
            if action == "on":
                return [(uuid, f"hsv({h},{s},100)")]
            if action == "off":
                return [(uuid, f"hsv({h},{s},0)")]
            if action == "dim":
                return [(uuid, f"hsv({h},{s},{number(0, 100):.0f})")]
            if action == "color" and isinstance(value, str) and value.startswith("hsv("):
                return [(uuid, "hsv({},{},{})".format(*_hsv(value)))]  # Exactly this colour, used to bring one back.
            if action == "color":
                hue = number(0, 360, value, "Farbton")
                bri = number(1, 100, value2 if value2 is not None else (v or 100), "Helligkeit")
                return [(uuid, f"hsv({hue:.0f},100,{bri:.0f})")]
            kelvin = number(2700, 6500, value, "Farbtemperatur")
            bri = number(1, 100, value2 if value2 is not None else (v or 100), "Helligkeit")
            return [(uuid, f"temp({bri:.0f},{kelvin:.0f})")]
        if t == "LightsceneRGB":
            if action in ("on", "off"):
                return [(uuid, action)]
            scenes = self._details(entry).get("sceneList") or {}
            if isinstance(scenes, dict) and _number(value) is None:
                wanted = str(value or "").strip().casefold()
                slot = next((k for k, name in scenes.items() if wanted and str(name).strip().casefold() == wanted), None)
                if slot is None or _number(slot) is None:
                    raise ActionError("Szene nicht gefunden. Vorhanden: " + ", ".join(map(str, scenes.values())))
                value = slot
            return [(uuid, f"{number(0, 99, value):.0f}")]
        if t in ("Jalousie", "CentralJalousie"):
            if action != "stop" and (_number(state(uuid, "safetyActive")) or 0) > 0:
                raise ActionError("Der Windschutz ist aktiv.")
            mapping = {"up": "FullUp", "down": "FullDown", "stop": "stop", "shade": "shade"}
            if action == "position":
                return [(uuid, f"manualPosition/{number(0, 100):.0f}")]
            if action == "slat":
                return [(uuid, f"manualLamelle/{number(0, 100):.0f}")]
            return [(uuid, mapping[action])]
        if t == "Window":
            if action == "position":
                return [(uuid, f"moveToPosition/{number(0, 100):.0f}")]
            return [(uuid, {"open": "fullopen", "close": "fullclose", "stop": "stop"}[action])]
        if t in GATE_TYPES:
            if (action in ("open", "close")
                    and (_number(state(uuid, "preventOpen" if action == "open" else "preventClose")) or 0) > 0):
                # The Miniserver would accept the order and the gate would not move.
                raise ActionError(f"Das {'Öffnen' if action == 'open' else 'Schließen'} ist in Loxone gerade gesperrt.")
            return [(uuid, action)]
        if t == "IRoomControllerV2":
            if action == "temperature":
                degrees = _number(value)
                if degrees is None:
                    raise ActionError("Temperatur fehlt")
                if not 5 <= degrees <= 30:
                    # Cut to 30 it would be confirmed as 50.
                    raise ActionError("Die Heizung lässt sich zwischen 5 und 30 Grad einstellen.")
                mode, active = _number(state(uuid, "operatingMode")), _number(state(uuid, "activeMode"))
                if mode in (3, 4, 5):
                    return [(uuid, f"setManualTemperature/{degrees:.1f}")]
                if active in (0, 2, 3):
                    # Eco, building protection or a timer already running: the comfort temperature would only count
                    # from the next schedule on. A manual timer holds the wish now and ends by itself.
                    until = int(time.time() + HEAT_NOW_S - LOX_EPOCH)
                    return [(uuid, f"override/3/{until}/{degrees:.1f}")]
                return [(uuid, f"setComfortTemperature/{degrees:.1f}")]
            return [(uuid, f"setOperatingMode/{number(0, 5):.0f}")]
        if t == "Alarm":
            return [(uuid, {"arm": "delayedon/1", "disarm": "off", "quit": "quit"}[action])]
        if t == "Radio":
            if action == "off":
                return [(uuid, "reset")]
            outputs = self._details(entry).get("outputs") or {}
            choice = _number(value)
            if choice is None:
                for key, name in outputs.items():
                    if str(name).strip().casefold() == str(value or "").strip().casefold():
                        return [(uuid, str(key))]
                raise ActionError("Auswahl nicht gefunden. Vorhanden: " + ", ".join(map(str, outputs.values())))
            slot = _plain(choice)
            if slot not in outputs:
                raise ActionError("Dieser Ausgang ist im Projekt nicht vorhanden.")
            return [(uuid, slot)]
        if t in ("Slider", "ValueSelector", "UpDownAnalog"):
            d = self._details(entry)
            lo = _number(state(uuid, "min") if t == "ValueSelector" else d.get("min"))
            hi = _number(state(uuid, "max") if t == "ValueSelector" else d.get("max"))
            n = _number(value)
            if (lo is None or hi is None or n is None or lo > hi
                    or (strict_value and not lo <= n <= hi)):
                raise ActionError("Wert außerhalb des Bereichs oder Wertgrenzen fehlen.")
            return [(uuid, _plain(max(lo, min(n, hi))))]
        if t == "UpDownDigital":
            return [(uuid, "PulseUp" if action == "up" else "PulseDown")]
        raise ActionError("nicht unterstützt")


def _find_mood(moods: list[dict], value: Any) -> dict | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        wanted = int(float(value))
        return next((m for m in moods if m.get("id") == wanted), None)
    text = str(value).strip().lower()
    if not text:
        return None
    for mood in moods:
        if str(mood.get("name", "")).strip().lower() == text:
            return mood
    names = [(str(mood.get("name", "")).strip().lower(), mood) for mood in moods]
    # "Stimmung Lesen" for "Lesen", "Kino" for "Kino Abend": whole words only, so a mood "An" is not "Entspannen".
    said = [(len(name), index) for index, (name, _) in enumerate(names) if name and _contains(text, name)]
    if said:
        return names[max(said)[1]][1]
    wider = [mood for name, mood in names if name and _contains(name, text)]
    # "Abend" fits "Abend hell" and "Abend dunkel": better asked than guessed.
    return wider[0] if len(wider) == 1 else None


def _contains(whole: str, part: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(part)}(?!\w)", whole) is not None


def _hsv(color: Any) -> tuple[int, int, int]:
    if isinstance(color, str):
        match = re.match(r"hsv\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*\)", color)
        if match:
            h, s, v = (int(float(x)) for x in match.groups())
            return h, s, v
    return 0, 0, 100


def _white(color: Any) -> tuple[int, int] | None:
    """(brightness, kelvin) of a light that shows white right now, None for a coloured one."""
    match = re.match(r"temp\(\s*([\d.]+)\s*,\s*([\d.]+)\s*\)", color) if isinstance(color, str) else None
    return (int(float(match[1])), int(float(match[2]))) if match else None


def _family(t: str) -> tuple[str, ...]:
    if t in SHADING_TYPES:
        return ("shading",)
    if t in WINDOW_TYPES:
        return ("window",)
    if t in GATE_TYPES:
        return ("gate",)
    if t == "ColorPickerV2":
        return ("color", "dimmable")
    if t in ("Dimmer", "EIBDimmer", "LightControllerV2", "LightsceneRGB"):
        return ("dimmable",)
    if t in CLIMATE_TYPES:
        return ("climate",)
    if t in ("Slider", "ValueSelector", "UpDownAnalog"):
        return ("value",)
    if t in ALARM_TYPES:
        return ("alarm",)
    if t == "Radio":
        return ("radio",)
    if t == "UpDownDigital":
        return ("updown",)
    return ()


def _number(value: Any) -> float | None:
    try:
        n = float(str(value).replace(",", ".").rstrip("%").strip())
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


# "%.1f°C" and "%.0f%%", also with a width, a sign or a length in it, and the newer "<v.1>kWh".
_PRINTF = re.compile(r"%[-+ 0#]*\d*(?:\.(\d+))?l?[fdigu]|<v(?:\.(\d+|x))?>")


def _plain(number: float) -> str:
    """12345678 stays 12345678 and never becomes 1.23457e+07."""
    text = f"{float(number):.6f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _format(fmt: Any, value: Any) -> str:
    """Apply a Loxone printf format like '%.1f°C' or '%.0f%%'."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return ""
    if not isinstance(fmt, str):
        return _plain(number)
    match = _PRINTF.search(fmt)
    if not match:
        return f"{_plain(number)} {fmt.replace('%%', '%')}".strip()
    digits = match.group(1) or match.group(2)
    if digits == "x" or (digits is None and fmt[match.end() - 1] in "g>"):
        rendered = _plain(round(number, 2))
    else:
        rendered = f"{number:.{int(digits) if digits else 0 if fmt[match.end() - 1] in 'diu' else 2}f}"
    if not rendered.strip("-0."):
        rendered = rendered.lstrip("-")  # -0.04 is said as 0.0, not as minus zero.
    return (fmt[: match.start()] + rendered + fmt[match.end():]).replace("%%", "%").strip()


def _unit(fmt: Any) -> str:
    if not isinstance(fmt, str):
        return ""
    return _PRINTF.sub("", fmt).replace("%%", "%").strip()


def _plain_text(value: Any) -> str:
    if isinstance(value, str):
        try:
            data = json.loads(value)
        except ValueError:
            return value[:120]
        if isinstance(data, dict):
            return str(data.get("text") or "")[:120]
    return "" if value is None else str(value)[:120]


def _describe_color(color: Any) -> str:
    if not isinstance(color, str):
        return ""
    temp = re.match(r"temp\(\s*([\d.]+)\s*,\s*([\d.]+)\s*\)", color)
    if temp:
        bri, kelvin = float(temp.group(1)), float(temp.group(2))
        return "aus" if bri <= 0 else f"weiß {kelvin:.0f} K, {bri:.0f} %"
    h, s, v = _hsv(color)
    if v <= 0:
        return "aus"
    names = [(15, "rot"), (45, "orange"), (75, "gelb"), (165, "grün"), (195, "türkis"), (265, "blau"), (330, "lila"), (360, "rot")]
    name = next(label for limit, label in names if h <= limit)
    return f"{name if s > 20 else 'weiß'}, {v} %"
