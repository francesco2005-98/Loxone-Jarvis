"""Standing orders of the household: at a time, with the sun, or when something in the house changes.

"Werktags um halb sieben die Rollos hoch", "Bei Sonnenuntergang das Gartenlicht an", "Sag Bescheid, wenn das
Garagentor länger als zehn Minuten offen ist." A rule holds a trigger and what to do: speak a sentence, send
fixed orders to enabled devices, or both.

Rules never touch a gate, an alarm or any other device behind the spoken confirmation. That is checked when a
rule is made and again each time it runs, because the enabling of a device can change in between.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from . import persona
from .brain import saying, when
from .db import dumps, loads
from .location import sun_times
from .loxone.catalog import ACTIONS, MOOD_OFF, ActionError, _unit

if TYPE_CHECKING:
    from .house import House
    from .loxone.catalog import Entry

log = logging.getLogger(__name__)

# A moment missed because the server was off is only made up for this long.
GRACE_S = 300.0
MAX_RULES = 100
# A rule that sets itself off ("Licht an" switches the light its own trigger watches) is paused.
RUNAWAY = (6, 600.0)
# A value that hovers around its limit counts again only after it moved back by this much.
HYSTERESIS = 0.3
DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
_VALUE_KEY = {"IRoomControllerV2": "tempActual", "InfoOnlyAnalog": "value", "Meter": "actual", "Slider": "value",
              "UpDownAnalog": "value", "ValueSelector": "value"}
_ACTIVE = {"Switch", "Pushbutton", "InfoOnlyDigital", "PresenceDetector"}
_OPENS = {"Window", "Gate", "WindowMonitor", "Jalousie", "InfoOnlyDigital"}
_SWITCHES = _ACTIVE | {"TimedSwitch", "Dimmer", "EIBDimmer", "LightControllerV2", "ColorPickerV2", "Meter", "InfoOnlyAnalog"}
_OPEN_TEXT = re.compile(r"offen|geöffnet|\bauf\b|open", re.I)


class RuleError(ValueError):
    """Why a rule cannot be made, in words that can be spoken."""


@dataclass
class Rule:
    id: str
    area: str | None
    title: str
    trigger: dict
    actions: list[dict] = field(default_factory=list)
    say: str = ""
    once: bool = False
    enabled: bool = True
    origin: str = ""
    lang: str = "de"
    created_at: float = 0.0
    fired_at: float | None = None
    # A "longer than" rule already ran and its condition has been true ever since.
    holding: bool = False
    # Switched on again at this moment: what was due before does not count as missed.
    since: float = 0.0


# --------------------------------------------------------------- conditions
def conditions(entry: "Entry") -> tuple[str, ...]:
    """What can be watched on this kind of block."""
    found: tuple[str, ...] = ()
    if entry.type in _OPENS:
        found += ("open", "closed")
    if entry.type in _SWITCHES:
        found += ("on", "off")
    if entry.type in _VALUE_KEY:
        found += ("above", "below")
    return found


def holds(house: "House", entry: "Entry", what: str, limit: float | None = None) -> bool | None:
    """Whether the condition is met right now. None while the house has not reported a value."""
    state = lambda key: house.miniserver.state(entry.uuid, key)  # noqa: E731
    if what in ("above", "below"):
        value = _float(state(_VALUE_KEY.get(entry.type, "value")))
        if value is None or limit is None:
            return None
        return value > limit if what == "above" else value < limit
    if what == "closed" and entry.type == "Jalousie":
        # A blind halfway is neither open nor closed.
        position = _float(state("position"))
        return None if position is None else position >= 0.98
    if what in ("open", "closed"):
        opened = _opened(house, entry, state)
        return opened if opened is None or what == "open" else not opened
    lit = _lit(house, entry, state)
    return lit if lit is None or what == "on" else not lit


def _opened(house: "House", entry: "Entry", state) -> bool | None:
    if entry.type == "WindowMonitor":
        counts = [_float(state(key)) for key in ("numOpen", "numTilted")]
        return None if all(c is None for c in counts) else any((c or 0) > 0 for c in counts)
    if entry.type == "InfoOnlyDigital":
        active = _float(state("active"))
        if active is None:
            return None
        control = house.miniserver.structure.controls.get(entry.uuid)
        texts = (control.details.get("text") if control else None) or {}
        # Door contacts report either way round. The texts in Loxone Config say which state means open.
        inverted = bool(_OPEN_TEXT.search(str(texts.get("off") or ""))) and not _OPEN_TEXT.search(str(texts.get("on") or ""))
        return (active > 0) != inverted
    position = _float(state("position"))
    if position is None:
        return None
    # A blind reports how far it is closed, a window or gate how far it is open.
    return position <= 0.02 if entry.type == "Jalousie" else position > 0.02


def _master(house: "House", entry: "Entry"):
    """The block with the overall level of a light controller."""
    return house.miniserver.structure.child(entry.uuid, "/masterValue") if entry.type == "LightControllerV2" else None


def _lit(house: "House", entry: "Entry", state) -> bool | None:
    if entry.type in _ACTIVE:
        active = _float(state("active"))
        return None if active is None else active > 0
    if entry.type == "TimedSwitch":
        delay = _float(state("deactivationDelay"))
        return None if delay is None else delay != 0
    if entry.type in ("Dimmer", "EIBDimmer"):
        position = _float(state("position"))
        return None if position is None else position > 0
    if entry.type == "LightControllerV2":
        raw = state("activeMoods")
        try:
            ids = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return None
        if ids == [] and (master := _master(house, entry)) is not None:
            # Dimmed by hand: no mood is active, the light is on all the same.
            level = _float(house.miniserver.state(master.uuid, "position"))
            return False if level is None else level > 0
        return None if not isinstance(ids, list) else bool(set(ids) - {MOOD_OFF})
    if entry.type == "ColorPickerV2":
        color = state("color")
        match = re.match(r"(hsv|temp)\(\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?", str(color or ""))
        return None if not match else float(match[4] or 0) > 0 if match[1] == "hsv" else float(match[2]) > 0
    # A meter or power reading: a few watts of standby still count as off.
    value = _float(state(_VALUE_KEY.get(entry.type, "value")))
    return None if value is None else value > 0.01


def value_unit(house: "House", entry: "Entry") -> str:
    """ "kW", "°C", "%" or "" as Loxone Config shows this reading."""
    if entry.type == "IRoomControllerV2":
        return "°"
    control = house.miniserver.structure.controls.get(entry.uuid)
    details = (control.details if control else None) or {}
    return _unit(details.get("actualFormat" if entry.type == "Meter" else "format"))


def limit_text(house: "House", entry: "Entry", value: float) -> str:
    """ "21,5 Grad", "3 Kilowatt": a limit with its unit, to be spoken."""
    unit = value_unit(house, entry)
    if "°" in unit or "temperatur" in entry.name.casefold():
        unit = "Grad"
    unit = {"kw": "Kilowatt", "w": "Watt", "%": "Prozent", "lx": "Lux"}.get(unit.lower(), unit)
    return f"{value:g} {unit}".strip().replace(".", ",")


def _margin(house: "House", entry: "Entry", limit: float) -> float:
    """How far a value has to move back before it counts again: 0.3 degrees, otherwise a twentieth of the limit."""
    if limit_text(house, entry, 0).endswith("Grad"):
        return HYSTERESIS
    return max(0.01, abs(limit) * 0.05)


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


# ------------------------------------------------------------------- engine
class Agenda:
    def __init__(self, house: "House"):
        self.house = house
        self._db = house.db
        self._rules: dict[str, Rule] = {}
        self._watched: dict[str, set[str]] = {}
        self._truth: dict[str, bool | None] = {}
        self._waiting: dict[str, asyncio.TimerHandle] = {}
        self._settling: set[str] = set()
        self._runs: dict[str, deque[float]] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._synced: float | None = None
        self._reload()
        house.miniserver.on_states(self.changed)

    # -------------------------------------------------------------- storage
    def _reload(self) -> None:
        self._rules = {row["id"]: Rule(
            id=row["id"], area=row["area"], title=row["title"], trigger=loads(row["spec"], {}), actions=loads(row["actions"], []),
            say=row["say"], once=bool(row["once"]), enabled=bool(row["enabled"]), origin=row["origin"], lang=row["lang"],
            created_at=row["created_at"], fired_at=row["fired_at"], holding=bool(row["holding"]),
        ) for row in self._db.all("SELECT * FROM rules ORDER BY created_at")}
        self._index()

    def _index(self) -> None:
        self._watched = {}
        for rule in self._rules.values():
            if rule.trigger.get("kind") != "state" or not rule.enabled:
                continue
            for uuid_ in filter(None, (rule.trigger.get("uuid"), (rule.trigger.get("and") or {}).get("uuid"))):
                control = self.house.miniserver.structure.controls.get(uuid_)
                entry = self._entry(uuid_)
                states = list(control.states.values()) if control else []
                if control and entry is not None and entry.type == "Jalousie":
                    states = [control.states.get("position")]  # Slats turning say nothing about open or closed.
                elif entry is not None and (master := _master(self.house, entry)) is not None:
                    states.append(master.states.get("position"))
                for state_id in states:
                    if isinstance(state_id, str):
                        self._watched.setdefault(state_id, set()).add(rule.id)

    def list(self, area_id: str | None = None) -> list[Rule]:
        return [r for r in self._rules.values() if area_id is None or r.area == area_id]

    def get(self, rule_id: str) -> Rule | None:
        return self._rules.get(rule_id)

    def add(self, *, area: str | None, trigger: dict, actions: list[dict] | None = None, say: str = "", once: bool = False,
            title: str = "", origin: str = "", lang: str = "de") -> Rule:
        """Store a rule after checking every part of it. RuleError says what is wrong."""
        trigger = self.check_trigger(trigger)
        checked = [self.check_action(item) for item in actions or []]
        say = re.sub(r"\s+", " ", say or "").strip()[:300]
        if not checked and not say:
            raise RuleError("Es fehlt, was dann geschehen soll.")
        if len(self._rules) >= MAX_RULES:
            raise RuleError("Es sind schon hundert Abläufe eingerichtet. Bitte erst einen löschen.")
        rule = Rule(id=uuid.uuid4().hex[:10], area=area, title="", trigger=trigger, actions=checked, say=say,
                    once=once or trigger["kind"] == "date", origin=origin, lang=lang, created_at=time.time())
        rule.title = (title.strip() or self.describe(rule))[:200]
        self._db.execute(
            "INSERT INTO rules(id, area, title, spec, actions, say, once, enabled, origin, lang, created_at) VALUES(?,?,?,?,?,?,?,1,?,?,?)",
            (rule.id, area, rule.title, dumps(trigger), dumps(checked), say, int(rule.once), origin, lang, rule.created_at))
        self._rules[rule.id] = rule
        self._index()
        self._watch_from_now(rule)
        self._wake.set()
        self.house.events.log("agenda", f"Neuer Ablauf: {rule.title}")
        self._publish()
        return rule

    def remove(self, rule_id: str) -> bool:
        rule = self._rules.pop(rule_id, None)
        self._db.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
        self._forget(rule_id)
        self._index()
        self._wake.set()
        self._publish()
        return rule is not None

    def restore(self, rule: Rule) -> bool:
        """Put a removed rule back, as it was."""
        if rule.id in self._rules or (rule.trigger["kind"] == "date" and rule.trigger["ts"] <= time.time()):
            return False
        self._db.execute(
            "INSERT INTO rules(id, area, title, spec, actions, say, once, enabled, origin, lang, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (rule.id, rule.area, rule.title, dumps(rule.trigger), dumps(rule.actions), rule.say, int(rule.once), int(rule.enabled),
             rule.origin, rule.lang, rule.created_at))
        rule.since = time.time()
        self._rules[rule.id] = rule
        self._index()
        self._watch_from_now(rule)
        self._wake.set()
        self._publish()
        return True

    def set_enabled(self, rule_id: str, enabled: bool) -> Rule:
        rule = self._rules[rule_id]
        rule.enabled = enabled
        rule.since = time.time()
        self._db.execute("UPDATE rules SET enabled = ? WHERE id = ?", (int(enabled), rule_id))
        self._forget(rule_id)
        self._hold(rule, False)
        self._index()
        if enabled:
            self._watch_from_now(rule)
        self._wake.set()
        self._publish()
        return rule

    def _publish(self) -> None:
        self.house.events.publish({"type": "agenda"})

    # ----------------------------------------------------------- validation
    def check_trigger(self, trigger: dict) -> dict:
        kind = trigger.get("kind")
        days = sorted({int(d) for d in trigger.get("days") or range(7) if 0 <= int(d) <= 6})
        if kind == "time":
            match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(trigger.get("at") or ""))
            if not match or int(match[1]) > 23 or int(match[2]) > 59:
                raise RuleError("Die Uhrzeit fehlt.")
            return {"kind": "time", "at": f"{int(match[1]):02d}:{match[2]}", "days": days}
        if kind == "date":
            ts = _float(trigger.get("ts"))
            if ts is None or ts <= time.time():
                raise RuleError("Der Zeitpunkt liegt in der Vergangenheit.")
            if ts > time.time() + 366 * 86400:
                raise RuleError("Der Zeitpunkt liegt mehr als ein Jahr entfernt.")
            return {"kind": "date", "ts": ts}
        if kind == "sun":
            if self.house.settings.get("house.lat") is None or self.house.settings.get("house.lon") is None:
                raise RuleError("Dafür muss ich wissen, wo das Haus steht. Der Standort lässt sich auf der Übersicht eintragen.")
            offset = int(trigger.get("offset") or 0)
            if trigger.get("event") not in ("up", "down") or abs(offset) > 240:
                raise RuleError("Mit dem Sonnenstand passt etwas nicht.")
            return {"kind": "sun", "event": trigger["event"], "offset": offset, "days": days}
        if kind == "state":
            entry = self._entry(trigger.get("uuid"))
            what = trigger.get("is")
            if entry is None or not entry.allowed:
                raise RuleError("Dieses Gerät ist nicht freigegeben.")
            if what not in conditions(entry):
                raise RuleError(f"{entry.name} meldet dafür keinen passenden Zustand.")
            seconds = max(0, min(24 * 3600, int(trigger.get("for") or 0)))
            limit = _float(trigger.get("value"))
            if what in ("above", "below") and limit is None:
                raise RuleError("Der Grenzwert fehlt.")
            second = self._check_second(trigger["and"]) if trigger.get("and") else None
            return {"kind": "state", "uuid": entry.uuid, "is": what, "for": seconds,
                    **({"value": limit} if what in ("above", "below") else {}), **({"and": second} if second else {})}
        raise RuleError("Der Auslöser fehlt.")

    def _check_second(self, second: dict) -> dict:
        """The part after "und": another device, or whether it is dark. Both have to be true at the same moment."""
        if second.get("sun") in ("dark", "light"):
            if self.house.settings.get("house.lat") is None or self.house.settings.get("house.lon") is None:
                raise RuleError("Dafür muss ich wissen, wo das Haus steht. Der Standort lässt sich auf der Übersicht eintragen.")
            return {"sun": second["sun"]}
        checked = self.check_trigger({**second, "kind": "state", "for": 0, "and": None})
        return {k: v for k, v in checked.items() if k in ("uuid", "is", "value")}

    def dark(self) -> bool | None:
        """Whether the sun is down right now. None without a location."""
        lat, lon = self.house.settings.get("house.lat"), self.house.settings.get("house.lon")
        if lat is None or lon is None:
            return None
        now = datetime.now(self.house.settings.tz)
        rise, sets = sun_times(lat, lon, now.date(), now.tzinfo)
        return None if rise is None or sets is None else not rise <= now <= sets

    def check_action(self, item: dict) -> dict:
        house = self.house
        entry = self._entry(item.get("uuid"))
        if entry is None or not entry.allowed:
            raise RuleError("Ein Gerät dafür ist nicht freigegeben.")
        if entry.critical or entry.group in ("gate", "alarm"):
            raise RuleError(f"{entry.name} schalte ich nie von allein. Tore und Alarm brauchen immer ein gesprochenes Ja.")
        action, value = house.catalog.normalize(entry, item.get("action", ""), item.get("value"), house.miniserver.state)
        if action not in ACTIONS.get(entry.type, ()):
            raise RuleError(f"{entry.name} kann das nicht.")
        try:
            house.catalog.commands(entry, action, value, item.get("value2"), house.miniserver.state)
        except ActionError as exc:
            raise RuleError(str(exc)) from exc
        return {"uuid": entry.uuid, "action": action, "value": value, "value2": item.get("value2")}

    def _entry(self, uuid_: str | None) -> "Entry | None":
        return self.house.catalog.find(uuid_)

    # ----------------------------------------------------------------- time
    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="agenda")

    async def stop(self) -> None:
        for handle in self._waiting.values():
            handle.cancel()
        self._waiting.clear()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        while True:
            self._wake.clear()
            delay = 30.0
            try:
                now = time.time()
                for rule in list(self._rules.values()):
                    due = self.next_due(rule, now)
                    if due is not None and due <= now:
                        self.fire(rule, due)
                    elif due is not None:
                        delay = min(delay, due - now)
            except Exception:  # noqa: BLE001
                log.exception("agenda could not be read")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=max(0.05, delay))
            except asyncio.TimeoutError:
                pass

    def next_due(self, rule: Rule, now: float) -> float | None:
        """The next moment this rule runs: at most GRACE_S in the past, and never one it already ran at."""
        if not rule.enabled:
            return None
        after = max(now - GRACE_S, rule.fired_at or 0.0, rule.created_at, rule.since)
        spec = rule.trigger
        if spec["kind"] == "date":
            if spec["ts"] <= max(now - GRACE_S, rule.since):
                self.house.events.log("agenda", f"Ablauf verpasst: {rule.title}", f"{persona.name()} war nicht in Betrieb oder der Ablauf angehalten")
                self.remove(rule.id)
                return None
            return spec["ts"]
        if spec["kind"] not in ("time", "sun"):
            return None
        tz = self.house.settings.tz
        day = datetime.fromtimestamp(after, tz).date() - timedelta(days=1)
        for _ in range(10):
            moment = self._moment(spec, day, tz)
            if moment is not None and moment.weekday() in spec["days"] and moment.timestamp() > after:
                return moment.timestamp()
            day += timedelta(days=1)
        return None

    def on_day(self, rule: Rule, day, begin: float) -> float | None:
        """When this rule runs on that day, not before begin. Conditions have no time and are left out."""
        spec, tz = rule.trigger, self.house.settings.tz
        if not rule.enabled:
            return None
        if spec["kind"] == "date":
            moment = datetime.fromtimestamp(spec["ts"], tz)
        elif spec["kind"] in ("time", "sun") and day.weekday() in spec["days"]:
            moment = self._moment(spec, day, tz)
        else:
            return None
        if moment is None or moment.date() != day or moment.timestamp() < begin:
            return None
        # A one-time order runs at its next moment only, not again tomorrow.
        return None if rule.once and self.next_due(rule, time.time()) != moment.timestamp() else moment.timestamp()

    def _moment(self, spec: dict, day, tz) -> datetime | None:
        if spec["kind"] == "time":
            hour, minute = (int(part) for part in spec["at"].split(":"))
            return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        lat, lon = self.house.settings.get("house.lat"), self.house.settings.get("house.lon")
        if lat is None or lon is None:
            return None
        rise, sets = sun_times(lat, lon, day, tz)
        moment = rise if spec["event"] == "up" else sets
        return moment + timedelta(minutes=spec["offset"]) if moment else None

    # --------------------------------------------------------------- states
    def _watch_from_now(self, rule: Rule) -> None:
        """What is already true when the rule is made is the starting point, not an event."""
        if rule.trigger["kind"] != "state":
            return
        self._truth[rule.id] = self._holds(rule)
        if self._truth[rule.id] and rule.trigger["for"]:
            self._arm(rule)

    def _holds(self, rule: Rule) -> bool | None:
        entry = self._entry(rule.trigger["uuid"])
        if entry is None or not entry.allowed:
            return None
        what, limit = rule.trigger["is"], rule.trigger.get("value")
        if limit is not None and self._truth.get(rule.id):
            limit += -_margin(self.house, entry, limit) if what == "above" else _margin(self.house, entry, limit)
        met = holds(self.house, entry, what, limit)
        second = rule.trigger.get("and")
        if not met or not second:
            return met
        if "sun" in second:
            dark = self.dark()
            return None if dark is None else dark == (second["sun"] == "dark")
        other = self._entry(second["uuid"])
        return holds(self.house, other, second["is"], second.get("value")) if other is not None and other.allowed else None

    def changed(self, state_ids: set[str]) -> None:
        """Called for every state packet, so it has to be quick."""
        synced = self.house.miniserver.last_sync
        if synced != self._synced:
            # A new connection sends every state again. Those are the starting point, not events.
            self._synced = synced
            self._settling = set(self._rules)
            self._index()
        if not self._watched or self._watched.keys().isdisjoint(state_ids):
            return
        for rule_id in {r for state_id in self._watched.keys() & state_ids for r in self._watched[state_id]}:
            rule = self._rules.get(rule_id)
            if rule is None:
                continue
            before, now = self._truth.get(rule_id), self._holds(rule)
            if now is None:
                continue
            self._truth[rule_id] = now
            settling = rule_id in self._settling
            self._settling.discard(rule_id)
            if not now:
                if handle := self._waiting.pop(rule_id, None):
                    handle.cancel()
                self._hold(rule, False)
            elif rule.trigger["for"]:
                if not rule.holding and rule_id not in self._waiting:
                    self._arm(rule)
            elif before is False and not settling:
                self.fire(rule)

    def _hold(self, rule: Rule, holding: bool) -> None:
        if rule.holding != holding:
            rule.holding = holding
            self._db.execute("UPDATE rules SET holding = ? WHERE id = ?", (int(holding), rule.id))

    def _arm(self, rule: Rule, seconds: float | None = None) -> None:
        if handle := self._waiting.pop(rule.id, None):
            handle.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._waiting[rule.id] = loop.call_later(seconds or rule.trigger["for"], self._elapsed, rule.id)

    def _elapsed(self, rule_id: str) -> None:
        self._waiting.pop(rule_id, None)
        rule = self._rules.get(rule_id)
        if rule is None or not rule.enabled:
            return
        if not self.house.miniserver.connected:
            # The last value may be long out of date. Look again once the house answers.
            self._arm(rule, 30.0)
        elif self._holds(rule):
            self.fire(rule)

    def _forget(self, rule_id: str) -> None:
        self._truth.pop(rule_id, None)
        if handle := self._waiting.pop(rule_id, None):
            handle.cancel()

    # ----------------------------------------------------------------- fire
    def fire(self, rule: Rule, due: float | None = None) -> None:
        """Note the run first, then do it: after a crash in between it is lost, never done twice."""
        now = time.time()
        runs = self._runs.setdefault(rule.id, deque(maxlen=RUNAWAY[0]))
        if rule.trigger["kind"] == "state" and len(runs) == RUNAWAY[0] and now - runs[0] < RUNAWAY[1]:
            self.set_enabled(rule.id, False)
            self.house.events.log("agenda", f"Ablauf angehalten: {rule.title}",
                                  f"{RUNAWAY[0]} Mal in {RUNAWAY[1] / 60:.0f} Minuten ausgelöst. Er löst sich vermutlich selbst aus.")
            return
        runs.append(now)
        rule.fired_at = due or now
        if rule.once:
            self.remove(rule.id)
        else:
            self._hold(rule, bool(rule.trigger.get("for")))
            self._db.execute("UPDATE rules SET fired_at = ? WHERE id = ?", (rule.fired_at, rule.id))
        self.house.background(self._carry_out(rule), f"agenda-{rule.id}")

    async def _carry_out(self, rule: Rule) -> None:
        from .brain.tools import Turn

        house = self.house
        await house.miniserver_ready(GRACE_S)
        area = house.areas.get(rule.area) or next(iter(house.areas.list()), None)
        orders, missing = [], []
        for item in rule.actions:
            entry = self._entry(item["uuid"])
            if entry is None or not entry.allowed or entry.critical:
                missing.append(entry.name if entry else "ein entferntes Gerät")
            else:
                orders.append((entry, item["action"], item.get("value"), item.get("value2")))
        turn = Turn(area=area, lang=rule.lang, text=rule.title, origin="scheduled")
        results = await house.brain.runner.execute_all(orders, turn) if orders else []
        missing += [order[0].name for order, result in zip(orders, results) if not result.get("ok")]
        house.events.log("agenda", f"Ablauf ausgeführt: {rule.title}" if not missing else f"Ablauf nur teilweise ausgeführt: {rule.title}",
                         ("Nicht geschaltet: " + ", ".join(missing)) if missing else ", ".join(turn.done))
        if rule.say:
            await house.tell(rule.area, rule.say, rule.lang, rule.origin)
        if missing:
            names = missing[0] if len(missing) == 1 else ", ".join(missing[:-1]) + " und " + missing[-1]
            await house.tell(rule.area, f"Ein geplanter Ablauf hat nicht ganz geklappt. Keine Reaktion von {names}.", rule.lang, rule.origin)

    # ------------------------------------------------------------- describe
    def describe(self, rule: Rule) -> str:
        """The whole rule as a sentence without a full stop: "Werktags um 6 Uhr 30: Ich schalte das Licht im Flur ein"."""
        return f"{self.when_text(rule)}: {self.what_text(rule)}"

    def promise(self, rule: Rule) -> str:
        """The answer when a rule was made: "Werktags um 6 Uhr 30 schalte ich das Licht im Flur ein."""
        moment, what = self.when_text(rule), self.what_text(rule)
        if rule.say and not rule.actions and rule.trigger["kind"] == "state":
            return f"{saying.lead()} {moment.replace('Immer wenn', 'Jedes Mal, wenn')}, sage ich Bescheid."
        comma = "," if rule.trigger["kind"] == "state" else ""
        first, _, rest = what[4:].partition(" ")
        if what.startswith("Ich "):
            rest = re.sub(r"\bund ich (?=\w+ )", "und ", rest)
            return f"{saying.lead()} {moment}{comma} {first} ich {rest}."
        return f"{saying.lead()} {moment}: {what}."

    def when_text(self, rule: Rule) -> str:
        spec = rule.trigger
        if spec["kind"] == "date":
            text = date_text(datetime.fromtimestamp(spec["ts"], self.house.settings.tz), datetime.now(self.house.settings.tz))
        elif spec["kind"] == "time":
            hour, minute = (int(part) for part in spec["at"].split(":"))
            clock = f"um {hour} Uhr {minute:02d}" if minute else f"um {hour} Uhr"
            text = f"{'einmal ' if rule.once else ''}{days_text(spec['days'])} {clock}"
        elif spec["kind"] == "sun":
            name = "Sonnenaufgang" if spec["event"] == "up" else "Sonnenuntergang"
            offset = abs(spec["offset"])
            at = f"bei {name}" if not offset else \
                f"{when.human_duration(offset * 60)} {'vor' if spec['offset'] < 0 else 'nach'} {name}"
            text = f"einmal {at}" if rule.once else f"{days_text(spec['days'])} {at}"
        else:
            text = f"{'sobald' if rule.once else 'immer wenn'} {self._condition_text(spec)}"
            if second := spec.get("and"):
                text += f" und {self.second_text(second)}"
        return text[:1].upper() + text[1:]

    def second_text(self, second: dict) -> str:
        if "sun" in second:
            return "es dunkel ist" if second["sun"] == "dark" else "es hell ist"
        return self._condition_text({"for": 0, **second}, lasting=True)

    def _condition_text(self, spec: dict, lasting: bool = False) -> str:
        """lasting: how it has to be meanwhile ("offen ist"), not what happens ("aufgeht")."""
        entry = self._entry(spec["uuid"])
        if entry is None:
            return "ein entferntes Gerät etwas meldet"
        outside = (entry.room or "").casefold() in {"außen", "aussen", "draußen", "outdoor"}
        where = "" if outside or not entry.room else saying.room_phrase(entry.room)
        if entry.type == "IRoomControllerV2":
            name = f"die Temperatur {where}".strip()
        elif entry.type == "WindowMonitor":
            name = "ein Fenster oder eine Tür" if spec["is"] in ("open", "on") else "alles, was Fenster und Türen meldet,"
        else:
            name = saying.thing(entry, "nom")
            if where and entry.room.casefold() not in name.casefold() and entry.room.casefold() not in entry.name.casefold():
                name = f"{name} {where}"
            elif where and entry.name.casefold().endswith(" " + entry.room.casefold()):
                name = f"{name} {where}"
        limit = limit_text(self.house, entry, spec["value"]) if "value" in spec else ""
        if spec["for"] or lasting and entry.type != "PresenceDetector":
            held = {"open": "offen ist", "closed": "geschlossen ist", "on": "an ist", "off": "aus ist",
                    "above": f"über {limit} liegt", "below": f"unter {limit} liegt"}[spec["is"]]
            return f"{name} länger als {when.human_duration(spec['for'])} {held}" if spec["for"] else f"{name} {held}"
        if entry.type == "PresenceDetector" and spec["is"] in ("on", "off"):
            place = where or entry.name
            return f"{place} {'jemand' if spec['is'] == 'on' else 'niemand mehr'} ist"
        return name + " " + {"open": "aufgeht", "closed": "zugeht", "on": "angeht", "off": "ausgeht",
                             "above": f"über {limit} steigt", "below": f"unter {limit} fällt"}[spec["is"]]

    def what_text(self, rule: Rule) -> str:
        parts = []
        actions = [(entry, item["action"], item.get("value")) for item in rule.actions if (entry := self._entry(item["uuid"]))]
        whole = saying._aggregate(actions, False, "de")
        if whole:
            parts.append(whole)
        else:
            for entry, action, value in actions:
                part = saying.clause(entry, action, value, saying.room_phrase(entry.room))
                if part and part not in parts:
                    parts.append(part)
        if rule.say:
            parts.append(f"Ich sage „{rule.say.rstrip('.')}“")
        if not parts:
            return "kein Gerät mehr vorhanden"
        rest = [saying._lower_first(part) if not part.startswith("Ich ") else "ich " + part[4:] for part in parts[1:]]
        return parts[0] if not rest else ", ".join([parts[0], *rest[:-1]]) + " und " + rest[-1]

    def public(self) -> list[dict]:
        now = time.time()
        rows = []
        for rule in self._rules.values():
            area = self.house.areas.get(rule.area)
            spec = rule.trigger
            rows.append({"id": rule.id, "when": self.when_text(rule), "what": self.what_text(rule), "area": area.name if area else "",
                         "enabled": rule.enabled, "once": rule.once, "kind": spec["kind"], "fired_at": rule.fired_at,
                         "next": self.next_due(rule, now) if spec["kind"] in ("time", "sun") else spec.get("ts")})
        return rows


def days_text(days: list[int]) -> str:
    if len(days) == 7:
        return "jeden Tag"
    if days == [0, 1, 2, 3, 4]:
        return "werktags"
    if days == [5, 6]:
        return "am Wochenende"
    names = [DAYS[d] for d in days]
    return "jeden " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " und " + names[-1])


def date_text(moment: datetime, now: datetime) -> str:
    """ "heute um 20 Uhr", "morgen um 7 Uhr 30", "am Freitag um 18 Uhr", "am 3. März um 9 Uhr"."""
    clock = f"um {when.human_clock(moment)}"
    ahead = (moment.date() - now.date()).days
    if ahead <= 2:
        return f"{('heute', 'morgen', 'übermorgen')[max(0, ahead)]} {clock}"
    if ahead < 7:
        return f"am {DAYS[moment.weekday()]} {clock}"
    return f"am {moment.day}. {MONTHS[moment.month - 1]} {clock}"
