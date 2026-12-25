"""Questions about the whole house, answered from the states: no Gemini, nothing is ever switched here.

"Welcher Raum ist am wärmsten?", "Welche Lichter sind an?", "Welche Rollos sind unten?", "Ist es im Bad wärmer als im
Büro?", "Wie warm war es gestern im Schnitt im Bad?", "Ist es kälter als gestern?", "Welche Geräte gibt es im Bad?",
"Was kannst du mit den Rollos?".
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .. import overview
from ..agenda import holds
from . import dialog, quick, saying, slots
from .tools import Turn

if TYPE_CHECKING:
    from ..house import House
    from ..loxone.catalog import Entry

_FILL = r"(?: (?:gerade|momentan|aktuell|jetzt|denn|noch|eigentlich|zurzeit|überhaupt|alles|alle|so|im haus|bei uns|hier))*"
_ROOMS_WORD = r"(?:räumen?|zimmern?|raum)"
_HOUSE = rf"(?:in (?:allen|den|jedem) {_ROOMS_WORD}|überall|im (?:ganzen |gesamten )?haus|im ganzen gebäude)"
_EXTREME = re.compile(rf"(?:welche[rs]? (?:raum|zimmer) ist|in welchem (?:raum|zimmer) ist es|wo ist es|was ist (?:der|das)|welche[rs]? ist (?:der|das)){_FILL} "
                      rf"(?:am )?(?P<how>wärmste|kälteste|kühlste)[nrs]?(?: (?:raum|zimmer))?{_FILL}")
_TEMPERATURE = re.compile(r"(?:(?:was|wie|welche) (?:ist|haben wir für) (?:die |eine )?)?(?:(?:die )?(?:aktuelle )?)(?:(?P<outside>außentemperatur)|(?:raum)?temperatur (?P<where>(?:im|in der|auf der|hier|draußen).*))")
_ALL_TEMPS = re.compile(rf"(?:wie (?:warm|kalt) ist es{_FILL} {_HOUSE}|wie (?:sind|ist) die (?:raum)?temperatur(?:en)?{_FILL}(?: {_HOUSE})|"
                        rf"(?:alle )?(?:raum)?temperaturen(?: {_HOUSE})?|wie (?:warm|kalt) sind (?:alle|die) {_ROOMS_WORD}{_FILL})")
_FLOOR_TEMPS = re.compile(rf"wie (?:warm|kalt) ist es{_FILL} (?:im )?(?P<floor>{'|'.join(slots.FLOOR_WORDS)}){_FILL}")
_VERSUS = re.compile(rf"(?:ist es{_FILL} (?P<a>.+?){_FILL} (?P<how>wärmer|kälter|kühler) als (?P<b>.+?)|"
                     r"wo ist es (?P<how2>wärmer|kälter|kühler) (?P<a2>.+?) oder (?P<b2>.+?)|ist es (?P<how3>wärmer|kälter|kühler) (?P<a3>.+?) als (?P<b3>.+?))")
_YESTERDAY = re.compile(rf"ist es{_FILL}(?: (?P<where>.+?))? (?P<how>wärmer|kälter|kühler) als gestern(?: um diese zeit)?")
_TREND = re.compile(rf"(?:wird es{_FILL}(?: (?P<where>.+?))? (?P<how>wärmer|kälter|kühler)|(?P<move>steigt|fällt|sinkt) die temperatur(?: (?P<where2>.+?))?)")
_OUT_OF_RANGE = re.compile(rf"(?:welche {_ROOMS_WORD} sind{_FILL} (?P<how>zu kalt|zu warm|zu kühl)|(?:wo|ist es irgendwo|ist es wo){_FILL}(?: ist es)?{_FILL} (?P<how2>zu kalt|zu warm|zu kühl)|"
                           rf"(?:welche {_ROOMS_WORD} sind|wo ist es){_FILL} (?P<side>wärmer|kälter|unter|über)(?: als)? (?P<limit>\d+(?:\.\d+)?) grad)")
_MEAN = re.compile(r"(?:wie (?:warm|kalt) (?:war|ist) es|(?:wie|was) (?:war|ist)(?: die)?)\b(?P<rest>.*)")
_STAT = {"mean": re.compile(r"\b(?:im (?:schnitt|durchschnitt|mittel)|durchschnitt\w*|durchschnittlich\w*|mittlere\w*)\b"),
         "max": re.compile(r"\b(?:höchste\w*|höchst\w*|maximal\w*|höchstens)\b"), "min": re.compile(r"\b(?:niedrigste\w*|tiefste\w*|tiefst\w*|minimal\w*)\b")}
_SPANS = ((r"(?:in |während )?(?:den|der) (?:letzten|vergangenen) (?P<n>\d+) (?P<unit>stunden|tagen?)|(?P<n2>\d+) (?P<unit2>stunden|tage)", None),
          (r"(?:in )?(?:der |die )?(?:letzten?|vergangenen?|diese[rn]?) woche", 7 * 24), (r"gestern", "yesterday"), (r"heute nacht|letzte nacht|in der nacht", "night"), (r"heute", "today"))
_COUNT = re.compile(rf"(?:wie viele|welche(?= tore)) (?P<what>fenster und türen|türen und fenster|fenster|türen|tore|rollos|rollläden|rolläden|rolladen|jalousien|raffstores)"
                    rf"(?: (?:sind|stehen|habe ich|haben wir)){_FILL} (?P<how>offen|auf|geöffnet|gekippt|zu|geschlossen|unten|runter|oben|hoch){_FILL}")
_NUMBERS = ("kein", "ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf")
_LIT_WHERE = re.compile(r"\b(?:überall|irgendwo) (?=(?:das |die )?(?:licht|lichter|lampen?)\b)")
_LIT = re.compile(rf"(?:welche[s]? (?:licht(?:er)?|lampen?) (?:sind|ist|brennt|brennen|leuchtet|leuchten){_FILL}(?: an| eingeschaltet)?{_FILL}|"
                  rf"wo (?:brennt|brennen|ist|sind|leuchtet){_FILL}(?: das| die)?{_FILL} (?:licht(?:er)?|lampen?){_FILL}(?: an)?|"
                  rf"in welche[mn] {_ROOMS_WORD} (?:brennt|ist){_FILL}(?: das)? licht{_FILL}(?: an)?|wie viele (?:lichter|lampen) (?:sind|brennen){_FILL}(?: an)?)")
_BLINDS = re.compile(rf"welche (?:rollos|rollläden|rolläden|rolladen|jalousien|raffstores|beschattung(?:en)?) (?:sind|stehen){_FILL} (?P<how>unten|zu|geschlossen|runter|oben|offen|auf|hoch|halb(?: \w+)?)")
_SOMEONE = re.compile(rf"(?:wo ist{_FILL} jemand|in welche[mn] {_ROOMS_WORD} ist{_FILL} jemand|ist{_FILL} jemand{_FILL}(?: (?:da|zu ?hause|daheim|im haus))|ist{_FILL} (?:einer|wer) (?:da|zu ?hause)|ist da(?: noch)? jemand)")
_MOODS = re.compile(rf"(?:welche|was für) (?:licht)?(?:stimmungen|szenen) (?:gibt es|hast du|habe ich|haben wir|kennst du|kann ich (?:schalten|einstellen)){_FILL}")
_DEVICES = re.compile(rf"(?:(?:welche|was für) (?P<kind>geräte|lichter|lampen|rollos|jalousien|rollläden|rolläden|heizungen|sensoren|fenster) "
                      rf"(?:gibt es|hast du|habe ich|haben wir|kennst du|sind (?:hier |dort )?(?:freigegeben|eingerichtet|vorhanden)|kann ich{_FILL} (?:schalten|steuern|bedienen)|kannst du{_FILL} (?:schalten|steuern|bedienen))|"
                      rf"was (?:kannst du|kann ich|lässt sich){_FILL} (?:schalten|steuern|bedienen|machen)|was gibt es{_FILL}(?: (?:zu schalten|zu steuern|für geräte|an geräten)))")
_HELP = re.compile(rf"(?:was kannst du{_FILL}(?: für (?:mich|uns) tun)?|hilfe|(?:kannst du mir )?hilf mir|was (?:kann|darf|soll) ich(?: dich| dir| zu dir)?{_FILL} (?:sagen|fragen)|"
                   r"(?:welche|was für) (?:befehle|funktionen|kommandos) (?:gibt es|kennst du|verstehst du|hast du|kannst du)|wie (?:kann|soll) ich (?:dich|mit dir) (?:bedienen|sprechen|reden))")
_HELP_ABOUT = re.compile(r"(?:was kannst du (?:alles )?(?:mit|bei|beim|über|zu|zum|zur|an) |hilfe (?:zu|zum|zur|bei|beim|für) |was kann ich (?:alles )?(?:mit|zu|zum|zur|bei|beim) |wie (?:bediene|steuere|benutze) ich )"
                         r"(?:(?:dem|der|den|das|die|deinen|einem|einer) )?(?P<topic>[a-zäöüß]+)(?: (?:machen|sagen|tun|alles))*")
HELP = (
    ("licht lichter lampen beleuchtung stimmungen szenen", "Licht: „Licht im Bad auf 30 Prozent“, „Alle Lichter außer im Flur aus“, „Nur die Stehlampe an“, „Halb so hell“, „Licht zum Lesen“ "
     "oder „Dimm das Licht in zehn Minuten langsam aus“."),
    ("rollo rollos rollläden jalousie jalousien beschattung lamellen", "Beschattung: „Rollos im Büro halb zu“, „Alle Rollos oben runter“, „Lamellen waagerecht“, „Mach Schatten“ oder „Stopp“, solange sie fahren."),
    ("heizung heizungen temperatur temperaturen wärme klima", "Heizung: „Bad auf 23 Grad“, „Mir ist kalt“, „Heizung im Bad für eine Stunde auf 24 Grad“, „Alle Heizungen auf 18 Grad“ oder „Welcher Raum ist am wärmsten?“"),
    ("timer wecker erinnerung erinnerungen küchenwecker", "Timer: „Nudel-Timer acht Minuten“, „Wie lange noch bei den Nudeln?“, „Weck mich um halb sieben“, „Verschieb den Wecker auf acht“, "
     "„Welche Erinnerungen habe ich?“ und nach dem Klingeln „Noch fünf Minuten“."),
    ("regeln regel ablauf abläufe zeitplan zeitpläne automatik automation", "Abläufe: „Fahr werktags um sieben die Rollos hoch“, „Wenn es dunkel ist und jemand im Flur ist, mach das Licht im Flur an“ oder „Welche Abläufe gibt es?“"),
    ("musik radio lautsprecher", "Musik: „Musik an“, „Lauter“, „Nächster Titel“ oder „Musik auf 20 Prozent“."),
    ("fenster türen tür tor tore garagentor alarm alarmanlage sicherheit", "Fenster und Tore: „Ist alles zu?“ und „Sag Bescheid, wenn das Garagentor länger als zehn Minuten offen ist“. Tore und Alarm bediene ich nur nach Ihrem Ja."),
    ("liste listen einkaufsliste notizen notiz", "Listen: „Setz Milch auf die Einkaufsliste“, „Was steht auf der Einkaufsliste?“ und „Merk dir, dass die Mülltonne freitags geleert wird“."),
    ("strom verbrauch energie verlauf werte messwerte", "Messwerte: „Wie viel Strom verbrauchen wir gerade?“, „Wie warm war es gestern im Schnitt im Bad?“ oder „Wann wurde das Garagentor geöffnet?“"),
    ("abwesenheit urlaub schlafen", "Gehen und Kommen: „Wir fahren weg“, „Ich gehe schlafen“ und „Ich bin wieder da“. Ich sage, was offen oder an ist, und schalte erst nach Ihrem Ja."),
)
_KIND_OF = {"lichter": "light", "lampen": "light", "rollos": "shading", "jalousien": "shading", "rollläden": "shading", "rolläden": "shading",
            "heizungen": "climate", "sensoren": "sensor", "fenster": "window"}


def degrees(value: float) -> str:
    return f"{value:.1f}".replace(".", ",").replace(",0", "") + " Grad"


class Survey:
    def __init__(self, house: "House"):
        self.house = house

    async def handle(self, turn: Turn) -> str | None:
        if turn.lang != "de" or len(turn.text) > 140:
            return None
        said = dialog.plain(re.sub(r"%", " prozent", turn.text))
        said = re.sub(r"^(?:(?:und|ach|also|ok|okay|sag|sage|verrat|kannst du|könntest du)(?: (?:mir|uns|sagen))* )+", "", said)
        norm = self.house.coordinator.normalized(said)
        for question in (self._temperature, self._extreme, self._out_of_range, self._yesterday, self._versus, self._trend, self._statistics, self._all_temps, self._count,
                         self._lights, self._blinds, self._someone, self._moods, self._devices, self._help):
            for text in dict.fromkeys((said, norm)):
                if (reply := question(text, turn)) is not None:
                    return self.house.miniserver.qualify_reading(reply, "de") if question not in (self._devices, self._help, self._moods) else reply
        return None

    # -------------------------------------------------------------- readings
    def _controllers(self, rooms: list[str] | None = None) -> list[tuple["Entry", float]]:
        state = self.house.miniserver.state
        return [(e, float(value)) for e in self.house.catalog.entries(only_allowed=True) if e.type == "IRoomControllerV2" and e.room
                and (rooms is None or e.room in rooms) and isinstance(value := state(e.uuid, "tempActual"), (int, float))]

    def _outside(self) -> "Entry | None":
        return next((e for e in self.house.catalog.entries(only_allowed=True) if e.type == "InfoOnlyAnalog"
                     and quick._OUTSIDE.search(e.name) and quick._TEMP_WORDS.search(e.name)), None)

    def _spot(self, words: str | None, turn: Turn) -> tuple[str, "Entry", float] | None:
        """(how to say the place, what measures it, the temperature) for "im Bad", "draußen", "hier"."""
        words = (words or "hier").strip()
        if re.fullmatch(r"(?:draußen|draussen|im freien|außen)", words):
            entry, place, key = self._outside(), "draußen", "value"
        else:
            rooms = turn.area.rooms if words in {"hier", "drinnen", "drin"} else dialog.places(words, self.house.coordinator.room_names(), None)
            found = self._controllers(rooms) if rooms and dialog.HOUSE not in rooms else []
            if len(found) != 1:
                return None
            entry, place, key = found[0][0], saying.room_phrase(found[0][0].room), "tempActual"
        value = self.house.miniserver.state(entry.uuid, key) if entry else None
        return (place, entry, float(value)) if entry is not None and isinstance(value, (int, float)) else None

    def _temperature(self, text: str, turn: Turn) -> str | None:
        """ "Was ist die Außentemperatur?", "Sag mir die Temperatur im Bad"."""
        match = _TEMPERATURE.fullmatch(text)
        spot = self._spot("draußen" if match["outside"] else match["where"], turn) if match else None
        return f"{spot[0][:1].upper()}{spot[0][1:]} sind es {degrees(spot[2])}." if spot else None

    def _extreme(self, text: str, turn: Turn) -> str | None:
        match = _EXTREME.fullmatch(text)
        if match is None:
            return None
        rooms = sorted(self._controllers(), key=lambda item: item[1], reverse=match["how"] == "wärmste")
        if not rooms:
            return "Aus keinem Raum liegt mir eine Temperatur vor."
        entry, value = rooms[0]
        best, last = f"Am {match['how']}n ist es {saying.room_phrase(entry.room)} mit {degrees(value)}", rooms[-1]
        if len(rooms) == 1:
            return best + "."
        return f"{best}, am {'kältesten' if match['how'] == 'wärmste' else 'wärmsten'} {saying.room_phrase(last[0].room)} mit {degrees(last[1])}."

    def _all_temps(self, text: str, turn: Turn) -> str | None:
        rooms = None
        if floor := _FLOOR_TEMPS.fullmatch(text):
            rooms = self.house.aliases.floor(floor["floor"])
            if not rooms:
                return None
        elif not _ALL_TEMPS.fullmatch(text):
            return None
        found = sorted(self._controllers(rooms), key=lambda item: -item[1])
        if not found:
            return "Von dort liegt mir keine Temperatur vor." if rooms else "Aus keinem Raum liegt mir eine Temperatur vor."
        lines = [f"{saying.room_phrase(e.room)} {degrees(value)}" for e, value in found]
        shown = overview.joined(lines, 8)
        return shown[:1].upper() + shown[1:] + "."

    def _versus(self, text: str, turn: Turn) -> str | None:
        match = _VERSUS.fullmatch(text)
        if match is None:
            return None
        one, two = self._spot(match["a"] or match["a2"] or match["a3"], turn), self._spot(match["b"] or match["b2"] or match["b3"], turn)
        if one is None or two is None:
            return None
        how = match["how"] or match["how2"] or match["how3"]
        gap = one[2] - two[2]
        facts = f"{one[0]} sind es {degrees(one[2])}, {two[0]} {degrees(two[2])}"
        if abs(gap) < 0.1:
            return f"Es ist gleich warm: {facts}."
        if match["how2"]:
            place = one[0] if (gap > 0) == (how == "wärmer") else two[0]
            return f"{place[:1].upper()}{place[1:]} ist es {how}: {facts}."
        return f"{'Ja' if (gap > 0) == (how == 'wärmer') else 'Nein'}: {facts}."

    def _yesterday(self, text: str, turn: Turn) -> str | None:
        match = _YESTERDAY.fullmatch(text)
        if match is None or (spot := self._spot(match["where"] or ("draußen" if self._outside() else "hier"), turn)) is None:
            return None
        then = time.time() - 24 * 3600
        near = sorted((c for c in self.house.history.changes(spot[1].uuid, then - 3600) if c.number is not None and c.ts <= then + 3600), key=lambda c: abs(c.ts - then))
        where = spot[0][:1].upper() + spot[0][1:]
        if not near:
            return f"{where} sind es {degrees(spot[2])}. Von gestern um diese Zeit habe ich keinen Wert."
        gap = spot[2] - near[0].number
        if abs(gap) < 0.3:
            return f"Es ist fast gleich. {where} sind es {degrees(spot[2])}, gestern um diese Zeit waren es {degrees(near[0].number)}."
        yes = (gap > 0) == (match["how"] == "wärmer")
        return f"{'Ja' if yes else 'Nein'}. {where} sind es {degrees(spot[2])}, gestern um diese Zeit waren es {degrees(near[0].number)}."

    def _trend(self, text: str, turn: Turn) -> str | None:
        match = _TREND.fullmatch(text)
        if match is None or not (match["where"] or match["move"]) or (spot := self._spot(match["where"] or match["where2"], turn)) is None:
            return None  # A bare "Wird es wärmer?" asks about the weather.
        past = [c for c in self.house.history.changes(spot[1].uuid, time.time() - 3 * 3600) if c.number is not None and c.ts < time.time() - 1200]
        where = spot[0][:1].upper() + spot[0][1:]
        if not past:
            return f"{where} sind es {degrees(spot[2])}. Für einen Verlauf fehlen mir noch Werte."
        gap = spot[2] - past[0].number
        ago = max(1, round((time.time() - past[0].ts) / 3600))
        trend = "Die Temperatur ist fast gleich geblieben" if abs(gap) < 0.2 else f"Es wird {'wärmer' if gap > 0 else 'kälter'}"
        return f"{trend}. {where} sind es {degrees(spot[2])}, vor {'einer Stunde' if ago == 1 else f'{ago} Stunden'} waren es {degrees(past[0].number)}."

    def _out_of_range(self, text: str, turn: Turn) -> str | None:
        match = _OUT_OF_RANGE.fullmatch(text)
        if match is None:
            return None
        state, cold, found = self.house.miniserver.state, False, []
        if match["side"]:
            cold, limit = match["side"] in {"kälter", "unter"}, float(match["limit"])
            found = [(e, v) for e, v in self._controllers() if (v < limit if cold else v > limit)]
            nothing = f"In keinem Raum sind es {'unter' if cold else 'über'} {degrees(limit)}."
        else:
            cold = (match["how"] or match["how2"]) != "zu warm"
            for entry, value in self._controllers():
                target = state(entry.uuid, "tempTarget")
                if isinstance(target, (int, float)) and (value < target - 0.7 if cold else value > target + 1.5):
                    found.append((entry, value))
            nothing = f"Kein Raum ist deutlich {'kälter' if cold else 'wärmer'} als eingestellt."
        if not found:
            return nothing
        found.sort(key=lambda item: item[1], reverse=not cold)
        told = overview.joined([f"{saying.room_phrase(e.room)} mit {degrees(v)}" for e, v in found])
        return f"{'Unter' if cold else 'Über'} {'dem Wert' if match['side'] else 'der eingestellten Temperatur'} liegt es {told}."

    def _statistics(self, text: str, turn: Turn) -> str | None:
        """ "Wie warm war es gestern im Schnitt im Bad?", "Was war heute die höchste Temperatur draußen?"."""
        kind = next((k for k, p in _STAT.items() if p.search(text)), None)
        if kind is None or not _MEAN.match(text) or "temperatur" not in text and not re.search(r"\b(?:warm|kalt)\b", text):
            return None
        now = datetime.now(self.house.settings.tz)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        since, until, named = midnight, now, "heute"
        rest = text
        for pattern, span in _SPANS:
            if match := re.search(rf"\b(?:{pattern})\b", text):
                rest = text[:match.start()] + " " + text[match.end():]
                if span is None:
                    count, unit = int(match["n"] or match["n2"]), match["unit"] or match["unit2"]
                    hours = count * (1 if unit.startswith("stunde") else 24)
                    since, named = now - timedelta(hours=min(hours, 14 * 24)), f"in den letzten {count} {'Stunden' if unit.startswith('stunde') else 'Tagen'}"
                elif span == "yesterday":
                    since, until, named = midnight - timedelta(days=1), midnight, "gestern"
                elif span == "night":
                    since, until, named = midnight - timedelta(hours=2), min(now, midnight + timedelta(hours=7)), "in der Nacht"
                elif isinstance(span, int):
                    since, named = now - timedelta(hours=span), "in den letzten sieben Tagen"
                break
        for pattern in _STAT.values():
            rest = pattern.sub(" ", rest)
        rest = re.sub(r"^(?:wie (?:warm|kalt) (?:war|ist) es|(?:wie|was) (?:war|ist)(?: die)?)\b|\b(?:die|temperatur|raumtemperatur|grad|heute)\b", " ", rest)
        spot = self._spot(re.sub(r"\s+", " ", rest).strip() or None, turn)
        if spot is None:
            return None
        numbers = [c for c in self.house.history.changes(spot[1].uuid, since.timestamp()) if c.number is not None and c.ts <= until.timestamp()]
        if not numbers:
            return f"Für {spot[0]} habe ich aus dieser Zeit noch keine Werte." if spot[0] == "draußen" else f"Aus dieser Zeit habe ich {spot[0]} noch keine Werte."
        if kind == "mean":
            # Each reading counts for the time until the next one: a gap in the log must not shift the average.
            ends = [c.ts for c in numbers[1:]] + [min(until.timestamp(), numbers[-1].ts + 600)]
            weights = [max(1.0, min(3600.0, end - c.ts)) for c, end in zip(numbers, ends)]
            value = sum(c.number * w for c, w in zip(numbers, weights)) / sum(weights)
            return f"{named[:1].upper()}{named[1:]} waren es {spot[0]} im Schnitt {degrees(value)}."
        best = (max if kind == "max" else min)(numbers, key=lambda c: c.number)
        at = datetime.fromtimestamp(best.ts, now.tzinfo)
        return f"{named[:1].upper()}{named[1:]} waren es {spot[0]} {'höchstens' if kind == 'max' else 'mindestens'} {degrees(best.number)}, gegen {at.hour} Uhr."

    # --------------------------------------------------------------- states
    def _lights(self, text: str, turn: Turn) -> str | None:
        rooms, unknown, _ = slots._rooms(text, self.house.coordinator.room_names(), turn.area)
        if rooms or not _LIT.fullmatch(_LIT_WHERE.sub("", text)):
            return None
        entries = quick.targets(self.house, turn.area, quick.QuickCommand("off", None, None, "light", scope="house"))[0]
        lit = [e for e in entries if quick.lit(self.house, e)]
        if turn.session is not None:
            turn.session.last_targets, turn.session.targets_speaker = [e.short_id for e in lit], turn.person_id
        if not lit:
            return "Alle Lichter sind aus." if any(quick.lit(self.house, e) is not None for e in entries) else "Kein Licht meldet mir gerade seinen Zustand."
        names = []
        for entry in lit:
            level = quick.brightness(self.house, entry)
            place = saying.room_phrase(entry.room) if entry.room and entry.type == "LightControllerV2" else overview._spoken(entry)
            names.append(place + (f" auf {level} Prozent" if level and level < 100 else ""))
        return f"Licht brennt {overview.joined(names, 6)}."

    def _count(self, text: str, turn: Turn) -> str | None:
        """ "Wie viele Fenster sind offen?": the number first, then which."""
        text, rooms, unknown = self._room_in(text, turn)
        match = _COUNT.fullmatch(text)
        if match is None or unknown:
            return None
        what, how, house = match["what"], match["how"], self.house
        where = f" {saying.room_phrase(rooms[0])}" if len(rooms) == 1 else ""
        opened = how in {"offen", "auf", "geöffnet", "gekippt", "oben", "hoch"}
        if what not in {"tore", "türen", "fenster"} and "und" not in what:
            blinds = [(e, p) for e in house.catalog.entries(only_allowed=True) if e.type == "Jalousie" and not house.catalog.is_awning(e)
                      and (not rooms or e.room in rooms) and (p := quick.shade_position(house, e)) is not None]
            if not blinds:
                return f"Die Beschattung meldet mir{where} gerade keinen Stand."
            found = [overview._spoken(e) for e, p in blinds if (p <= 2 if opened else p >= 98)]
            return self._counted(found, 0, ("Rollo", "Rollos"), "ganz oben" if opened else "ganz unten", where)
        if what == "tore":
            gates = [(e, state) for e in house.catalog.entries(only_allowed=True) if e.type == "Gate" and (not rooms or e.room in rooms)
                     and (state := holds(house, e, "open")) is not None]
            if not gates:
                return f"Von einem Tor{where} liegt mir kein Zustand vor."
            return self._counted([overview._spoken(e) for e, state in gates if state == opened], 0, ("Tor", "Tore"), "offen" if opened else "zu", where)
        if not opened:
            closed = [n for e in house.catalog.entries(only_allowed=True) if e.type == "WindowMonitor" and (not rooms or e.room in rooms)
                      and isinstance(n := house.miniserver.state(e.uuid, "numClosed"), (int, float))]
            if not closed or rooms:
                return f"Wie viele{where} zu sind, meldet mir das Haus nicht. Ich kann Ihnen sagen, was offen ist."
            return self._counted([], int(sum(closed)), ("Fenster oder Tür", "Fenster oder Türen"), "zu", where)
        names, unnamed, known = overview.open_things(house, rooms or None, gates=False)
        if not known:
            return f"Von Fenstern und Türen{where} liegt mir kein Zustand vor."
        if how == "gekippt" and not unnamed:
            names = [n for n in names if n.endswith("(gekippt)")]
        if unnamed or "und" in what:
            nouns = ("Fenster oder Tür", "Fenster oder Türen")  # The monitor counts both and does not say which.
        else:
            doors = what == "türen"
            names = [n for n in names if bool(re.search(r"tür", n, re.I)) == doors]
            nouns = ("Tür", "Türen") if doors else ("Fenster", "Fenster")
        return self._counted(names, unnamed, nouns, "gekippt" if how == "gekippt" and not unnamed else "offen", where)

    @staticmethod
    def _counted(names: list[str], unnamed: int, nouns: tuple[str, str], state: str, where: str) -> str:
        count = len(names) + unnamed
        names = [n.replace(where, "") for n in names] if where else names
        feminine = nouns[0].endswith("Tür") and not nouns[0].startswith("Fenster")
        if not count:
            return f"{'Keine' if feminine else 'Kein'} {nouns[0]}{where} ist {state}."
        number = _NUMBERS[count].capitalize() if count < len(_NUMBERS) else str(count)
        first = f"{number + 'e' if feminine and count == 1 else number} {nouns[0] if count == 1 else nouns[1]}{where} {'ist' if count == 1 else 'sind'} {state}"
        return f"{first}: {overview.joined(names, 6)}." if names and not unnamed else f"{first}, darunter {overview.joined(names, 6)}." if names else f"{first}."

    def _blinds(self, text: str, turn: Turn) -> str | None:
        match = _BLINDS.fullmatch(text)
        if match is None:
            return None
        down, half = match["how"] in {"unten", "zu", "geschlossen", "runter"}, match["how"].startswith("halb")
        blinds = [(e, quick.shade_position(self.house, e)) for e in self.house.catalog.entries(only_allowed=True)
                  if e.type == "Jalousie" and not self.house.catalog.is_awning(e)]
        known = [(e, p) for e, p in blinds if p is not None]
        if not known:
            return "Die Beschattung meldet mir gerade keinen Stand."
        found = [e for e, p in known if (2 < p < 98 if half else p >= 98 if down else p <= 2)]
        what = "halb geschlossen" if half else "unten" if down else "oben"
        if turn.session is not None:
            turn.session.last_targets, turn.session.targets_speaker = [e.short_id for e in found], turn.person_id
        partly = [(e, p) for e, p in known if 2 < p < 98] if not half else []
        rest = f" Dazu {overview.joined([f'{overview._spoken(e)} zu {p} Prozent' for e, p in partly])}." if partly and down else ""
        if not found:
            return f"Ganz {what} ist gerade keines." + rest if not half else "Halb geschlossen ist gerade keines."
        if len(found) == len(known):
            return f"Alle sind {what}."
        verb = "ist" if len(found) == 1 else "sind"
        return f"{what[:1].upper()}{what[1:]} {verb} {overview.joined([overview._spoken(e) for e in found], 6)}." + rest

    def _someone(self, text: str, turn: Turn) -> str | None:
        if not _SOMEONE.fullmatch(text):
            return None
        sensors = [(e, holds(self.house, e, "on")) for e in self.house.catalog.entries(only_allowed=True) if e.type == "PresenceDetector"]
        if not any(state is not None for _, state in sensors):
            return "Dafür ist kein Präsenzmelder freigegeben."
        rooms = [saying.room_phrase(e.room) if e.room else e.name for e, state in sensors if state]
        return f"Ein Präsenzmelder erkennt jemanden {overview.joined(rooms)}." if rooms else "Die Präsenzmelder erkennen gerade niemanden."

    # -------------------------------------------------------------- devices
    def _room_in(self, text: str, turn: Turn) -> tuple[str, list[str], bool]:
        """(the sentence without its room, the rooms, whether an unknown place was named)."""
        rooms, unknown, _ = slots._rooms(text, self.house.coordinator.room_names(), turn.area)
        for spoken, room in sorted(self.house.coordinator.room_names().items(), key=lambda item: -len(item[0])):
            if room in rooms:
                text = re.sub(rf"\b(?:(?:im|in der|in dem|auf der|auf dem|am|vom|von der) )?{re.escape(spoken)}\b", " ", text)
        return re.sub(r"\s+", " ", text).strip(), rooms, bool(unknown) and not rooms

    def _moods(self, text: str, turn: Turn) -> str | None:
        text, rooms, unknown = self._room_in(text, turn)
        if unknown or not _MOODS.fullmatch(text):
            return None
        rooms = rooms or turn.area.rooms
        names = [str(m["name"]) for e in self.house.catalog.entries(only_allowed=True) if e.type == "LightControllerV2" and e.room in rooms
                 for m in self.house.catalog.moods(e.uuid, self.house.miniserver.state) if m.get("name") and m.get("id") != 778]
        where = saying.room_phrase(rooms[0]) if len(rooms) == 1 else "hier"
        return f"{where[:1].upper()}{where[1:]} gibt es {overview.joined(list(dict.fromkeys(names)), 10)}." if names else f"{where[:1].upper()}{where[1:]} sind keine Lichtstimmungen eingerichtet."

    def _devices(self, text: str, turn: Turn) -> str | None:
        text, rooms, unknown = self._room_in(text, turn)
        match = _DEVICES.fullmatch(text)
        if match is None or unknown:
            return None
        group = _KIND_OF.get(match["kind"] or "")
        entries = [e for e in self.house.catalog.entries(only_allowed=True) if (e.group == group if group else e.group != "sensor")]
        if rooms:
            entries = [e for e in entries if e.room in rooms]
        where = " und ".join(saying.room_phrase(r) for r in rooms) if rooms else "Im Haus"
        where = where[:1].upper() + where[1:]
        if not entries:
            return f"{where} ist dafür kein Gerät freigegeben."
        if not rooms and len(entries) > 8:
            counts = [(sum(e.group == g and not e.parent for e in entries), one, many) for g, one, many in (
                ("light", "ein Licht", "{} Lichter"), ("shading", "eine Beschattung", "{} Beschattungen"), ("climate", "ein Raumregler", "{} Raumregler"),
                ("window", "ein Fenster", "{} Fenster"), ("gate", "ein Tor", "{} Tore"), ("music", "eine Musikzone", "{} Musikzonen"))]
            told = [one if n == 1 else many.format(n) for n, one, many in counts if n]
            return f"Freigegeben sind {overview.joined(told, 8)}. Fragen Sie nach einem Raum, dann nenne ich die Geräte mit Namen."
        names = []
        for entry in entries:
            circuits = [quick_name(c) for c in entries if c.parent == entry.uuid]
            if entry.parent and any(e.uuid == entry.parent for e in entries):
                continue
            name = saying.thing(entry)  # "Es gibt den Raffstore"
            names.append(f"{name} mit {overview.joined(circuits)}" if circuits else name)
        return f"{where} gibt es {overview.joined(list(dict.fromkeys(names)), 8)}."

    def _help(self, text: str, turn: Turn) -> str | None:
        if match := _HELP_ABOUT.fullmatch(text):
            told = next((line for words, line in HELP if match["topic"] in words.split()), None)
            return told and f"Das geht zum Beispiel. {told}"
        if not _HELP.fullmatch(text):
            return None
        return ("Ich steuere Licht, Beschattung, Heizung und Musik, sage, was offen oder an ist, stelle Timer und Wecker, erinnere Sie, führe Listen "
                "und richte Abläufe ein. Fragen Sie nach einem Thema, zum Beispiel „Was kannst du mit dem Licht?“")


def quick_name(entry: "Entry") -> str:
    return saying._meaningful(entry) or entry.name
