"""House orders that need more than one device or more than one look at it, without Gemini.

"Alle Lichter außer im Flur aus", "nur die Stehlampe an", "alle Rollos oben runter", "halb so hell", "30 Prozent und
warmweiß", "Licht zum Lesen", "dimm das Licht in zehn Minuten langsam aus", "Lamellen waagerecht", "mir ist kalt",
"ich gehe schlafen", "wir fahren weg", "ich bin wieder da".

Everything runs through the same runner as any other order. Gates, locks and the alarm are never part of it, and what
switches the whole house on the way out is announced first and waits for a yes.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .. import overview, persona, undo
from ..agenda import date_text
from ..loxone.catalog import ACTIONS
from . import dialog, quick, saying, slots, when
from .orders import _CLOCK, _FOR_A_WHILE
from .tools import Pending, Turn

if TYPE_CHECKING:
    from ..house import House
    from ..loxone.catalog import Entry

_ASKS = re.compile(r"^(?:wie|was|wer|wann|warum|wieso|weshalb|wo|welche\w*|ist|sind|hat|haben|hast|gibt|war|waren|wird|werden|brennt|brennen|läuft|kann|könnte)\b")
_EXCEPT = re.compile(r"\b(?:außer|ausser|bis auf|ausgenommen|(?:nur|aber|bloß) nicht|mit ausnahme (?:von|vom|der|des))\b")
_EXCEPT_FIRST = re.compile(r"(?:außer|ausser|bis auf|mit ausnahme (?:von|vom|der)) (?P<what>.+?) (?P<order>(?:alle|alles|sämtliche|das ganze|überall)\b.+)")
_STATE = re.compile(r"(?:^| )(?P<state>(?:an|aus|ein)(?:schalten|machen)?|(?:hoch|runter|herunter|rauf)(?:fahren|lassen|machen)?|zu|auf|öffnen|schließen|"
                    r"auf (?:\d+(?:\.\d+)?)(?: ?(?:prozent|grad|%))?|(?:um )?(?:(?:\w+|\d+(?:\.\d+)?) (?:grad|prozent) )?(?:heller|dunkler|wärmer|kälter|kühler))$")
_WHOLE = re.compile(r"\b(?:ganzen? (?:haus|gebäude|wohnung)|überall|im haus|gesamten haus)\b")
_ALL = re.compile(r"\b(?:alles|alle|sämtliche|überall|ganzen? (?:haus|wohnung)|lichter|lampen|rollos|rollläden|rolläden|jalousien|raffstores|heizungen)\b")
_FLOOR = "|".join(sorted(slots.FLOOR_WORDS, key=len, reverse=True))
_TEACH_FLOOR = re.compile(rf"(?:zu|zum|zur) (?P<word>{_FLOOR}) gehör(?:en|t) (?P<rooms>.+)|(?P<rooms2>.+) gehör(?:en|t) (?:zu|zum|zur) (?P<word2>{_FLOOR})|"
                          rf"(?:im )?(?P<word3>{_FLOOR}) (?:sind|ist|liegen|liegt) (?P<rooms3>.+)")
_LIST_COMMA = re.compile(r"\s*,\s*(?:und )?")
_UP_DOWN = re.compile(r"\bnach (?:oben|unten)\b")
_FACTOR = re.compile(r"\b(?:nur )?(?:noch )?(?P<how>halb|doppelt|dreimal|viertel) so (?P<what>hell|dunkel)\b|\bum die hälfte (?P<less>heller|dunkler)\b")
_WHITE = {"warmweiß": 2700, "warmweiss": 2700, "warmes": 2700, "kaltweiß": 6500, "kaltweiss": 6500, "neutralweiß": 4000, "neutralweiss": 4000,
          "tageslicht": 5500, "tageslichtweiß": 5500}
_SLOWLY = re.compile(r"\b(?:ganz )?(?:langsam|allmählich|nach und nach|sanft)\b")
_SPAN = re.compile(r"\b(?:in(?:nerhalb von)?|über|während|binnen) (?:die nächsten |den nächsten |der nächsten )?(?P<span>(?:[\wäöüß.]+ ){1,3}?(?:sekunden?|minuten?|stunden?|viertelstunde))\b")
FADE = "fade|"
FADE_S = 300
# Who turns the light by hand while it is fading wants it that way.
_TOUCHED = 7

_VERB = r"(?:(?:mach|stell|schalte|dreh|bring)e?(?: (?:es|das|hier|uns|mir|das licht|die beleuchtung|licht))* )?"
# Purpose -> (sentence without its room, moods it may be called, level when the room has none of them).
_PURPOSE = (
    (re.compile(rf"{_VERB}(?:(?:schön|richtig|etwas|ganz|bisschen|ein) )*(?:gemütlich(?:es)?|kuschelig|romantisch(?:es)?)(?: licht)?(?: an)?"),
     ("gemütlich", "entspannen", "relax", "abend", "romantisch"), 30),
    (re.compile(rf"{_VERB}(?:das )?(?:licht )?(?:zum|fürs|für das) lesen(?: an)?|(?:das )?leselicht(?: an)?|(?:ich|wir)? ?(?:lese|lesen)(?: jetzt)?"),
     ("lesen", "leselicht", "hell"), 80),
    (re.compile(rf"{_VERB}(?:licht )?(?:zum|fürs|für den|für) (?:fernsehen|film|filmabend|fernsehabend|kino)(?: an)?|"
                r"(?:wir |ich )?(?:wollen |möchten )?(?:schau\w*|guck\w*|seh\w*)? ?(?:jetzt )?(?:einen|den|nen) film(?: (?:schauen|ansehen|gucken|anschauen|sehen))?"),
     ("fernsehen", "kino", "film", "tv"), 15),
    (re.compile(rf"{_VERB}(?:das )?(?:licht )?(?:zum|fürs) (?:essen|abendessen)(?: an)?|wir essen jetzt"), ("essen", "abendessen", "dinner"), 60),
    (re.compile(rf"{_VERB}(?:das )?(?:licht )?(?:zum|fürs) (?:kochen|arbeiten|putzen|aufräumen|basteln|schreiben)(?: an)?|"
                r"(?:mach|stell)e?(?: (?:es|hier|uns|mir))+ (?:(?:ganz|richtig|schön) )*hell"),
     ("kochen", "arbeiten", "putzen", "hell"), 100),
)

_CHILLY = re.compile(r"(?:mir|uns) ist (?:es )?(?:hier )?(?P<much>viel zu |zu |so |etwas |bisschen |ein bisschen |ziemlich )?(?P<how>kalt|kühl|warm|heiß)(?: hier)?|"
                     r"(?:hier )?(?:ist es|es ist)(?: (?:mir|uns|hier|aber|etwas|ein bisschen|bisschen|ein wenig))* (?P<much2>viel zu |zu )(?P<how2>kalt|kühl|warm|heiß)(?: hier)?|"
                     r"(?:ist (?:es )?(?:mir|uns) )?(?P<much3>viel zu |zu )(?P<how3>kalt|kühl|warm|heiß)|(?:ich|wir) (?P<freeze>frier\w*|schwitz\w*)(?: hier)?|(?P<freeze2>frier\w*|schwitz\w*) (?:ich|wir)")
_HEAT_OFF = re.compile(r"(?:(?:mach|schalte?|dreh|stell)e? )?(?:(?:die|alle) )?heizung(?:en)?(?: komplett| ganz)? (?P<state>aus|ab|ausschalten|abschalten|abdrehen|ausmachen|an|ein|einschalten|anmachen|wieder an|wieder ein)")
LOW_C, HOLIDAY_C = 16.0, 17.0

_SHADE_WORD = r"(?:(?:die|das|den|der|alle) )?(?:rollos?|rollladen|rollläden|rolladen|rolläden|jalousien?|raffstores?|beschattung)"
_SLATS = re.compile(r"\blamellen\b.*?\b(?P<how>waage?recht|horizontal|offen|auf|senkrecht|geschlossen|zu|schräg|halb)(?: (?:stellen|drehen|machen))?$")
_SLAT = {"waagerecht": 0, "waagrecht": 0, "horizontal": 0, "offen": 0, "auf": 0, "senkrecht": 100, "geschlossen": 100, "zu": 100, "schräg": 50, "halb": 50}
_SHADOW = re.compile(r"(?:mach|gib|stell)e? (?:(?:es|mir|uns|hier|etwas) )*schatten|(?:(?:mach|stell)e? )?(?:(?:es|mir|uns|hier|den raum|das zimmer) )*(?:beschatten?|sonnenschutz(?: (?:an|runter|ein))?)|"
                     r"(?:die )?sonne blendet(?: mich| uns)?|blendet (?:mich |uns )?die sonne|es blendet(?: mich)?")
_GLARE = re.compile(r"(?:(?:(?:es|hier) ist|(?:mir|uns) ist) (?:es |hier |mir )*)?(?:viel )?zu hell(?: hier)?")
_PRIVACY = re.compile(r"(?:(?:mach|stell|schalte)e? )?(?:(?:den|mir|uns) )?sichtschutz(?: (?:an|runter|ein|zu))?|(?:damit )?(?:keiner|niemand) (?:mehr )?reinschaue?n? (?:kann|soll)")
_PART = re.compile(rf"(?:(?:mach|fahr|stell|lass|zieh)e? )?{_SHADE_WORD} (?:(?:nur|zu|um|einen|ein|bis auf einen|auf) )*"
                   r"(?P<part>spalt|spalt breit|schlitz|(?:drittel|viertel|(?:3|drei) viertel|dreiviertel|(?:2|zwei) drittel)n?)(?: (?P<way>auf|offen|öffnen|hoch|zu|runter|herunter|geschlossen|schließen))?")
_PARTS = {"spalt": 90, "spalt breit": 90, "schlitz": 90, "drittel": 33, "viertel": 25, "3 viertel": 75, "dreiviertel": 75, "2 drittel": 67}

_NOW = r"(?: (?:jetzt|dann|mal|gleich|kurz|nun|alle|beide|heute|noch))*"
_LEAVE = re.compile(rf"(?:so |also |ok |tschüss )*(?:(?:ich|wir) (?:gehe?n?|fahren?|fahre|bin|sind|muss|müssen|mache mich|machen uns|verreisen?){_NOW}"
                    r"(?: (?:für (?:\w+ )?(?:\w+ )?(?:tage?|wochen?|wochenende)|übers wochenende|(?P<work>zur arbeit|einkaufen|aus dem haus|außer haus|auf den weg|unterwegs|los|raus)|"
                    r"(?P<far>in (?:den )?urlaub|weg|verreist))){0,2}(?: (?:gehen|fahren|weg))?|(?:ich|wir) verlassen?" + _NOW + r" das haus|(?:ich|wir) verlasse" + _NOW + r" das haus)")
_LEAVE_WORD = re.compile(r"\b(?:weg|los|raus|urlaub|verreis\w*|arbeit|einkaufen|aus dem haus|außer haus|unterwegs|auf den weg|verlasse?n?)\b")
_LONG = re.compile(r"\b(?:urlaub|tage?|wochen?|wochenende|verreis\w*)\b")
_RETURN = re.compile(rf"(?:hallo |hey |so )*(?:(?:ich|wir) )?(?:bin|sind){_NOW}(?: endlich)? (?:wieder (?:da|zu ?hause|daheim|zurück|hier|im haus)|zurück|nach hause gekommen|heimgekommen)(?: aus dem urlaub)?")
_SLEEP = re.compile(rf"(?:so |also |ok )*(?:ich|wir) (?:(?:gehe?n?|muss|müssen|leg(?:e|en)? (?:mich|uns)){_NOW} (?:schlafen|ins bett|zu bett|hin)(?: gehen)?)(?: gute nacht)?|gute nacht(?: zusammen| allerseits)?")
_AWAY_FILE = "abwesend.json"


class Comfort:
    def __init__(self, house: "House"):
        self.house = house

    @property
    def _co(self):
        return self.house.coordinator

    async def rehearse(self, turn: Turn) -> bool:
        """The same orders for a later moment ("um 22 Uhr alle Lichter außer im Flur aus"): noted in the turn, nothing is sent."""
        norm = self._co.normalized(turn.text)
        if not norm or _ASKS.match(norm):
            return False
        for order in (self._groups, self._only, self._blinds, self._purpose):
            if await order(norm, turn) is not None:
                return bool(turn.rehearsal) and turn.pending is None and not turn.failed_devices
        return False

    async def handle(self, turn: Turn) -> str | None:
        """The reply when this sentence is one of the orders above, None when it is something else."""
        if turn.lang != "de" or len(turn.text) > 160:
            return None
        said = dialog.plain(turn.text)
        if (reply := self._teach_floor(turn) or self._doors(said, turn)) is not None:
            return reply
        norm = self._co.normalized(turn.text)
        if not norm or _ASKS.match(norm) or _ASKS.match(said) or re.search(r"\b(?:wenn|falls|sobald|ob|dass|weil)\b", norm):
            return None
        if (reply := await self._fade(norm, turn)) is not None:
            return reply
        if self._timed(said) or self.house.orders.not_now(turn):
            return None  # Another moment, or only for a while: orders.py plans that, and nothing here may run at once.
        for order in (self._groups, self._only, self._relative, self._level_and_white, self._blinds, self._purpose, self._heating):
            if (reply := await order(norm, turn)) is not None:
                return reply
        return None

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _timed(text: str) -> bool:
        return any(p.search(text) for p in (quick._DELAY_IN, quick._DELAY_AT, _CLOCK, _FOR_A_WHILE))

    def _place(self, norm: str, turn: Turn) -> tuple[str, str | None, bool]:
        """(the sentence without its room, the room, whether a place was named that the house does not have)."""
        rooms, unknown, _ = slots._rooms(norm, self._co.room_names(), turn.area)
        if len(rooms) != 1:
            rest = re.sub(r"\bhier\b", " ", norm) if not rooms else norm
            return re.sub(r"\s+", " ", rest).strip(), None, len(rooms) > 1 or bool(unknown)
        rest = norm
        for spoken, room in sorted(self._co.room_names().items(), key=lambda item: -len(item[0])):
            if room == rooms[0]:
                rest = re.sub(rf"\b(?:(?:im|in der|in dem|in|auf der|auf dem|am|vom|von der|der|das|die|den) )?{re.escape(spoken)}\b", " ", rest)
        return re.sub(r"\s+", " ", rest).strip(), rooms[0], False

    def _pool(self, group: str, action: str, rooms: list[str] | None) -> list["Entry"]:
        """Every enabled, harmless device of a kind, in these rooms or in the whole house."""
        if group == "climate":
            found = [e for e in self.house.catalog.entries(only_allowed=True) if e.type == "IRoomControllerV2" and not e.critical]
        else:
            kind = "shade" if group == "shading" else "light"
            area = next(iter(self.house.areas.list()), None)
            if area is None:
                return []
            found = quick.targets(self.house, area, quick.QuickCommand(action, None, None, kind, scope="house"))[0]
        return found if rooms is None else [e for e in found if e.room in rooms]

    async def _run(self, turn: Turn, planned: list) -> str:
        return await self._co._run_plan(turn, planned)

    def _missing(self, room: str | None, what: str) -> str:
        where = saying.room_phrase(room) if room else "hier"
        return f"{where[:1].upper()}{where[1:]} finde ich {what}."

    # -------------------------------------------------------------- groups
    def floor(self, text: str) -> tuple[str, list[str] | None] | None:
        """(floor word, its rooms or None when nobody said which) for "alle Rollos oben"."""
        words = _UP_DOWN.sub(" ", text).split()
        word = next((w for w in words if w in slots.FLOOR_WORDS), None)
        return (word, self.house.aliases.floor(word)) if word else None

    def learn_floor(self, state: dict, text: str, area) -> str | None:
        """The rooms named in the answer to "Welche Räume gehören zu oben?", then the order it was asked about."""
        said = re.sub(r"^(?:das (?:sind|ist)|dazu gehör(?:en|t)|dort (?:sind|ist)) ", "", dialog.plain(_LIST_COMMA.sub(" und ", text)))
        rooms = dialog.places(said, self._co.room_names(), area.rooms[0] if area.rooms else None)
        if not rooms or dialog.HOUSE in rooms or dialog.OUTSIDE in rooms or not self.house.aliases.learn_floor(state["word"], rooms):
            return None
        self.house.events.log("house", f"Stockwerk „{state['word']}“ gemerkt", ", ".join(rooms))
        return state["text"]

    def _teach_floor(self, turn: Turn) -> str | None:
        """ "Zu oben gehören Schlafzimmer, Bad und Büro", "unten sind Küche und Flur"."""
        match = _TEACH_FLOOR.fullmatch(dialog.plain(_LIST_COMMA.sub(" und ", turn.text)))
        if match is None:
            return None
        word = match["word"] or match["word2"] or match["word3"]
        rooms = dialog.places(match["rooms"] or match["rooms2"] or match["rooms3"], self._co.room_names(), None)
        if not rooms and (match["word"] or match["word2"]):
            return "Einen solchen Raum kenne ich nicht. Ich habe nichts geändert."
        if not rooms or dialog.HOUSE in rooms or dialog.OUTSIDE in rooms:
            return None
        self.house.aliases.learn_floor(word, rooms)
        return f"Gemerkt. Zu „{slots.floor_name(word)}“ gehör{'en' if len(rooms) > 1 else 't'} jetzt {overview.joined(rooms, 12)}."

    async def _groups(self, norm: str, turn: Turn) -> str | None:
        """ "Alle Lichter außer im Flur aus", "alle Rollos oben runter", "alle Heizungen auf 18 Grad"."""
        if turned := _EXCEPT_FIRST.fullmatch(norm):
            norm = f"{turned['order']} außer {turned['what']}"  # "Bis auf das Büro alle Rollos runter".
        norm = re.sub(r"\b(?:nur|bloß|aber) ((?:im|in der|in dem|auf der|auf dem) .+?) nicht$", r"außer \1", norm)
        # "Alle Lichter aus, nur im Flur Licht": the hall is the exception, not the order.
        norm = re.sub(r"(?<=\baus) (?:nur|bloß|aber) ((?:im|in der|in dem|auf der|auf dem) .+?) (?:das )?licht(?: an| anlassen)?$", r" außer \1", norm)
        match = _EXCEPT.search(norm)
        if match and re.search(r"\b(?:tore?|türen|tür|alarm\w*|schlösser|schloss)\b", norm[:match.start()]):
            return "Tore, Türen und den Alarm bediene ich nur einzeln und nach Ihrem Ja. Ich habe nichts geschaltet."
        base, left_out = (norm[:match.start()].strip(" ,"), norm[match.end():].strip()) if match else (norm, "")
        if match and (state := _STATE.search(left_out)) and not _STATE.search(base):
            base, left_out = f"{base} {state['state']}", left_out[:state.start()].strip()
        if match and not _ALL.search(base):
            return None
        if match and re.search(r"\balles\b", base) and re.search(r" (?:auf|zu|hoch|runter)$", base):
            return "„Alles“ ist mir dafür zu ungenau. Sagen Sie zum Beispiel „Alle Rollos außer im Büro runter“."
        if match and "," not in turn.text and (group_word := _ALL.search(base)):
            lead = [w for w in re.findall(r"[a-zäöüß]+", base[:group_word.start()]) if w not in slots.VERBS | slots.FILLER | {"jarvis", "friday", "nur", "dann", "so", "ok", "okay", "also", "nun", "los"}]
            if lead:
                return None  # Something was said before it that nobody understood. The whole house does not hang on a guess.
        words = [("heizung" if w == "heizungen" else w) for w in base.split()]
        kinds = slots._types(words, self.house) or ({"light"} if "alles" in words else set())
        value, unit = slots._value(base)
        kinds = kinds or ({"climate"} if unit == "grad" else set())
        action, detail = slots._action(words, kinds, value, unit)
        if action is None or len(kinds) != 1 or not kinds <= {"light", "shading", "climate"}:
            return None
        group = next(iter(kinds))
        rooms, unknown, _ = slots._rooms(base, self._co.room_names(), turn.area)
        floor = None if rooms else self.floor(base)
        whole = _WHOLE.search(base) is not None
        if not match and floor is None and not (group == "climate" and ("heizungen" in base.split() or whole)) \
                and not (whole and action == "value"):
            return None  # An order without a group: the ordinary patterns are better at it.
        if [p for p in unknown if p not in slots.FLOOR_WORDS] and not rooms and not whole:
            return None
        if floor is not None:
            if floor[1] is None:
                question = f"Welche Räume gehören zu „{slots.floor_name(floor[0])}“?"
                turn.pending = Pending("gap", question, person_id=turn.person_id, lang="de",
                                       state={"wants": "floor", "word": floor[0], "text": turn.text})
                return question
            rooms = [r for r in floor[1] if r]
        skipped, spared = [], []
        for part in re.split(r"(?:,| und| sowie) ?", left_out):
            part = re.sub(r"^(?:auch |nicht )*(?:(?:das|die|den|dem|der) )?(?=\S)", "", part.strip()) if part.strip() else ""
            if not part or re.fullmatch(r"(?:musik|radio|heizung|rollos?|licht(?:er)?|alarmanlage|steckdosen?)", part):
                continue  # Another kind of device is not touched by this order anyway.
            part = re.sub(r"^(?:licht|lichter|rollos?|heizung) (?=im |in |auf |am )", "", part)
            if places := dialog.places(part, self._co.room_names(), turn.area.rooms[0] if turn.area.rooms else None):
                skipped += places
                continue
            if part in {"hauptlicht", "hauptbeleuchtung", "hauptlampe"} and (main := self.house.catalog.get(turn.area.main_light)):
                spared.append(main)
                continue
            content = slots._content(part.split(), [])
            found, several = slots._devices(self.house, turn.area, content, [], None)
            if not found and not several:
                return f"Was soll ich auslassen? „{part.capitalize()}“ kenne ich nicht. Ich habe noch nichts geschaltet."
            spared += found or several
        if left_out and dialog.OUTSIDE in skipped:
            skipped += [r for r in set(self._co.room_names().values()) if quick._OUTSIDE.search(r) or r.casefold() in {"garten", "terrasse", "balkon"}]
        if not rooms and not whole:
            # "Alle Lichter außer hier": who names a room as the exception means the whole house, even for this very room.
            away = skipped or [e for e in spared if e.room not in turn.area.rooms]
            whole = bool(away) or group == "climate"
        scope = rooms or (None if whole else list(turn.area.rooms))
        relative = action in {"brighter", "warmer"}
        command = slots._command_for(group, action, detail, unit, None)
        if command is None:
            return None
        if whole and not match and rooms is None and command.action != "rel":
            command = replace(command, scope="house")
        pool = self._pool(group, "temperature" if group == "climate" else "dim" if command.action == "rel" else command.action, scope)
        entries = [e for e in pool if e.room not in skipped and e.uuid not in {s.uuid for s in spared}]
        for entry in list(entries):
            # One lamp of a light controller is spared: its other circuits are switched one by one instead.
            if any(s.parent == entry.uuid for s in spared):
                siblings = [e for e in self.house.catalog.entries(only_allowed=True) if e.parent == entry.uuid and not e.critical
                            and e.uuid not in {s.uuid for s in spared} and command.action in ACTIONS.get(e.type, ())]
                index = entries.index(entry)
                entries[index:index + 1] = siblings
        if not entries:
            return "Dafür bleibt kein freigegebenes Gerät übrig. Ich habe nichts geschaltet."
        if relative and group == "climate":
            planned = [(quick.QuickCommand("temperature", None, None, "climate", value=target), [e])
                       for e in entries if (target := self._co._warmer([e], detail)) is not None]
        else:
            planned = [(command, entries)]
        if not planned:
            return "Die eingestellten Temperaturen kenne ich gerade nicht. Ich habe nichts geändert."
        return await self._run(turn, planned)

    async def _only(self, norm: str, turn: Turn) -> str | None:
        """ "Nur die Stehlampe an": the other lights of that room go out. "Nur im Flur das Licht an" is the plain order."""
        if not re.search(r"\b(?:nur|bloß|ausschließlich)\b", norm):
            return None
        rest = re.sub(r"\s+", " ", re.sub(r"\b(?:nur|bloß|ausschließlich|noch)\b", " ", norm)).strip()
        found = self._co._resolve_part(turn.area, None, rest)
        if found is None:
            return None
        command, entries = found
        if command.kind != "named" or command.action != "on" or any(e.group != "light" for e in entries):
            return await self._run(turn, [found])
        keep = {e.uuid for e in entries} | {e.parent for e in entries}
        rooms = {e.room for e in entries}
        others = [e for e in self._pool("light", "off", [r for r in rooms if r]) if e.uuid not in keep and quick.lit(self.house, e) is not False]
        parents = [e for e in self.house.catalog.entries(only_allowed=True) if e.uuid in {x.parent for x in entries} and e.type == "LightControllerV2"
                   and not e.critical and quick.lit(self.house, e) is not False]
        planned: list = []
        if parents or others:
            planned.append((quick.QuickCommand("off", None, None, "light"), parents + others))
        return await self._run(turn, [*planned, (command, entries)])

    # -------------------------------------------------------------- levels
    def _lamps(self, text: str, turn: Turn) -> list["Entry"] | None:
        """The dimmable lights a sentence is about: named, of its room, or the ones switched last. None when it is unclear."""
        rest = re.sub(r"\s+", " ", text).strip()
        if re.fullmatch(r"(?:(?:mach|stell|dimm)e?)?(?: ?(?:es|das|sie))?", rest):
            session = turn.session
            last = [e for key in (session.last_targets if session and session.targets_speaker == turn.person_id else [])
                    if (e := self.house.catalog.get(key)) and e.allowed and e.group == "light" and "dim" in ACTIONS.get(e.type, ())]
            if last:
                return last
            rest = "licht"
        if not slots._types(rest.split(), self.house) and (place := self._place(rest, turn))[1] and not slots._content(place[0].split(), []):
            rest = f"licht {rest}"
        found = self._co._resolve_part(turn.area, None, f"{rest} auf 50 prozent")
        return found[1] if found and all(e.group == "light" and "dim" in ACTIONS.get(e.type, ()) for e in found[1]) else None

    async def _relative(self, norm: str, turn: Turn) -> str | None:
        """ "Halb so hell", "mach das Licht im Bad doppelt so hell"."""
        match = _FACTOR.search(norm)
        if match is None:
            return None
        lamps = self._lamps(re.sub(r"\b(?:soll|sollte|sein|werden|machen)\b", " ", norm[:match.start()] + " " + norm[match.end():]), turn)
        if not lamps:
            return None
        if match["less"]:
            factor = 1.5 if match["less"] == "heller" else 0.5
        else:
            factor = {"halb": 0.5, "doppelt": 2.0, "dreimal": 3.0, "viertel": 0.25}[match["how"]]
            factor = 1 / factor if match["what"] == "dunkel" else factor
        levels = [quick.brightness(self.house, e) for e in lamps]
        if any(level is None for level in levels):
            return "Ich kenne den aktuellen Stand nicht. Nennen Sie mir bitte einen Wert in Prozent."
        if not any(levels):
            question = "Das Licht ist aus. Auf wie viel Prozent soll ich es stellen?"
            turn.pending = Pending("gap", question, person_id=turn.person_id, lang="de",
                                   state={"wants": "percent", "text": f"{norm[:match.start()].strip()} auf {{}} Prozent {norm[match.end():].strip()}".strip()})
            return question
        return await self._run(turn, [(quick.QuickCommand("dim", None, None, "dim", max(5, min(100, round(level * factor)))), [e])
                                      for e, level in zip(lamps, levels) if level])

    async def _level_and_white(self, norm: str, turn: Turn) -> str | None:
        """ "Licht auf 30 Prozent und warmweiß": both at once where the lamp can do it."""
        tone = next((w for w in norm.split() if w in _WHITE), None)
        level = re.search(r"\b(?:auf |mit )?(\d{1,3}) prozent\b", norm)
        if not tone or not level or not 0 < int(level[1]) <= 100:
            return None
        rest = norm.replace(level[0], " ").replace(tone, " ")
        rest = re.sub(r"\s+", " ", re.sub(r"\b(?:und|weiß|weiss|an|auf)\b", " ", rest)).strip()
        lamps = self._lamps(rest or "es", turn)
        if not lamps:
            return None
        family = {e.uuid for e in lamps}
        tunable = [e for e in self.house.catalog.entries(only_allowed=True)
                   if e.type == "ColorPickerV2" and not e.critical and (e.uuid in family or e.parent in family)]
        percent = int(level[1])
        if tunable:
            command = quick.QuickCommand("white", None, None, "white", value=_WHITE[tone], scene=f"{_WHITE[tone]} Kelvin")
            command.value2 = percent
            return await self._run(turn, [(command, tunable)])
        reply = await self._run(turn, [(quick.QuickCommand("dim", None, None, "dim", percent), lamps)])
        return f"{reply} Die Lichtfarbe lässt sich dort nicht ändern."

    async def _purpose(self, norm: str, turn: Turn) -> str | None:
        """ "Mach es gemütlich", "Licht zum Lesen im Schlafzimmer": the mood of that name, otherwise a fitting level."""
        rest, room, unclear = self._place(norm, turn)
        if unclear:
            return None
        rest = re.sub(r"\b(?:(?:noch|gern|gerne|ein bisschen|ein wenig|etwas) )+(?=(?:lesen|kochen|arbeiten)$)", "", rest)
        rest = re.sub(r"^hätten? (?:ich|wir) (?:es )?(?:gerne?|lieber) ", "", rest)
        for pattern, names, level in _PURPOSE:
            if not pattern.fullmatch(rest):
                continue
            for name in names:
                command = quick.QuickCommand("scene", room or (turn.area.rooms[0] if turn.area.rooms else None), "im", "mood", scene=name)
                entries, _ = quick.targets(self.house, turn.area, command)
                if entries and not (turn.hold_scene and turn.hold_scene.casefold() in (command.scene or "").casefold()):
                    return await self._run(turn, [(command, entries)])
            command = quick.QuickCommand("dim", room, "im" if room else None, "dim", level)
            entries, _ = quick.targets(self.house, turn.area, command)
            return await self._run(turn, [(command, entries)]) if entries else self._missing(room, "kein Licht, das sich dimmen lässt")
        return None

    # ---------------------------------------------------------------- fade
    async def _fade(self, norm: str, turn: Turn) -> str | None:
        """ "Dimm das Licht in 10 Minuten langsam aus": small steps, until somebody turns the light by hand."""
        slowly, span = _SLOWLY.search(norm), _SPAN.search(norm)
        if not slowly and not (span and re.match(r"(?:über|innerhalb|während|binnen)", span[0]) and re.search(r"\b(?:dimm\w*|licht\w*|heller|dunkler)\b", norm)):
            return None
        seconds = when.parse_duration(span["span"]) if span else FADE_S
        if not seconds or not 10 <= seconds <= 7200:
            return "Langsam dimmen kann ich in höchstens zwei Stunden. Ich habe nichts geändert." if seconds and seconds > 7200 else None
        rest = _SLOWLY.sub(" ", norm.replace(span[0], " ") if span else norm)
        rest = re.sub(r"\s+", " ", rest).strip()
        if self._timed(rest):
            return None
        level = re.search(r"\bauf (\d{1,3})(?: prozent)?\b", rest)
        way = re.search(r"\b(aus|an|ein|heller|dunkler|hoch|runter|herunter|ausschalten|ausmachen|ausdimmen|ausgehen|anschalten|anmachen|einschalten|hell|dunkel)(?: dimmen| machen| werden)?$", rest)
        if level:
            target, rest = max(0, min(100, int(level[1]))), rest.replace(level[0], " ")
        elif way:
            target = {"aus": 0, "du": 10, "ru": 10, "he": 100}.get(way[1][:3] if way[1].startswith("aus") else way[1][:2], 100)
            rest = rest[:way.start()]
        else:
            return None
        lamps = self._lamps(re.sub(r"\b(?:dimmen|machen|schalten|dimm\w*)\b", " ", rest), turn)
        if not lamps:
            return None
        levels = [(e, quick.brightness(self.house, e)) for e in lamps]
        if any(now is None for _, now in levels):
            return "Ich kenne den aktuellen Stand des Lichts nicht und kann es deshalb nicht langsam dimmen."
        going = [(e, now) for e, now in levels if now != target]
        if not going:
            return "Das Licht ist schon aus." if target == 0 else f"Das Licht steht schon auf {target} Prozent."
        state = {"t": uuid.uuid4().hex[:6], "a": round(time.time()), "s": seconds, "z": target, "p": 0.0, "l": [[e.short_id, now] for e, now in going]}
        if len(self._pack(state)) > 300:
            return "So viele Lampen auf einmal kann ich nicht langsam dimmen. Nennen Sie mir bitte einen Raum."
        self._next_step(state, turn.area.id)
        undo.also(turn, lambda: self.stop_fade(state["t"]))
        thing = "das Licht" if len(going) > 1 else saying.thing(going[0][0])
        where = f" {saying.room_phrase(going[0][0].room)}" if len({e.room for e, _ in going}) == 1 and going[0][0].room not in turn.area.rooms else ""
        turn.done.append(f"Langsam dimmen: {', '.join(e.name for e, _ in going)}")
        anrede = f", {name}" if (name := self._co._anrede(turn)) else ""
        end = "bis es aus ist" if target == 0 else f"auf {target} Prozent"
        return f"{persona.voiced('Sehr wohl')}{anrede}. Ich dimme {thing}{where} über {when.human_duration(seconds)}{',' if target == 0 else ''} {end}."

    @staticmethod
    def _pack(state: dict) -> str:
        return FADE + json.dumps(state, separators=(",", ":"))

    def _next_step(self, state: dict, area_id: str) -> None:
        step = max(5.0, min(60.0, state["s"] / 20))
        left = state["a"] + state["s"] - time.time()
        self.house.timers.add(kind="action", due_at=time.time() + max(0.5, min(step, left)), label="Licht langsam dimmen", text=self._pack(state),
                              bereich_id=area_id, lang="de", origin="scheduled")

    def stop_fade(self, tag: str) -> bool:
        return any([self.house.timers.cancel(bereich_id=None, timer_id=t["id"]) for t in self.house.timers.list()
                    if t["text"].startswith(FADE) and f'"t":"{tag}"' in t["text"]])

    async def fade_step(self, timer: dict) -> None:
        """One step of a slow change. A lamp that no longer has the level of the last step was turned by hand and stays."""
        area = self.house.areas.get(timer.get("bereich_id"))
        try:
            state = json.loads((timer.get("text") or "")[len(FADE):])
        except ValueError:
            return
        if area is None:
            return
        progress = min(1.0, max(0.0, (time.time() - state["a"]) / max(1, state["s"])))
        target, kept = state["z"], []
        turn = Turn(area=area, lang="de", text="langsam dimmen", origin="scheduled")
        for key, start in state["l"]:
            entry = self.house.catalog.get(key)
            before = start + (target - start) * state["p"]
            now = quick.brightness(self.house, entry) if entry else None
            if entry is None or not entry.allowed or entry.critical or now is None or (state["p"] > 0 and abs(now - before) > _TOUCHED):
                continue
            level = round(start + (target - start) * progress)
            if progress >= 1 and target == 0:
                await self.house.brain.runner.execute(entry, "off", None, None, turn)
            else:
                await self.house.brain.runner.execute(entry, "dim", str(max(1, level)), None, turn)
            kept.append([key, start])
        if progress < 1 and kept:
            self._next_step({**state, "p": round(progress, 3), "l": kept}, area.id)
        else:
            self.house.events.log("timer", "Langsames Dimmen beendet" if kept else "Langsames Dimmen abgebrochen", ", ".join(turn.done) or "Das Licht wurde von Hand verstellt.")

    # -------------------------------------------------------------- blinds
    async def _blinds(self, norm: str, turn: Turn) -> str | None:
        rest, room, unclear = self._place(norm, turn)
        if unclear:
            return None
        command = None
        if _GLARE.fullmatch(rest) and (question := self._glare(room, turn)):
            return question
        if match := _SLATS.search(rest):
            command = quick.QuickCommand("slat", room, "im" if room else None, "slat", _SLAT[match["how"]])
        elif match := _PART.fullmatch(rest):
            closed = _PARTS[match["part"].removesuffix("n").replace("drei ", "3 ").replace("zwei ", "2 ")]
            opens = (match["way"] or "auf" if "spalt" in match["part"] or match["part"] == "schlitz" else match["way"] or "zu") in {"auf", "offen", "öffnen", "hoch"}
            if match["part"] in {"spalt", "spalt breit", "schlitz"}:
                closed = 90 if opens else 10
            else:
                closed = 100 - closed if opens else closed
            command = quick.QuickCommand("position", room, "im" if room else None, "shade", closed)
        elif _SHADOW.fullmatch(rest):
            command = quick.QuickCommand("shade", room, "im" if room else None, "shade")
        elif _PRIVACY.fullmatch(rest):
            command = quick.QuickCommand("down", room, "im" if room else None, "shade")
        if command is None:
            return None
        entries, _ = quick.targets(self.house, turn.area, command)
        if command.kind == "slat":
            entries = [e for e in entries if self.house.catalog.has_slats(e)]
        if not entries:
            return self._missing(room, "keine Beschattung, die das kann")
        return await self._run(turn, [(command, entries)])

    def _glare(self, room: str | None, turn: Turn) -> str | None:
        """ "Es ist zu hell" while every light is off: then it is the sun, and the blinds may help."""
        rooms = [room] if room else list(turn.area.rooms)
        lights = self._pool("light", "off", rooms)
        blinds = [e for e in self._pool("shading", "shade", rooms) if (quick.shade_position(self.house, e) or 0) < 50]
        if not lights or not blinds or any(quick.lit(self.house, e) is not False for e in lights):
            return None
        question = "Das Licht ist schon aus. Soll ich beschatten?"
        self._ask(turn, question, [(e, "shade", None) for e in blinds])
        return question

    # ------------------------------------------------------------- heating
    async def _heating(self, norm: str, turn: Turn) -> str | None:
        rest, room, unclear = self._place(norm, turn)
        if unclear:
            return None
        rooms = [room] if room else list(turn.area.rooms)
        if match := _CHILLY.fullmatch(rest):
            freeze = match["freeze"] or match["freeze2"] or ""
            cold = (match["how"] or match["how2"] or match["how3"] or "") in {"kalt", "kühl"} or freeze.startswith("frier")
            much = "viel" in (match["much"] or match["much2"] or match["much3"] or "")
            heaters = self._pool("climate", "temperature", rooms)
            planned = [(quick.QuickCommand("temperature", None, None, "climate", value=target), [e]) for e in heaters
                       if (target := self._co._warmer([e], (1 if cold else -1) * (2 if much else 1))) is not None]
            if not planned:
                return self._missing(room, "keine Heizung, die ich stellen kann")
            reply = await self._run(turn, planned)
            opened, _, _ = overview.open_things(self.house, rooms, gates=False)
            if cold and opened:
                reply += f" Offen {'steht' if len(opened) == 1 else 'stehen'} dort allerdings {overview.joined(opened)}."
            return reply
        if match := _HEAT_OFF.fullmatch(_WHOLE.sub(" ", rest).strip() if _WHOLE.search(rest) else rest):
            whole = _WHOLE.search(rest) is not None or "heizungen" in rest
            heaters = self._pool("climate", "temperature", None if whole else rooms)
            if not heaters:
                return self._missing(room, "keine Heizung, die ich stellen kann")
            where = " im ganzen Haus" if whole else f" {saying.room_phrase(room)}" if room else ""
            if match["state"].split()[-1] in {"an", "ein", "einschalten", "anmachen"}:
                return await self._run(turn, [(quick.QuickCommand("mode", None, None, "climate", 0, scene="automatik"), heaters)])
            question = f"Ganz ausschalten kann ich die Heizung nicht, sonst drohen Frostschäden. Soll ich sie{where} auf {LOW_C:.0f} Grad senken?"
            self._ask(turn, question, [(e, "temperature", LOW_C) for e in heaters], done=f"Ich senke die Heizung{where} auf {LOW_C:.0f} Grad")
            return question
        return None

    # ------------------------------------------------------ coming and going
    def _ask(self, turn: Turn, question: str, actions: list[tuple["Entry", str, Any]], **state: Any) -> None:
        turn.pending = Pending("house", question, lang="de", person_id=turn.person_id,
                               state={"actions": [[e.short_id, action, value] for e, action, value in actions if not e.critical], **state})

    def ask_frost(self, turn: Turn, orders: list[tuple["Entry", float]]) -> str:
        """ "Heizung auf 5 Grad": the same worry as "Heizung aus", so the same question before anything is sent."""
        degrees = f"{min(value for _, value in orders):g}".replace(".", ",")
        rooms = list(dict.fromkeys(e.room for e, _ in orders if e.room))
        where = f" {overview.joined([saying.room_phrase(r) for r in rooms])}" if rooms else ""
        question = f"Bei {degrees} Grad drohen Frostschäden. Soll ich die Heizung{where} wirklich so weit senken?"
        self._ask(turn, question, [(e, "temperature", value) for e, value in orders], done=f"Ich stelle die Heizung{where} auf {degrees} Grad", strict=True)
        return question

    async def confirmed(self, state: dict, turn: Turn) -> str:
        """The yes to a question asked here. Every device is looked up again and stays out when it was locked since."""
        orders = [(e, action, value, None) for key, action, value in state["actions"]
                  if (e := self.house.catalog.get(key)) is not None and e.allowed and not e.critical and action in ACTIONS.get(e.type, ())]
        if not orders:
            return "Dafür ist kein Gerät mehr freigegeben."
        file = self.house.config.data_dir / _AWAY_FILE
        if state.get("remember"):
            before = {e.uuid: t for e, action, _, _ in orders if action == "temperature"
                      and isinstance(t := self.house.miniserver.state(e.uuid, "tempTarget"), (int, float))}
            if before:
                file.write_text(json.dumps(before), "utf-8")
        results = await self.house.brain.runner.execute_all(orders, turn)
        missing = [e.name for (e, *_), result in zip(orders, results) if not result.get("ok")]
        if state.get("back") and not missing:
            file.unlink(missing_ok=True)
        if missing:
            return f"Nicht alles hat geklappt. Keine Reaktion von {overview.joined(missing)}."
        return f"{state.get('done') or 'Erledigt'}."

    def _doors(self, said: str, turn: Turn) -> str | None:
        """ "Wir fahren weg", "ich bin wieder da", "ich gehe schlafen": what is open and on, and what may be switched."""
        if _RETURN.fullmatch(said):
            return self._return(turn)
        if _SLEEP.fullmatch(said):
            return self._sleep(said, turn)
        if _LEAVE.fullmatch(said) and _LEAVE_WORD.search(said):
            return self._leave(said, turn)
        return None

    def _lit(self) -> list["Entry"]:
        return [e for e in self._pool("light", "off", None) if quick.lit(self.house, e)]

    def _open_line(self) -> str:
        names, unnamed, known = overview.open_things(self.house)
        if unnamed:
            names = names + ["ein weiteres Fenster" if unnamed == 1 else f"{unnamed} weitere Fenster"]
        if names:
            return f"Offen {'ist' if len(names) == 1 else 'sind'} noch {overview.joined(names)}."
        return "Fenster und Türen sind zu." if known else ""

    def _leave(self, said: str, turn: Turn) -> str:
        long = _LONG.search(said) is not None
        lit = self._lit()
        told, wishes, actions = [self._open_line()], [], []
        if lit:
            told.append(f"Licht brennt noch {overview.joined(list(dict.fromkeys(saying.room_phrase(e.room) if e.room else e.name for e in lit)))}.")
            wishes.append("alle Lichter ausschalten")
            actions += [(e, "off", None) for e in lit]
        if long:
            heaters = [e for e in self._pool("climate", "temperature", None)
                       if isinstance(t := self.house.miniserver.state(e.uuid, "tempTarget"), (int, float)) and t > HOLIDAY_C]
            if heaters:
                wishes.append(f"die Heizung auf {HOLIDAY_C:.0f} Grad senken")
                actions += [(e, "temperature", HOLIDAY_C) for e in heaters]
        bye = "Dann wünsche ich eine gute Reise." if long else "Dann bis später."
        if not actions:
            return " ".join(filter(None, [told[0], "Alle Lichter sind aus.", bye]))
        question = " ".join(filter(None, told)) + f" Soll ich {' und '.join(wishes)}?"
        self._ask(turn, question, actions, remember=long, done=f"Erledigt. {bye[:-1]}")
        return question

    def _sleep(self, said: str, turn: Turn) -> str | None:
        if said.startswith("gute nacht"):
            command = quick.QuickCommand("scene", None, None, "mood", scene="gute nacht")
            if quick.targets(self.house, turn.area, command)[0]:
                return None  # The house has a mood of that name, with its own way of asking about open doors.
        lit = self._lit()
        now = datetime.now(self.house.settings.tz)
        alarm = next((t for t in self.house.timers.list() if t["label"] == "Wecker" and t["due_at"] - time.time() < 24 * 3600), None)
        told = [self._open_line()]
        if alarm:
            told.append(f"Der Wecker klingelt {date_text(datetime.fromtimestamp(alarm['due_at'], now.tzinfo), now)}.")
        anrede = f", {name}" if (name := self._co._anrede(turn)) else ""
        if not lit:
            return " ".join(filter(None, [*told, f"Alle Lichter sind aus. Gute Nacht{anrede}."]))
        told.append(f"Licht brennt noch {overview.joined(list(dict.fromkeys(saying.room_phrase(e.room) if e.room else e.name for e in lit)))}.")
        question = " ".join(filter(None, told)) + " Soll ich alle Lichter ausschalten?"
        self._ask(turn, question, [(e, "off", None) for e in lit], done=f"Die Lichter gehen aus. Gute Nacht{anrede}")
        return question

    def _return(self, turn: Turn) -> str:
        anrede = f", {name}" if (name := self._co._anrede(turn)) else ""
        hello = f"Willkommen zurück{anrede}."
        file = self.house.config.data_dir / _AWAY_FILE
        try:
            before = json.loads(file.read_text("utf-8")) if file.exists() else {}
        except (OSError, ValueError):
            before = {}
        heaters = [(e, "temperature", float(before[e.uuid])) for e in self._pool("climate", "temperature", None)
                   if isinstance(before.get(e.uuid), (int, float)) and 5 <= before[e.uuid] <= 30]
        if heaters:
            question = f"{hello} Soll ich die Heizung wieder auf die Werte von vor der Abreise stellen?"
            self._ask(turn, question, heaters, back=True, done="Die Heizung läuft wieder wie zuvor")
            return question
        names, unnamed, _ = overview.open_things(self.house)
        return hello + (f" {self._open_line()}" if names or unnamed else "")
