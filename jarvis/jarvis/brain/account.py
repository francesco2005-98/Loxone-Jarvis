"""What Jarvis did and why, and what the electricity meter counted: answered from the activity log and the history.

"Was hast du gerade gemacht?", "Warum hast du das Licht ausgemacht?", "Wer hat die Rollos runtergefahren?",
"Wie viel Strom haben wir heute verbraucht?". Nothing is guessed: what was not recorded is said to be unknown.
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .. import overview
from ..agenda import holds
from . import saying, when
from .household import past_text
from .orders import words_of
from .tools import Turn

if TYPE_CHECKING:
    from ..house import House
    from ..loxone.catalog import Entry

_NOW = r"(?: (?:gerade|eben|zuletzt|als letztes|denn|da|jetzt|soeben|gerade eben|vorhin|alles))*"
_WHAT = re.compile(rf"was (?:hast du|haben sie){_NOW}(?: (?:gemacht|getan|geschaltet|geändert|verstellt|angestellt|ausgeführt)){_NOW}|was war deine letzte (?:aktion|schaltung)|was hast du als letztes (?:gemacht|getan|geschaltet)")
_ASK = r"(?P<ask>warum|wieso|weshalb|wer|wodurch)"
_STATES = {
    "open": r"aufgemacht|geöffnet|hochgefahren|hochgemacht|aufgefahren|hoch|oben|offen|auf",
    "closed": r"zugemacht|geschlossen|runtergefahren|heruntergefahren|runtergemacht|runtergelassen|zugefahren|runter|unten|zu",
    "on": r"angemacht|eingeschaltet|angeschaltet|angegangen|an",
    "off": r"ausgemacht|ausgeschaltet|ausgegangen|abgeschaltet|aus",
}
_WHY = re.compile(rf"{_ASK} (?:hast du|hat|haben|ist|sind|ging|gingen|wurden?|fuhr|fuhren|fahren|fährt|geht|gehen){_NOW} (?P<sub>.+?){_NOW} "
                  rf"(?:{'|'.join(f'(?P<{what}>{words})' for what, words in _STATES.items())})(?: worden)?")
_BURNS = re.compile(rf"{_ASK} (?:brennt|brennen|leuchtet){_NOW} (?P<sub>.+?){_NOW}")
_WHY_THAT = re.compile(r"(?:warum|wieso|weshalb) (?:hast du (?:das|es)(?: gerade| eben| jetzt)* (?:gemacht|getan|geschaltet)|machst du das|das(?: denn)?)")
# Which orders bring a device into which state. A position in per cent may be either.
_LEADS_TO = {"open": {"up", "open", "position"}, "closed": {"down", "close", "position", "shade"},
             "on": {"on", "dim", "scene", "color", "white", "press"}, "off": {"off"}}
_KIND = {"licht": "light", "lichter": "light", "lampe": "light", "lampen": "light", "beleuchtung": "light", "rollo": "shading", "rollos": "shading", "jalousie": "shading",
         "jalousien": "shading", "rollläden": "shading", "rollladen": "shading", "rolläden": "shading", "rolladen": "shading", "raffstore": "shading",
         "raffstores": "shading", "beschattung": "shading"}
_SMALL = {"das", "die", "der", "den", "dem", "im", "in", "hier", "alle", "auf", "am", "ganze", "ganzen", "überall", "haus", "denn", "wieder", "schon", "noch", "eigentlich", "plötzlich", "auf einmal"}

_POWER = r"(?:strom|energie|elektrizität|kilowattstunden)"
_SPAN = (r"(?P<span>heute(?: bisher| bis jetzt| schon)?|bisher heute|vorgestern|gestern|(?:in )?diese[rn]? woche(?: bisher| schon)?|(?:in der )?(?:letzten?|vergangenen?) woche|"
         r"(?:in )?diese[mn] monat(?: bisher| schon)?|(?:in den |die )?letzten (?P<days>\d+) tagen?|bisher|bis jetzt|schon)")
_USED = re.compile(rf"(?:(?:wie viel|wieviel|wie viele) {_POWER} (?:haben wir|habe ich|hat das haus|wurden?|ist|sind)(?: {_SPAN})?(?: an strom)?(?: insgesamt| schon)?(?: (?:verbraucht|gebraucht|verbraucht worden))?|"
                   rf"was (?:haben wir|habe ich|hat das haus)(?: {_SPAN.replace('<span>', '<span2>').replace('<days>', '<days2>')})?(?: (?:an|für) {_POWER})? verbraucht|"
                   rf"(?:(?:wie (?:hoch )?(?:war|ist)|was (?:war|ist)) )?(?:der |unser |mein )?(?:strom|energie)?verbrauch(?: von| für)? {_SPAN.replace('<span>', '<span3>').replace('<days>', '<days3>')}(?: gewesen)?)")
_NOT_USE = re.compile(r"solar|photovolt|\bpv\b|einspeis|erzeug|ertrag|batterie|speicher|produktion", re.I)
_SUN = re.compile(r"solar|photovolt|\bpv\b|erzeug|ertrag|produktion", re.I)
_MADE = re.compile(r"(?:wie ?viel(?: strom| energie)?|was) (?:produziert|produzieren|erzeugt|erzeugen|liefert|bringt|macht|kommt|gewinnen|gewinnt)(?: gerade| aktuell| denn)*(?: wir| (?:die|unsere|der|vom|von der) (?P<what>solar\w*|photovoltaik\w*|pv(?: ?anlage)?|dach))"
                   r"(?: gerade| aktuell| im moment| momentan| jetzt| an strom| strom)*")
_WHOLE = re.compile(r"haus|gesamt|strom|verbrauch|bezug|netz|zähler", re.I)


@dataclass(frozen=True)
class Deed:
    """One sentence that switched something, to answer "warum" later."""

    began: float
    ended: float
    text: str
    area_id: str


class Account:
    def __init__(self, house: "House"):
        self.house = house
        self.deeds: deque[Deed] = deque(maxlen=60)

    def note(self, began: float, text: str, area_id: str) -> None:
        self.deeds.append(Deed(began, time.time(), text.strip(), area_id))

    async def handle(self, turn: Turn) -> str | None:
        if turn.lang != "de" or len(turn.text) > 140:
            return None
        text = re.sub(r"\b(?:bitte|mal|doch|sag mir|sag|jarvis|friday)\b ?", "", words_of(turn.text)).strip()
        for part in (self._what, self._why, self._used, self._made):
            if (reply := part(text, turn)) is not None:
                return reply
        return None

    # --------------------------------------------------------------- deeds
    def _actions(self, since: float) -> list[tuple[float, "Entry", str, str]]:
        """(when, device, order, value) of everything Jarvis sent, newest first."""
        found = []
        for row in self.house.events.recent(400):
            if row["kind"] != "action" or row["ts"] < since:
                continue
            name, _, order = row["title"].rpartition(": ")
            place = row["detail"].split(" · ")[0]
            entry = next((e for e in self.house.catalog.entries(only_allowed=True) if e.name == name and place in (e.room, e.name)), None)
            if entry is not None:
                action, _, value = order.partition(" ")
                found.append((row["ts"], entry, action, value))
        return found

    def _cause(self, ts: float) -> tuple[str, str] | None:
        """("said" | "rule" | "planned", its words): what had this order sent. None when that is not certain."""
        said = [d for d in self.deeds if d.began <= ts <= d.ended]
        if len(said) == 1:
            return "said", said[0].text
        if said:
            return None  # Two rooms gave orders at the same moment.
        # Rules and planned orders are noted right after their last command.
        for row in reversed(self.house.events.recent(400)):
            if ts - 0.1 <= row["ts"] <= ts + 10 and (row["kind"], row["title"].split(": ")[0]) in {
                    ("agenda", "Ablauf ausgeführt"), ("agenda", "Ablauf nur teilweise ausgeführt"),
                    ("timer", "Vorgemerkt ausgeführt"), ("timer", "Vorgemerkter Auftrag nur teilweise ausgeführt")}:
                return "rule" if row["kind"] == "agenda" else "planned", row["title"].partition(": ")[2]
        # From before the last restart: the one spoken sentence that ended right after it.
        heard = [m[1] for row in self.house.events.recent(400) if row["kind"] == "voice" and ts <= row["ts"] <= ts + 10
                 and (m := re.fullmatch(r"(?:Live: )?„(.+)“", row["title"]))]
        return ("said", heard[0]) if len(heard) == 1 else None

    @staticmethod
    def _did(entry: "Entry", action: str, value: str) -> str:
        """ "das Licht im Bad ausgeschaltet", for "Vor zwei Minuten habe ich …"."""
        thing = saying.thing(entry)
        if entry.room and entry.room.casefold() not in thing.casefold():
            thing += f" {saying.room_phrase(entry.room)}"
        number = saying._number(value)
        done = {"on": "eingeschaltet", "off": "ausgeschaltet", "dim": f"auf {number} Prozent gedimmt", "up": "hochgefahren", "down": "heruntergefahren", "stop": "angehalten",
                "open": "geöffnet", "close": "geschlossen", "position": f"auf {number} Prozent gefahren", "temperature": f"auf {number} Grad gestellt",
                "arm": "scharf geschaltet", "disarm": "unscharf geschaltet", "press": "ausgelöst", "shade": "auf Beschattung gestellt", "slat": f"mit den Lamellen auf {number} Prozent gestellt"}
        return f"{thing} {done.get(action, 'verstellt')}"

    def _what(self, text: str, turn: Turn) -> str | None:
        if not _WHAT.fullmatch(text):
            return None
        now = datetime.now(self.house.settings.tz)
        actions = self._actions(time.time() - 86400)
        if not actions:
            return "In den letzten 24 Stunden habe ich nichts geschaltet."
        newest = actions[0][0]
        deed = next((d for d in reversed(self.deeds) if d.began <= newest <= d.ended), None)
        together = [a for a in actions if (a[0] >= deed.began if deed else newest - a[0] < 5)]
        lines = list(dict.fromkeys(self._did(*a[1:]) for a in reversed(together)))
        listed = overview.joined(lines[:4]) if len(lines) <= 4 else f"{', '.join(lines[:3])} und {len(lines) - 3} weitere Geräte geschaltet"
        moment = past_text(newest, now)
        reply = f"{moment[:1].upper()}{moment[1:]} habe ich {listed}."
        cause = self._cause(newest)
        return reply + (f" {self._because(cause)}" if cause and cause[0] != "said" else "")

    @staticmethod
    def _because(cause: tuple[str, str]) -> str:
        how, words = cause
        words = words.rstrip(" .!?")
        return {"said": f"Der Auftrag lautete: „{words}“.", "rule": f"Das war ein eingerichteter Ablauf: {words}.",
                "planned": f"Das war vorgemerkt: {words}."}[how]

    def _meant(self, subject: str, what: str, turn: Turn) -> tuple[list["Entry"], list["Entry"]]:
        """(the devices meant, those that may be meant as well) by "das Licht im Bad" or "die Rollos".

        Empty when a word belongs to nothing in this house."""
        catalog, names = self.house.catalog, self.house.coordinator.room_names()
        norm = self.house.coordinator.normalized(subject)
        spoken = next((s for s in sorted(names, key=len, reverse=True) if re.search(rf"\b{re.escape(s)}\b", norm)), None)
        rest = [w for w in (re.sub(rf"\b{re.escape(spoken)}\b", " ", norm) if spoken else norm).split() if w not in _SMALL]
        kinds = {_KIND.get(w) for w in rest}
        if len(kinds) == 1 and None not in kinds:
            pool = [e for e in catalog.entries(only_allowed=True) if e.group in kinds and not e.critical]
            if spoken:
                pool = [e for e in pool if e.room == names[spoken]]
                return pool, pool
            return [e for e in pool if e.room in turn.area.rooms] or pool, pool  # "Warum hast du das Licht ausgemacht?": the last one switched.
        entry = self.house.orders._watchable(subject, what, turn.area) if rest else None
        return ([entry], [entry]) if entry is not None else ([], [])

    def _why(self, text: str, turn: Turn) -> str | None:
        now = datetime.now(self.house.settings.tz)
        if _WHY_THAT.fullmatch(text):
            actions = self._actions(time.time() - 3600)
            if not actions:
                return "In der letzten Stunde habe ich nichts geschaltet."
            cause = self._cause(actions[0][0])
            return self._because(cause) if cause else "Wodurch das ausgelöst wurde, habe ich nicht festgehalten."
        match = _WHY.fullmatch(text) or _BURNS.fullmatch(text)
        if match is None or re.search(r"\b(?:nicht|nie|kein\w*|immer|oft)\b", text):
            return None
        what = next((w for w in _STATES if match.groupdict().get(w)), "on")
        entries, anywhere = self._meant(match["sub"], what, turn)
        if not entries:
            return None  # "Warum ist das Meer blau" is not about this house.
        if re.match(rf"{_ASK} (?:ist|sind|brennt|brennen|leuchtet)\b", text) and all(holds(self.house, e, what) is False for e in entries):
            other = _plain({"on": "off", "off": "on"}[what]) if what in {"on", "off"} else f"nicht {_plain(what)}"
            place = f" {saying.room_phrase(entries[0].room)}" if len({e.room for e in entries}) == 1 and entries[0].room else ""
            name = saying.thing(entries[0], "nom") if len(entries) == 1 else "das Licht" if entries[0].group == "light" else "die Beschattung" if entries[0].group == "shading" else ""
            if name:
                verb = "sind" if len(entries) == 1 and saying._plural(entries[0]) else "ist"
                return self.house.miniserver.qualify_reading(f"{name[:1].upper()}{name[1:]}{'' if entries[0].room and entries[0].room.casefold() in name.casefold() else place} {verb} gerade {other}.", "de")
        ids = {e.uuid for e in (anywhere if "du" in text.split() else entries)}
        action = next((a for a in self._actions(time.time() - 14 * 86400) if a[1].uuid in ids and a[2] in _LEADS_TO[what]), None)
        change = max(((c, e) for e in ([action[1]] if action else entries) if (c := self.house.history.last(e.uuid, what)) is not None), key=lambda item: item[0].ts, default=None)
        if action is not None and (change is None or change[0].ts <= action[0] + 60):
            moment = past_text(action[0], now)
            said = f"{moment[:1].upper()}{moment[1:]} habe ich {self._did(*action[1:])}."
            cause = self._cause(action[0])
            return f"{said} {self._because(cause) if cause else 'Wodurch das ausgelöst wurde, habe ich nicht festgehalten.'}"
        if change is None:
            if len(entries) == 1 and holds(self.house, entries[0], what) is False:
                name = saying.thing(entries[0], "nom")
                return self.house.miniserver.qualify_reading(f"{name[:1].upper()}{name[1:]} ist gerade gar nicht {_plain(what)}.", "de")
            return "Das weiß ich nicht. Geschaltet habe ich es nicht, und eine Aufzeichnung dazu fehlt mir."
        moment, entry = change
        name = saying.thing(entry, "nom")
        name = f"{name[:1].upper()}{name[1:]}" + (f" {saying.room_phrase(entry.room)}" if entry.room and entry.room.casefold() not in name.casefold() else "")
        since = f"mindestens seit {past_text(moment.ts, now)}" if moment.late else f"seit {past_text(moment.ts, now)}"
        return (f"Das war nicht ich. {name} {'sind' if saying._plural(entry) else 'ist'} {since.replace('seit vor', 'seit').replace('seit gerade eben', 'seit eben')} {_plain(what)}. "
                "Ob ein Taster oder die Automatik in Loxone das ausgelöst hat, erfahre ich nicht.")

    # ---------------------------------------------------------- electricity
    def _used(self, text: str, turn: Turn) -> str | None:
        match = _USED.fullmatch(re.sub(r"\b\w+\b", lambda m: f"{n:g}" if (n := when.word_number(m[0])) is not None and m[0] not in {"ein", "eine", "einen"} else m[0], text))
        if match is None:
            return None
        groups = match.groupdict()
        span = groups.get("span") or groups.get("span2") or groups.get("span3") or ""
        if not span and "verbraucht" not in text and "gebraucht" not in text:
            return None
        if not span and "insgesamt" in text and (meters := self._meters()):
            # What the meter says is the answer. It has counted since it was built in, not since this record began.
            totals = [f"{e.name if len(meters) > 1 else 'Der Zähler'} steht bei {float(t):,.0f} Kilowattstunden".replace(",", ".") for e in meters[:3]
                      if isinstance(t := self.house.miniserver.state(e.uuid, "total"), (int, float))]
            if totals:
                return self.house.miniserver.qualify_reading(". ".join(totals) + ". So viel ist es seit seinem Einbau.", "de")
        days = groups.get("days") or groups.get("days2") or groups.get("days3")
        now = datetime.now(self.house.settings.tz)
        start, end, said = _span(span, int(days) if days else None, now)
        meters = self._meters()
        if not meters:
            return "Dafür ist kein Stromzähler freigegeben, der seinen Zählerstand meldet."
        lines, first = [], None
        for entry in meters[:3]:
            used = self.house.history.used(entry, start.timestamp(), end.timestamp())
            if used is None:
                continue
            amount, since = used
            first = max(first or 0.0, since or 0.0)
            lines.append((entry, f"{amount:.1f}".replace(".", ",").removesuffix(",0") + " Kilowattstunden"))
        if not lines:
            known = self.house.history.first(f"{meters[0].uuid}|total")
            return ("Den Zählerstand schreibe ich erst seit Kurzem mit. Fragen Sie mich in ein paar Stunden noch einmal." if known is None or known > time.time() - 7200
                    else f"Dafür habe ich keine Werte. Den Zählerstand schreibe ich {_since(known, now)} mit.")
        amounts = lines[0][1] if len(lines) == 1 else overview.joined([f"{e.name} {amount}" for e, amount in lines])
        note = f" Meine Aufzeichnung beginnt allerdings erst {past_text(first, now)}." if first else ""
        return self.house.miniserver.qualify_reading(f"{said} {'waren' if end < now else 'sind'} es {amounts}.{note}", "de")

    def _made(self, text: str, turn: Turn) -> str | None:
        """ "Wie viel Strom liefert die Solaranlage?" Only where the project has a meter for it."""
        if not _MADE.fullmatch(text):
            return None
        lines = [f"{e.name}: {value}" for e in self.house.catalog.entries(only_allowed=True)
                 if e.type == "Meter" and _SUN.search(e.name) and (value := self.house.catalog.describe_state(e, self.house.miniserver.state))]
        return self.house.miniserver.qualify_reading(". ".join(lines[:3]) + ".", "de") if lines else None

    def _meters(self) -> list["Entry"]:
        """The meters that count what the house uses, the main one alone when its name says so."""
        structure = self.house.miniserver.structure
        found = []
        for entry in self.house.catalog.entries(only_allowed=True):
            control = structure.controls.get(entry.uuid) if entry.type == "Meter" else None
            if control and "total" in control.states and "wh" in str((control.details or {}).get("totalFormat", "")).lower() and not _NOT_USE.search(entry.name):
                found.append(entry)
        return [e for e in found if _WHOLE.search(e.name)] or found


def _plain(what: str) -> str:
    return {"open": "offen", "closed": "zu", "on": "an", "off": "aus"}[what]


def _since(ts: float, now: datetime) -> str:
    days = (now.date() - datetime.fromtimestamp(ts, now.tzinfo).date()).days
    return "seit heute" if days == 0 else "seit gestern" if days == 1 else f"seit {days} Tagen"


def _span(words: str, days: int | None, now: datetime) -> tuple[datetime, datetime, str]:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    monday = midnight - timedelta(days=midnight.weekday())
    if days:
        return midnight - timedelta(days=days), now, f"In den letzten {days} Tagen"
    if "vorgestern" in words:
        return midnight - timedelta(days=2), midnight - timedelta(days=1), "Vorgestern"
    if "gestern" in words:
        return midnight - timedelta(days=1), midnight, "Gestern"
    if "woche" in words:
        return (monday, now, "Diese Woche") if "diese" in words else (monday - timedelta(days=7), monday, "Letzte Woche")
    if "monat" in words:
        return midnight.replace(day=1), now, "Diesen Monat"
    return midnight, now, "Heute bisher"
