"""Functions Gemini may call. Every call is validated against the allowlist here."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from ..voice.timing import mark
from ..areas import Area
from ..loxone.catalog import ACTIONS, ALL_ACTIONS, ActionError, Entry, _number
from ..loxone.client import NotConnected
from ..agenda import RuleError
from .. import persona, undo
from ..lists import list_name

if TYPE_CHECKING:
    from ..house import House

log = logging.getLogger(__name__)

# Orders for different devices go out together. The Miniserver takes them in the order they were written, and
# a whole house of lights no longer waits for one acknowledgement after the other.
PARALLEL_ORDERS = 8
# These calls only look something up. Everything else changes the house or what is stored in it.
_LOOKS_UP = {"web_search": None, "history": None, "lists": "show", "timer": "list", "automation": "list"}
# The speaker asks for something to be done, also in one word: "anmachen", "zumachen", "herunterfahren".
_ASKS_TO_ACT = re.compile(
    r"\b(?:zu|auf|an|aus|ein|ab|hoch|her|hin|runter|herunter|rauf|um)?(?:mach|schalt|stell|dreh|fahr|öffn|schließ|start|stopp?|dimm|setz|"
    r"bring|sorg|aktivier|deaktivier|lösch|merk|notier|trag|erinner|weck|sag(?! mal\b| mir\b)|sperr|lüft|heiz|schreib|spiel(?:e|en)?\b)\w*|\b(?:licht|rollos?|musik|heizung) (?:an|aus|hoch|runter|zu|auf)\b|"
    r"\b(?:turn|switch|set|open|close|play|start|stop|remind)\b", re.I)


def reads_only(name: str, args: dict | None) -> bool:
    return name in _LOOKS_UP and _LOOKS_UP[name] in (None, (args or {}).get("action"))


@dataclass
class Pending:
    """Something that waits for a spoken yes in this Bereich."""

    kind: str  # "control" | "config"
    question: str
    actions: list[tuple[Entry, str, Any, Any]] = field(default_factory=list)
    state: dict = field(default_factory=dict)
    lang: str = "de"
    person_id: str | None = None
    created: float = field(default_factory=time.monotonic)
    area_id: str = ""
    station: str = ""
    commands: list | None = None


@dataclass
class Turn:
    area: Area
    lang: str
    text: str
    person_id: str | None = None
    origin: str = ""
    # Heard without "Jarvis" in the window after an answer; may not be meant for Jarvis at all.
    followup: bool = False
    # "Erklär mir ausführlich ...", "Erzähl mir mehr": five or six sentences instead of one or two.
    detailed: bool = False
    pending: Pending | None = None
    offer: Pending | None = None
    awaiting_state: bool = False
    failed_devices: list[str] = field(default_factory=list)
    # Why a device did nothing, when that is known and can be said: {"Garagentor": "Das Öffnen ist gerade gesperrt."}
    reasons: dict[str, str] = field(default_factory=dict)
    final_text: str | None = None
    done: list[str] = field(default_factory=list)
    # Spoken once when a web search is still running after a second, so the silence is not a failure.
    hold: Callable[[], Awaitable[None]] | None = None
    started: float = field(default_factory=time.monotonic)
    # Facts about this conversation, rebuilt every turn. Not a second persona.
    conversation: str = ""
    # While set, a scene of this name must not run through the control tool.
    hold_scene: str = ""
    release_scene: bool = False
    search_sources: list[str] | None = None
    # Text from the web is part of this sentence's round. What it says must not move anything by itself.
    from_web: bool = False
    # The conversation this turn belongs to; switched devices are noted there for "wieder aus".
    session: Any = None

    # The same actions as in done, worded for the loudspeaker ("Deckenlicht auf 30 Prozent").
    said: list[str] = field(default_factory=list)
    # What was really sent, as (entry, action, value): the source of the spoken confirmation,
    # and the guard against sending the same order twice in one sentence.
    actions: list = field(default_factory=list)
    # Why the local path could not finish this sentence, when it hands over to Gemini.
    miss: str = ""
    # Collects what would be sent instead of sending it: a standing order is found exactly as if it were said now.
    rehearsal: list[dict] | None = None
    # The sentence is about later or about a condition: nothing in it may be switched at once.
    later: bool = False

    def completed_reply(self) -> str:
        """What was done, when no better sentence exists (Gemini fell silent or a device refused)."""
        en = self.lang == "en"
        done = ", ".join(self.said or self.done)
        spoken = [("Done: " if en else "Erledigt: ") + done + "."] if done else []
        failed = list(dict.fromkeys(self.failed_devices))
        silent = [name for name in failed if name not in self.reasons]
        if silent:
            names = ", ".join(silent) if en or len(silent) == 1 else f"{', '.join(silent[:-1])} und {silent[-1]}"
            spoken.append(f"No response from {names}." if en else f"{names} {'reagieren' if len(silent) > 1 else 'reagiert'} nicht.")
        spoken += [f"{name}: {self.reasons[name].rstrip('. ')}." for name in failed if name in self.reasons]
        return " ".join(spoken)


_SPOKEN = {
    "de": {
        "on": "an", "off": "aus", "dim": "auf {v} Prozent", "up": "fährt hoch", "down": "fährt runter", "stop": "angehalten",
        "open": "öffnet", "close": "schließt", "position": "auf {v} Prozent", "slat": "Lamellen auf {v} Prozent",
        "scene": "Stimmung {v}", "temperature": "auf {v} Grad", "press": "ausgelöst", "shade": "beschattet",
    },
    "en": {
        "on": "on", "off": "off", "dim": "to {v} percent", "up": "going up", "down": "going down", "stop": "stopped",
        "open": "opening", "close": "closing", "position": "to {v} percent", "slat": "slats to {v} percent",
        "scene": "mood {v}", "temperature": "to {v} degrees", "press": "triggered", "shade": "shading",
    },
}


# Below this a pipe in an outer wall may freeze: such a target needs a yes, like switching the heating off.
FROST_C = 12.0


def freezing(entry: Entry, action: str, value: Any) -> bool:
    """Whether this order would let a room get so cold that pipes may freeze."""
    try:
        return entry.type == "IRoomControllerV2" and action == "temperature" and 5 <= float(str(value).replace(",", ".")) < FROST_C
    except ValueError:
        return False


def spoken_action(name: str, action: str, value: Any, lang: str) -> str:
    """ "Deckenlicht auf 30 Prozent" instead of the log label "Deckenlicht: dim 30"."""
    en = lang == "en"
    phrase = _SPOKEN["en" if en else "de"].get(action)
    if phrase is None or ("{v}" in phrase and value in (None, "")):
        return name
    shown = value
    if isinstance(value, (int, float)) or re.fullmatch(r"-?\d+(?:\.\d+)?", str(value)):
        shown = f"{float(value):g}" if en else f"{float(value):g}".replace(".", ",")
    return f"{name} {phrase.format(v=shown)}"


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties, "required": required or []}


DECLARATIONS: list[dict] = [
    {
        "name": "control",
        "description": "Schaltet freigegebene Geräte aus der Geräteliste. Mehrere Aktionen in einem Aufruf möglich.",
        "parameters_json_schema": _schema(
            {
                "actions": {
                    "type": "array",
                    "items": _schema(
                        {
                            "device": {"type": "string", "description": "Kennung aus der Geräteliste, z. B. L3"},
                            "action": {"type": "string", "enum": ALL_ACTIONS},
                            "value": {
                                "type": "string",
                                "description": "Zahl (Prozent, Grad Celsius, Farbton 0-360, Kelvin) oder Name einer Szene/Auswahl",
                            },
                            "value2": {"type": "number", "description": "Helligkeit 1-100 bei color/white"},
                        },
                        ["device", "action"],
                    ),
                }
            },
            ["actions"],
        ),
    },
    {
        "name": "music",
        "description": (
            "Musik über den Loxone Audioserver, auch „Radio“, „Lautsprecher“ oder „Musik“ genannt. "
            "areas nimmt Bereiche oder Audio-Zonen aus Loxone (Name oder Raum). Ohne Angabe gilt der Bereich, in dem gesprochen wurde. "
            "Für „spiel Jazz“, einen Künstlernamen oder eine Playlist action=search und value=nur der Suchbegriff, "
            "z. B. Jazz. Das startet die passende Spotify-Playlist in der Zone. "
            "Gespeicherte Favoriten bleiben action=favorite."
        ),
        "parameters_json_schema": _schema(
            {
                "action": {
                    "type": "string",
                    "enum": ["play", "pause", "next", "previous", "volume", "louder", "quieter", "favorite", "search"],
                },
                "value": {"type": "string", "description": "Lautstärke 0-100, Favoritenname oder Suchbegriff wie Jazz"},
                "areas": {"type": "array", "items": {"type": "string"}, "description": "Namen der Bereiche"},
            },
            ["action"],
        ),
    },
    {
        "name": "announce",
        "description": (
            "Durchsage in einem anderen Raum oder in allen Bereichen (areas: [\"alle\"]). "
            "Nicht für den Raum, in dem gerade gesprochen wird: das sagt Jarvis selbst als Antwort."
        ),
        "parameters_json_schema": _schema(
            {
                "text": {"type": "string", "description": "Was gesagt werden soll, fertig formuliert"},
                "areas": {"type": "array", "items": {"type": "string"}},
            },
            ["text", "areas"],
        ),
    },
    {
        "name": "timer",
        "description": "Timer und Erinnerungen in der Zeitzone des Hauses. Fällige Timer spricht Jarvis in diesem Bereich.",
        "parameters_json_schema": _schema(
            {
                "action": {"type": "string", "enum": ["set", "cancel", "list"]},
                "kind": {"type": "string", "enum": ["timer", "reminder"]},
                "seconds": {"type": "integer", "description": "Dauer ab jetzt in Sekunden"},
                "at": {"type": "string", "description": "Ortszeit ISO 8601, z. B. 2026-11-12T20:00"},
                "label": {"type": "string", "description": "Kurzer Name, z. B. Essen oder Nudeln"},
                "message": {"type": "string", "description": "Anlass in den Worten der Person, z. B. „da ist das Essen fertig“ oder „die Wäsche aufhängen“"},
            },
            ["action"],
        ),
    },
    {
        "name": "automation",
        "description": (
            "Abläufe, die Jarvis später oder immer wieder von selbst ausführt: zu einer Uhrzeit, an einem Datum, mit dem Sonnenstand "
            "oder wenn ein Gerät einen Zustand meldet. Für „sag Bescheid, wenn …“ ohne actions und mit say. "
            "Tore, Schlösser und Alarm sind nicht möglich."
        ),
        "parameters_json_schema": _schema(
            {
                "action": {"type": "string", "enum": ["create", "list", "delete", "enable", "disable"]},
                "id": {"type": "string", "description": "Kennung aus list, bei delete, enable und disable"},
                "when": _schema(
                    {
                        "kind": {"type": "string", "enum": ["time", "date", "sun", "state"]},
                        "at": {"type": "string", "description": "time: Uhrzeit HH:MM. date: Ortszeit ISO 8601"},
                        "days": {"type": "array", "items": {"type": "string", "enum": ["mo", "di", "mi", "do", "fr", "sa", "so"]},
                                 "description": "time und sun: Wochentage, leer für jeden Tag"},
                        "event": {"type": "string", "enum": ["sunrise", "sunset"]},
                        "offset_minutes": {"type": "integer", "description": "sun: Minuten danach, negativ davor"},
                        "device": {"type": "string", "description": "state: Kennung des beobachteten Geräts"},
                        "state": {"type": "string", "enum": ["open", "closed", "on", "off", "above", "below"]},
                        "value": {"type": "number", "description": "Grenzwert bei above und below"},
                        "for_minutes": {"type": "number", "description": "state: erst wenn es so lange anhält"},
                    },
                    ["kind"],
                ),
                "actions": {"type": "array", "items": _schema(
                    {
                        "device": {"type": "string", "description": "Kennung aus der Geräteliste"},
                        "action": {"type": "string", "enum": ALL_ACTIONS},
                        "value": {"type": "string"},
                        "value2": {"type": "number"},
                    },
                    ["device", "action"],
                )},
                "say": {"type": "string", "description": "Satz, den Jarvis dann in diesem Bereich sagt"},
                "once": {"type": "boolean", "description": "true: nur beim nächsten Mal"},
            },
            ["action"],
        ),
    },
    {
        "name": "lists",
        "description": "Einkaufsliste, To-do-Liste und weitere Listen des Haushalts: lesen, Einträge hinzufügen oder streichen.",
        "parameters_json_schema": _schema(
            {
                "action": {"type": "string", "enum": ["show", "add", "remove"]},
                "list": {"type": "string", "description": "Name der Liste, ohne Angabe die Einkaufsliste"},
                "items": {"type": "array", "items": {"type": "string"}, "description": "Einträge einzeln, z. B. 500 g Mehl"},
            },
            ["action"],
        ),
    },
    {
        "name": "history",
        "description": (
            "Was ein Gerät in den letzten Tagen gemeldet hat: Öffnen, Schließen, An, Aus, Anwesenheit mit Uhrzeit, bei Messwerten "
            "Tiefst- und Höchstwert. Für Fragen wie „wann war das Tor zuletzt offen“ oder „wie kalt war es gestern“. Höchstens 14 Tage."
        ),
        "parameters_json_schema": _schema(
            {
                "device": {"type": "string", "description": "Kennung aus der Geräteliste"},
                "hours": {"type": "integer", "description": "Wie weit zurück, höchstens 336"},
            },
            ["device"],
        ),
    },
    {
        "name": "remember",
        "description": "Merkt sich eine Vorliebe oder Notiz, nur auf ausdrücklichen Wunsch. Mit forget wird die passende Notiz gelöscht.",
        "parameters_json_schema": _schema(
            {
                "scope": {"type": "string", "enum": ["person", "household"]},
                "note": {"type": "string"},
                "forget": {"type": "boolean", "description": "true: die Notiz, die zu note passt, löschen"},
            },
            ["scope", "note"],
        ),
    },
    {
        "name": "rename",
        "description": (
            "Ändert Jarvis' eigene Zuordnung: alias = weitere Sprechweise für ein Gerät, "
            "main_light = Hauptlicht dieses Bereichs, zone = Audio-Zone dieses Bereichs. Ändert nichts in Loxone."
        ),
        "parameters_json_schema": _schema(
            {
                "kind": {"type": "string", "enum": ["alias", "main_light", "zone"]},
                "device": {"type": "string", "description": "Kennung bei alias und main_light"},
                "alias": {"type": "string"},
                "zone": {"type": "string", "description": "Name der Audio-Zone"},
            },
            ["kind"],
        ),
    },
    {
        "name": "web_search",
        "description": (
            "Google-Suche für Fragen außerhalb der Haussteuerung, auch „google das“, „schau nach“ und "
            "zeitabhängige Fragen. value bzw. query ist die konkrete Frage, mit aufgelöstem Ort und Datum. "
            "Eine URL in der Frage wird mitgelesen. Liefert die gesprochene Antwort."
        ),
        "parameters_json_schema": _schema({"query": {"type": "string"}}, ["query"]),
    },
]

_OFFER_ACTION = _schema(
    {
        "device": {"type": "string", "description": "Kennung aus der Geräteliste"},
        "action": {"type": "string", "enum": ALL_ACTIONS},
        "value": {"type": "string"},
        "value2": {"type": "number"},
    },
    ["device", "action"],
)
OFFER_PROPERTY = {
    "type": "object",
    "description": (
        "Optionaler Vorschlag für eine naheliegende Folgeaktion. Wird erst nach einem Ja ausgeführt. "
        "question ist genau eine kurze Frage im Jarvis-Stil."
    ),
    "properties": {
        "question": {"type": "string", "description": "z. B. Soll ich außerdem die Beschattung im Wohnzimmer herunterfahren?"},
        "actions": {"type": "array", "items": _OFFER_ACTION},
    },
    "required": ["question", "actions"],
}

# Action tools carry the spoken confirmation, so a fully successful call needs no second model turn.
QUICK_TOOLS = ("control", "music", "announce", "timer", "remember", "rename", "automation", "lists")
REPLY_PROPERTY = {
    "type": "string",
    "description": (
        "Kurze gesprochene Bestätigung für den Erfolgsfall, ein Satz im Jarvis-Stil, ohne Kennungen. "
        "Formuliere sie als Ausführung („Ich dimme auf 30 Prozent“, „Die Rollos fahren runter“, „Gern, etwas gemütlicher“), "
        "nicht als bereits erreichten Zustand („ist an“, „erledigt“): das Gerät hat dann noch nichts gemeldet."
    ),
}
for _declaration in DECLARATIONS:
    if _declaration["name"] in QUICK_TOOLS:
        _declaration["parameters_json_schema"]["properties"]["reply"] = REPLY_PROPERTY
    if _declaration["name"] in ("control", "music"):
        _declaration["parameters_json_schema"]["properties"]["offer"] = OFFER_PROPERTY


def settled(name: str, args: dict, result: dict) -> bool:
    """True when an action tool fully succeeded and its reply can be spoken as is."""
    if name not in QUICK_TOOLS or "error" in result:
        return False
    if name == "timer" and args.get("action") != "set":
        return False
    if name in ("automation", "lists"):
        return bool(result.get("ok"))
    return not any(item.get("error") or item.get("status") for item in result.get("results") or [])


CONFIG_DECLARATION = {
    "name": "loxone_config",
    "description": (
        "Neue Logik, neue Bausteine oder Programmänderungen im offenen Loxone-Config-Projekt. "
        "Beschreibe die Aufgabe vollständig in einem Satz."
    ),
    "parameters_json_schema": _schema({"task": {"type": "string"}}, ["task"]),
}


class ToolRunner:
    def __init__(self, house: "House"):
        self.house = house
        self.search: Callable[[str, Turn], Awaitable[str]] | None = None
        self.config_task: Callable[[str, Turn], Awaitable[dict]] | None = None

    def declarations(self, config_available: bool) -> list[dict]:
        return persona.instructed(DECLARATIONS + ([CONFIG_DECLARATION] if config_available else []))

    async def run(self, name: str, args: dict, turn: Turn) -> dict:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"error": f"unbekanntes Werkzeug {name}"}
        if turn.from_web and not reads_only(name, args) and not _ASKS_TO_ACT.search(turn.text):
            log.warning("%s refused: only a web page asked for it", name)
            return {"error": "Nicht ausgeführt. Nach einer Websuche wird nur geschaltet oder gespeichert, was der Sprecher selbst verlangt hat. "
                             "Beantworte seine Frage."}
        try:
            result = await handler(args or {}, turn)
            if args and args.get("offer") and settled(name, args, result):
                turn.offer = self.offer(args["offer"], turn)
            return result
        except ActionError as exc:
            return {"error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            log.exception("tool %s failed", name)
            return {"error": f"{type(exc).__name__}: {exc}"[:300]}

    # ----------------------------------------------------------- automation
    async def _tool_automation(self, args: dict, turn: Turn) -> dict:
        agenda, catalog = self.house.agenda, self.house.catalog
        action = args.get("action")
        if action == "list":
            return {"rules": [{"id": r.id, "text": agenda.describe(r), "enabled": r.enabled} for r in agenda.list()]}
        if action in ("delete", "enable", "disable"):
            rule = agenda.get(str(args.get("id") or ""))
            if rule is None:
                raise ActionError("Diesen Ablauf gibt es nicht. Erst list aufrufen.")
            text = agenda.describe(rule)
            if action == "delete":
                agenda.remove(rule.id)
            else:
                agenda.set_enabled(rule.id, action == "enable")
            said = {"delete": "Gelöscht", "enable": "Wieder aktiv", "disable": "Angehalten"}[action]
            turn.done.append(f"Ablauf {said.lower()}: {text}")
            turn.final_text = f"{said}. {text}."
            return {"ok": True}
        if action != "create":
            raise ActionError("unbekannte Aktion")
        when = args.get("when") if isinstance(args.get("when"), dict) else {}
        kind = when.get("kind")
        days = [i for i, name in enumerate(("mo", "di", "mi", "do", "fr", "sa", "so")) if name in (when.get("days") or [])]
        trigger: dict = {"kind": kind}
        if kind == "time":
            trigger.update(at=when.get("at"), days=days)
        elif kind == "date":
            try:
                trigger["ts"] = self.house.timers.parse_at(str(when.get("at") or ""))
            except ValueError as exc:
                raise ActionError("Der Zeitpunkt fehlt, als Ortszeit in ISO 8601.") from exc
        elif kind == "sun":
            trigger.update(event={"sunrise": "up", "sunset": "down"}.get(when.get("event")), offset=when.get("offset_minutes") or 0, days=days)
        elif kind == "state":
            watched = catalog.get(str(when.get("device") or "").strip().upper())
            trigger.update(uuid=watched.uuid if watched else None, value=when.get("value"),
                           **{"is": when.get("state"), "for": int(float(when.get("for_minutes") or 0) * 60)})
        actions = []
        for item in args.get("actions") or []:
            entry = catalog.get(str(item.get("device") or "").strip().upper()) if isinstance(item, dict) else None
            if entry is None:
                raise ActionError("Ein Gerät dafür ist nicht freigegeben.")
            actions.append({"uuid": entry.uuid, "action": item.get("action"), "value": item.get("value"), "value2": item.get("value2")})
        try:
            rule = agenda.add(area=turn.area.id, trigger=trigger, actions=actions, say=str(args.get("say") or ""),
                              once=bool(args.get("once")), origin=turn.origin, lang=turn.lang)
        except RuleError as exc:
            raise ActionError(str(exc)) from exc
        turn.done.append(f"Ablauf {rule.title}")
        # What was really stored is what is confirmed, not what the model believes it asked for.
        turn.final_text = agenda.promise(rule)
        return {"ok": True, "rule": agenda.describe(rule)}

    # -------------------------------------------------------------- control
    async def _tool_control(self, args: dict, turn: Turn) -> dict:
        if turn.later:
            raise ActionError("Nicht sofort schalten: Der Satz nennt einen Zeitpunkt oder eine Bedingung. Nimm automation, "
                              "oder sag in einem Satz, was dafür fehlt.")
        catalog = self.house.catalog
        results: list[dict] = []
        critical: list[tuple[Entry, str, Any, Any]] = []
        wanted: list[tuple[Entry, str, Any, Any]] = []
        orders = _orders(args)
        if not orders:
            # Without this an empty order counts as carried out, and its confirmation is spoken.
            raise ActionError("Es wurde nichts geschaltet: actions ist leer. Jede Aktion braucht device und action.")
        for item in orders:
            device = str(item.get("device") or "").strip()
            action = str(item.get("action") or "").strip()
            entry = self.device(device)
            if entry is None:
                results.append({"device": device, "error": "nicht freigegeben oder unbekannt. Nur Kennungen aus der Geräteliste verwenden."})
                continue
            device = entry.short_id
            if action.casefold() == "bound":
                results.append({"device": device, "error": "Nur über die zugeordnete Sprechweise ausführbar."})
                continue
            verb, amount = catalog.normalize(entry, action, item.get("value"), self.house.miniserver.state)
            if entry.critical or freezing(entry, verb, amount):
                critical.append((entry, action, item.get("value"), item.get("value2")))
                continue
            wanted.append((entry, action, item.get("value"), item.get("value2")))
        results.extend(await self.execute_all(wanted, turn))
        for result in results:
            known = catalog.get(result.get("device") or "")
            if known is None or not known.allowed:
                continue  # The model made this one up. Nobody in the house would know "L99".
            if "error" in result:
                if known.name not in turn.failed_devices:
                    turn.failed_devices.append(known.name)
                if result.get("said"):
                    turn.reasons[known.name] = result["error"]
            elif known.name in turn.failed_devices:
                turn.failed_devices.remove(known.name)  # The corrected second attempt worked.
                turn.reasons.pop(known.name, None)
        if critical:
            if turn.pending is not None and turn.pending.kind == "control":
                critical = [*turn.pending.actions, *(order for order in critical if order not in turn.pending.actions)]
            turn.pending = Pending("control", self.question(critical, turn), critical, lang=turn.lang, person_id=turn.person_id)
            results.append(
                {
                    "status": "needs_confirmation",
                    "devices": [e.name for e, *_ in critical],
                    "hint": persona.named("Jarvis stellt die Frage selbst. Erst ein Ja führt es aus."),
                }
            )
        return {"results": results}

    def device(self, wanted: str) -> Entry | None:
        """A released device by its id, or by a name that only one device has."""
        catalog = self.house.catalog
        entry = catalog.get(wanted.strip().upper())
        if entry is not None:
            return entry if entry.allowed else None
        name = wanted.strip().casefold()
        found = [e for e in catalog.entries(only_allowed=True) if name and name in (e.name.casefold(), *(a.casefold() for a in e.aliases))]
        return found[0] if len(found) == 1 else None

    def question(self, orders: list[tuple[Entry, str, Any, Any]], turn: Turn) -> str:
        """ "Soll ich das Garagentor öffnen, Sir?" for what needs a yes."""
        house, de = self.house, turn.lang == "de"
        parts: dict[str, list[str]] = {}
        for entry, action, value, _ in orders:
            action, value = house.catalog.normalize(entry, action, value, house.miniserver.state)
            verb = (_VERBS if de else _VERBS_EN).get(action, "auslösen" if de else "trigger")
            if "{v}" in verb:
                verb = verb.format(v=str(value).removesuffix(".0").replace(".", ",") if de else value) if value not in (None, "") else ("einstellen" if de else "set")
            names = parts.setdefault(verb, [])
            if entry.name not in names:
                names.append(entry.name)
        joined = " und " if de else " and "
        what = joined.join(f"{joined.join(names)} {verb}" if de else f"{verb} {joined.join(names)}" for verb, names in parts.items())
        return house.phrases.pick("confirm_ask", turn.lang, anrede=house.coordinator._anrede(turn), wert=what, raum="")

    def offer(self, raw: Any, turn: Turn) -> Pending | None:
        """A suggested follow-up the speaker can accept with a plain yes. Only allowed, non-critical devices."""
        house = self.house
        if house.settings.get("brain.suggestions") == "off" or not isinstance(raw, dict):
            return None
        question = str(raw.get("question") or "").strip()
        actions: list[tuple[Entry, str, Any, Any]] = []
        for item in _orders(raw):
            entry = self.device(str(item.get("device") or ""))
            if entry is None:
                continue
            action, _ = house.catalog.normalize(entry, str(item.get("action", "")), item.get("value"), house.miniserver.state)
            if not entry.allowed or entry.critical or action not in ACTIONS.get(entry.type, ()):
                continue
            if house.coordinator.declined(turn.area.id, entry.uuid, action):
                continue
            actions.append((entry, action, item.get("value"), item.get("value2")))
        if not question or not actions:
            return None
        return Pending("offer", question, actions, lang=turn.lang, person_id=turn.person_id)

    async def execute_all(self, orders: list[tuple[Entry, str, Any, Any]], turn: Turn | None) -> list[dict]:
        """Several orders at once, one result per order in the same sequence. Never raises for a single device."""
        slots = asyncio.Semaphore(PARALLEL_ORDERS)

        async def one(entry: Entry, action: str, value: Any, value2: Any) -> dict:
            async with slots:
                try:
                    return await self.execute(entry, action, value, value2, turn)
                except Exception as exc:  # noqa: BLE001
                    if not isinstance(exc, (ValueError, RuntimeError)):
                        log.exception("order for %s failed", entry.short_id)
                    return {"device": entry.short_id, "error": str(exc) or type(exc).__name__, "raised": True,
                            "said": isinstance(exc, ActionError) and not isinstance(exc, NotConnected)}

        unique: list[tuple] = []
        place = []
        for order in orders:
            key = (order[0].uuid, order[1], str(order[2]), str(order[3]))
            if key not in unique:
                unique.append(key)
                place.append((key, order))
        done = await asyncio.gather(*(one(*order) for _, order in place))
        by_key = {key: result for (key, _), result in zip(place, done)}
        return [by_key[order[0].uuid, order[1], str(order[2]), str(order[3])] for order in orders]

    async def execute(self, entry: Entry, action: str, value: Any, value2: Any, turn: Turn | None) -> dict:
        house = self.house
        current = house.catalog.get(entry.short_id)
        if current is None or not current.allowed or current.uuid != entry.uuid or current.type != entry.type or current.critical != entry.critical:
            return {"device": entry.short_id, "error": "Gerätefreigabe hat sich geändert. Bitte neu beauftragen."}
        entry = current
        state = house.miniserver.state
        action, value = house.catalog.normalize(entry, action, value, state)
        if (
            turn is not None
            and turn.hold_scene
            and not turn.release_scene
            and action == "scene"
            and turn.hold_scene.casefold() in str(value or "").casefold()
        ):
            return {"device": entry.short_id, "error": "Der Auftrag wartet noch auf die Reaktion zum Hinweis."}
        if turn is not None and any(e.uuid == entry.uuid and a == action and str(v) == str(value) for e, a, v in turn.actions):
            # The model asked for the same order again. A second pulse would toggle a push button back.
            return {"device": entry.short_id, "ok": True, "feedback": "ack_only", "hinweis": "bereits ausgeführt, nicht erneut gesendet"}
        if turn is not None and turn.rehearsal is not None:
            house.catalog.commands(entry, action, value, value2, state)
            turn.rehearsal.append({"uuid": entry.uuid, "action": action, "value": value, "value2": value2})
            turn.done.append(entry.name)
            turn.actions.append((entry, action, value))
            return {"device": entry.short_id, "ok": True}
        mark("target", entry.short_id)
        commands = house.catalog.commands(entry, action, value, value2, state)
        before = undo.former(house, entry, action)
        started = time.monotonic()
        for uuid, cmd in commands:
            reply = await self._send(uuid, cmd)
            if not reply.ok:
                return {"device": entry.short_id, "error": f"Miniserver meldet Code {reply.code}"}
        if (last := undo.record(turn)) is not None:
            last.devices.setdefault((entry.short_id, entry.uuid), before)
        silent = None
        if turn is not None and turn.origin != "live":
            silent = lambda name, area=turn.area, lang=turn.lang: house.device_silent(area, name, lang)  # noqa: E731
        if action == "set" and entry.type in ("Slider", "ValueSelector", "UpDownAnalog"):
            value = commands[-1][1]  # The block cuts a value to its limits. What is said has to be what was sent.
        reported = house.feedback.accepted(entry, action, value, started, commands[-1][1], on_silent=silent)
        if turn is not None and turn.session is not None and entry.short_id not in turn.session.last_targets:
            turn.session.last_targets.append(entry.short_id)
            turn.session.targets_speaker = turn.person_id
        if turn is not None and not reported:
            turn.awaiting_state = True
        label = f"{entry.name}: {action}" + (f" {value}" if value not in (None, "") else "")
        if turn is not None:
            turn.done.append(label)
            turn.said.append(spoken_action(entry.name, action, value, turn.lang))
            turn.actions.append((entry, action, value))
        elapsed_ms = round((time.monotonic() - started) * 1000)
        house.events.log("action", label, f"{entry.room or entry.name} · Miniserver {elapsed_ms} ms")
        return {"device": entry.short_id, "ok": True, "feedback": "reported" if reported else "ack_only"}

    async def _send(self, uuid: str, cmd: str):
        """One retry when the Miniserver connection was just lost and comes straight back."""
        miniserver = self.house.miniserver
        try:
            return await miniserver.command(uuid, cmd)
        except NotConnected:
            for _ in range(10):
                await asyncio.sleep(0.2)
                if miniserver.connected:
                    return await miniserver.command(uuid, cmd)
            raise ActionError("Miniserver gerade nicht verbunden") from None

    # ---------------------------------------------------------------- music
    def _target_areas(self, names: list[str] | None, turn: Turn) -> list[Area]:
        """Bereiche or Loxone audio zones by name; a zone without a Bereich still plays."""
        if not names:
            return [turn.area]
        if any(str(n).strip().lower() in ("alle", "all", "überall", "everywhere", "haus") for n in names):
            return self._all_zone_targets()
        found: list[Area] = []
        for name in names:
            area = self.house.areas.find(str(name))
            if area is None or not area.zone_uuid:
                zone = find_zone(self.house.miniserver.structure.zones(), str(name))
                if zone is not None:
                    area = self._zone_target(zone)
            if area is None:
                known = ", ".join(z.name for z in self.house.miniserver.structure.zones()) or "keine"
                raise ActionError(f"'{name}' gibt es weder als Bereich noch als Audio-Zone. Audio-Zonen: {known}")
            duplicate = any(a.id == area.id or (area.zone_uuid and a.zone_uuid == area.zone_uuid) for a in found)
            if not duplicate:
                found.append(area)
        return found

    def _zone_target(self, zone) -> Area:
        for area in self.house.areas.list():
            if area.zone_uuid == zone.uuid:
                return area
        return Area(f"zone:{zone.uuid}", zone.name, zone.uuid, None, [zone.room] if zone.room else [])

    def _all_zone_targets(self) -> list[Area]:
        return [self._zone_target(zone) for zone in self.house.miniserver.structure.zones()]

    async def _tool_music(self, args: dict, turn: Turn) -> dict:
        if turn.later:
            raise ActionError("Musik lässt sich nicht für später einrichten. Sag das in einem Satz.")
        house = self.house
        action = args.get("action")
        value = args.get("value")
        cmd = {"play": "play", "pause": "pause", "next": "next", "previous": "prev", "louder": "volUp", "quieter": "volDown"}.get(action)
        if action == "volume":
            level = _number(value)
            if level is None:
                raise ActionError("Lautstärke fehlt")
            cmd = f"volume/{max(0, min(100, round(level)))}"
        if cmd is None and action not in ("favorite", "search"):
            raise ActionError("unbekannte Musikaktion")

        async def one(area: Area) -> dict:
            zone = house.zone_of(area)
            if zone is None:
                return {"area": area.name, "error": "keine Audio-Zone zugeordnet"}
            title = None
            if action == "favorite":
                await house.play_favorite(zone, value)
            elif action == "search":
                title = await house.play_query(zone, str(value or ""))
            else:
                reply = await house.miniserver.command(zone.uuid, cmd)
                if not reply.ok:
                    return {"area": area.name, "error": f"Code {reply.code}"}
            turn.done.append(f"Musik {title or action} {area.name}")
            return {"area": area.name, "ok": True, **({"title": title} if title else {})}

        done = []
        for area in self._target_areas(args.get("areas"), turn):
            try:
                done.append(await one(area))
            except Exception as exc:  # noqa: BLE001  one room that fails does not keep the others silent
                if not isinstance(exc, (ValueError, RuntimeError)):
                    log.exception("music in %s failed", area.name)
                done.append({"area": area.name, "error": (str(exc) or type(exc).__name__)[:200]})
        return {"results": done}

    # ------------------------------------------------------------- announce
    async def _tool_announce(self, args: dict, turn: Turn) -> dict:
        text = str(args.get("text", "")).strip()
        if not text:
            raise ActionError("Text fehlt")
        areas = [a for a in self._target_areas(args.get("areas"), turn) if a.zone_uuid]
        if not areas:
            raise ActionError("Kein Bereich mit Audio-Zone gefunden")
        here = turn.area.zone_uuid
        elsewhere = [a for a in areas if a.zone_uuid != here]
        if elsewhere:
            self.house.background(self.house.speech.say(text, turn.lang, elsewhere), "announce")
        # The room that is already listening hears this as the normal answer, not as "Sehr wohl".
        if any(a.zone_uuid == here for a in areas) or not elsewhere:
            turn.final_text = text
        turn.done.append("Durchsage: " + ", ".join(a.name for a in areas))
        return {"ok": True, "areas": [a.name for a in areas]}

    # ---------------------------------------------------------------- timer
    async def _tool_timer(self, args: dict, turn: Turn) -> dict:
        timers = self.house.timers
        action = args.get("action")
        if action == "list":
            items = timers.list(turn.area.id)
            return {"timers": [{"label": t["label"], "kind": t["kind"], "due": timers.describe(t)} for t in items]}
        if action == "cancel":
            count = timers.cancel(bereich_id=turn.area.id, label=args.get("label") or None, planned=False)
            if count:
                turn.done.append(f"Timer gelöscht: {args.get('label') or count}")
            return {"cancelled": count}
        kind = args.get("kind") or "timer"
        seconds = _number(args.get("seconds"))
        if seconds is not None and seconds != 0:
            if seconds < 0:
                raise ActionError("Die Dauer liegt in der Vergangenheit.")
            due = time.time() + max(1, seconds)
        elif args.get("at"):
            try:
                due = timers.parse_at(str(args["at"]))
            except ValueError as exc:
                raise ActionError("Der Zeitpunkt ist unklar, als Ortszeit in ISO 8601 angeben.") from exc
            if due <= time.time():
                raise ActionError("Dieser Zeitpunkt ist schon vorbei. Ist der nächste Tag gemeint?")
        else:
            raise ActionError("Dauer oder Zeitpunkt fehlt")
        timer = timers.add(
            kind=kind,
            due_at=due,
            label=str(args.get("label") or ("Timer" if kind == "timer" else "Erinnerung")),
            text=str(args.get("message") or ""),
            bereich_id=turn.area.id,
            lang=turn.lang,
            origin=turn.origin,
        )
        turn.done.append(f"{kind} {timer['label']}")
        return {"ok": True, "due": timers.describe(timer)}

    # ------------------------------------------------------------- remember
    async def _tool_remember(self, args: dict, turn: Turn) -> dict:
        note = str(args.get("note", "")).strip()[:300]
        if not note:
            raise ActionError("Notiz fehlt")
        household = self.house.household
        if args.get("forget"):
            gone = household.forget(turn, note)
            if gone is None:
                raise ActionError("Dazu gibt es keine eindeutige Notiz.")
            turn.done.append(f"Notiz gelöscht: {gone}")
            return {"ok": True, "forgotten": gone}
        personal = args.get("scope") == "person" and bool(turn.person_id)
        if not household.remember(turn, note, personal=personal):
            raise ActionError("Das Notizbuch ist voll. Alte Notizen lassen sich auf der KI-Seite löschen.")
        turn.done.append(f"Notiz: {note}")
        return {"ok": True, "stored_as": "person" if personal else "household"}

    # ---------------------------------------------------------- lists, past
    async def _tool_lists(self, args: dict, turn: Turn) -> dict:
        lists, name = self.house.lists, list_name(str(args.get("list") or ""))
        action = args.get("action")
        if action == "show":
            return {"list": name, "items": [row["text"] for row in lists.items(name)], "lists": lists.names()}
        items = [str(i) for i in args.get("items") or [] if str(i).strip()][:50]
        if not items:
            raise ActionError("Einträge fehlen")
        if action == "add":
            added, known = lists.add(name, items)
        elif action == "remove":
            found = [row for i in items if (row := lists.find(name, i)) is not None]
            added, known = [row["text"] for row in found if lists.remove(row["id"])], []
            if not added:
                raise ActionError(f"Das steht nicht auf der {name}.")
        else:
            raise ActionError("unbekannte Aktion")
        self.house.events.publish({"type": "lists"})
        turn.done.append(f"{name}: {', '.join(added) or 'unverändert'}")
        return {"ok": True, "list": name, "added" if action == "add" else "removed": added, "already_there": known}

    async def _tool_history(self, args: dict, turn: Turn) -> dict:
        house = self.house
        entry = house.catalog.get(str(args.get("device") or "").strip().upper())
        if entry is None or not entry.allowed:
            raise ActionError("Gerät nicht freigegeben")
        hours = max(1, min(336, int(args.get("hours") or 336)))
        now = time.time()
        changes = house.history.changes(entry.uuid, now - hours * 3600)
        clock = lambda ts: datetime.fromtimestamp(ts, house.settings.tz).strftime("%a %d.%m. %H:%M")  # noqa: E731
        numbers = [(c.number, c.ts) for c in changes if c.number is not None]
        if numbers:
            low, high = min(numbers), max(numbers)
            return {"device": entry.name, "readings": len(numbers), "since": clock(numbers[0][1]), "lowest": f"{low[0]:g} ({clock(low[1])})",
                    "highest": f"{high[0]:g} ({clock(high[1])})", "average": round(sum(n for n, _ in numbers) / len(numbers), 1)}
        events = [f"{clock(c.ts)} {'spätestens ' if c.late else ''}{c.value}" for c in changes]
        return {"device": entry.name, "events": events[-40:], "count": len(events)} if events else {
            "device": entry.name, "events": [], "hinweis": "In diesem Zeitraum keine Änderung aufgezeichnet."}

    # --------------------------------------------------------------- rename
    async def _tool_rename(self, args: dict, turn: Turn) -> dict:
        house = self.house
        kind = args.get("kind")
        if kind in ("alias", "main_light"):
            entry = house.catalog.get(str(args.get("device", "")))
            if entry is None or not entry.allowed:
                raise ActionError("Gerät nicht freigegeben")
            if kind == "alias":
                alias = str(args.get("alias", "")).strip()
                if not alias:
                    raise ActionError("Sprechweise fehlt")
                house.catalog.add_alias(entry.short_id, alias)
                house.events.log("mapping", f"{entry.name} heißt auch „{alias}“")
                return {"ok": True}
            house.areas.update(turn.area.id, main_light=entry.short_id)
            house.events.log("mapping", f"Hauptlicht {turn.area.name}: {entry.name}")
            return {"ok": True}
        if kind == "zone":
            wanted = str(args.get("zone", "")).strip().lower()
            for zone in house.catalog.zones():
                if zone["name"].lower() == wanted or wanted in zone["name"].lower():
                    house.areas.update(turn.area.id, zone_uuid=zone["uuid"])
                    house.events.log("mapping", f"Zone {turn.area.name}: {zone['name']}")
                    return {"ok": True}
            raise ActionError("Zone nicht gefunden")
        raise ActionError("unbekannte Art")

    # --------------------------------------------------------------- search
    async def _tool_web_search(self, args: dict, turn: Turn) -> dict:
        if self.search is None:
            raise ActionError("Suche nicht verfügbar")
        turn.from_web = True
        answer = await self.search(str(args.get("query", "")), turn)
        turn.final_text = answer
        return {"answer": answer}

    # --------------------------------------------------------------- config
    async def _tool_loxone_config(self, args: dict, turn: Turn) -> dict:
        if self.config_task is None:
            raise ActionError("Loxone Config ist nicht verbunden")
        return await self.config_task(str(args.get("task", "")), turn)


# What a critical device is asked about: "Soll ich Garagentor öffnen?"
_VERBS = {"open": "öffnen", "close": "schließen", "stop": "anhalten", "arm": "scharf schalten", "arm_home": "scharf schalten",
          "disarm": "unscharf schalten", "on": "einschalten", "off": "ausschalten", "press": "auslösen", "dim": "auf {v} Prozent stellen",
          "position": "auf {v} Prozent stellen", "temperature": "auf {v} Grad stellen", "up": "hochfahren", "down": "herunterfahren",
          "quit": "quittieren", "scene": "auf {v} stellen", "set": "auf {v} stellen", "select": "auf {v} stellen"}
_VERBS_EN = {"open": "open", "close": "close", "stop": "stop", "arm": "arm", "arm_home": "arm", "disarm": "disarm", "on": "switch on",
             "off": "switch off", "press": "trigger", "up": "raise", "down": "lower", "quit": "acknowledge"}


def _orders(args: dict) -> list[dict]:
    """The actions of a call, also when the model wrote a single one, or the list as text."""
    raw = args.get("actions")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if isinstance(raw, dict):
        raw = [raw]
    if raw is None and args.get("device") and args.get("action"):
        raw = [args]
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, (list, tuple)) else []


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]", "", (text or "").lower())


def find_zone(zones: list, name: str):
    """An audio zone by its name or its room, exact first, then contained either way."""
    wanted = _key(re.sub(r"^(im|in der|in dem|in|am|auf der|auf dem)\s+", "", name.strip().lower()))
    if not wanted:
        return None
    for zone in zones:
        if wanted in (_key(zone.name), _key(zone.room or "")):
            return zone
    for zone in zones:
        names = [_key(zone.name), _key(zone.room or "")]
        if any(n and len(wanted) >= 3 and (wanted in n or n in wanted) for n in names):
            return zone
    return None
