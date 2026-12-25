"""Standing orders by voice: at a time, with the sun, or when something in the house changes. No Gemini needed.

"Fahr werktags um halb sieben die Rollos hoch", "Mach bei Sonnenuntergang das Gartenlicht an",
"Sag mir Bescheid, wenn das Garagentor länger als zehn Minuten offen ist", "Immer wenn die Haustür aufgeht, mach das
Licht im Flur an", "Erinnere mich jeden Montag um 19 Uhr an die Mülltonne", "Welche Regeln gibt es?", "Lösch die
Regel für das Gartenlicht".

A sentence is only taken when every part of it is understood: the moment, the device and the order. Everything
else is left to the caller, which never switches at once what was meant for later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from .. import undo
from ..agenda import DAYS, MONTHS, RuleError, conditions, date_text, limit_text, value_unit
from ..voice.wake import split_wake
from ..loxone.catalog import ACTIONS
from . import quick, saying, slots, when
from .tools import Pending, Turn

if TYPE_CHECKING:
    from ..house import House
    from ..loxone.catalog import Entry

_DAY = "|".join(d.lower() for d in DAYS) + "|sonnabend"
_MONTH = "|".join(m.lower() for m in MONTHS)
_PART = r"früh|morgens?|vormittags?|mittags?|nachmittags?|abends?|nachts?"
_AM = {"früh", "morgen", "vormittag"}
_HOUR = (r"(?:\d{1,2}|ein|eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|dreizehn|vierzehn|fünfzehn|sechzehn|"
         r"siebzehn|achtzehn|neunzehn|zwanzig|einundzwanzig|zweiundzwanzig|dreiundzwanzig)")
_MINUTE = r"(?:\d{1,2}|fünf|zehn|fünfzehn|zwanzig|fünfundzwanzig|dreißig|fünfunddreißig|vierzig|fünfundvierzig|fünfzig|fünfundfünfzig)"
# "um zwei Grad wärmer" is an amount, not a time.
_AMOUNT = r"(?:ein(?:en|e)? )?(?:halbe[ns]? )?(?:grad|prozent|minuten?|stunden?|sekunden?|stufen?|punkte?|höher|tiefer|wärmer|kälter|kühler|heller|dunkler|lauter|leiser)\b"
_CLOCK = re.compile(
    rf"\b(?:(?:um|gegen|ab) )?(?:"
    rf"(?P<quarter>halb|viertel vor|viertel nach|{_MINUTE} (?:minuten )?(?:vor|nach)(?: halb)?) (?P<qhour>{_HOUR})(?: uhr)?"
    rf"|(?P<hour>\d{{1,2}})[:.](?P<minute>\d{{2}})(?: uhr)?"
    rf"|(?P<oclock>{_HOUR}) uhr(?: (?P<past>{_MINUTE}))?"
    rf"|(?<=um )(?P<bare>{_HOUR})(?! (?:(?:minuten )?(?:vor|nach) (?:halb|{_HOUR})\b|{_AMOUNT}))"
    rf"|(?P<name>mitternacht)|(?<=um )(?P<noon>zwölf uhr mittags|mittag))"
    rf"(?: (?P<part>(?:in der |am )?(?:{_PART}))\b(?! um))?(?= |$)")
_CLOCK_WORDS = rf"(?:halb |viertel vor |viertel nach )?(?:\d{{1,2}}[:.]\d{{2}}|{_HOUR})(?: uhr)?(?: {_MINUTE})?(?: (?:{_PART}))?"
_EVERY = (
    (re.compile(r"\b(?:werktags|(?:an |unter )(?:allen |der )?(?:werktagen|wochentagen|woche)|(?:von )?montags? bis freitags?)\b"), (0, 1, 2, 3, 4)),
    (re.compile(r"\b(?:jedes wochenende|am wochenende|an wochenenden)\b"), (5, 6)),
    (re.compile(rf"\b(?:immer )?(?:jeden (?P<part>{_PART})|jede (?P<night>nacht)|jeden tag|täglich|tagtäglich)\b"), tuple(range(7))),
)
_EXCEPT = re.compile(rf"\b(?:außer|ausgenommen|(?:aber |nur )?nicht)(?: am| an| jeden)? (?P<days>(?:{_DAY})s?(?: und (?:am )?(?:{_DAY})s?)*|wochenende)\b")
_WEEKLY = re.compile(
    rf"\b(?:(?P<lead>jeden|immer) (?P<first>(?:{_DAY})s?)|(?P<plain>(?:{_DAY})s))(?: ?(?P<part>früh|morgen|vormittag|mittag|nachmittag|abend))?"
    rf"(?P<more>(?: und (?:jeden )?(?:{_DAY})s?)*)\b")
_ONCE = re.compile(
    rf"\b(?:(?P<rel>heute|übermorgen|(?<!guten )morgen)|(?:am |diesen |am kommenden |am nächsten |kommenden |nächsten )(?P<day>{_DAY})|"
    rf"(?:in der|am) (?P<alone>nacht|abend|vormittag|nachmittag|morgen)(?= um )|"
    rf"am (?P<num>\d{{1,2}}|{'|'.join(['ersten', 'zweiten', 'dritten'])})(?: ?\. ?| )(?P<month>{_MONTH}|\d{{1,2}}\b)\.?(?: ?(?P<year>20\d\d))?)"
    rf"(?: (?P<part>{_PART}))?\b")
_DUSK = r"(?:einbruch der )?(?:dunkelheit|dämmerung)"
_SUN = re.compile(
    rf"\b(?:(?P<ahead>[\wäöüß ]{{3,30}}?(?:minuten?|stunden?|viertelstunde)) (?P<side>vor|nach) (?:dem )?(?P<event>sonnenaufgang|sonnenuntergang)"
    rf"|(?P<near>(?:kurz )?(?:nach|vor)|bei|zum|zu|mit|ab) (?:dem )?(?P<event2>sonnenaufgang|sonnenuntergang)"
    rf"|(?P<when>(?:immer )?(?:wenn|sobald)) (?:die )?sonne (?P<moves>untergeht|untergegangen ist|aufgeht|aufgegangen ist)"
    rf"|(?P<when2>(?:immer )?(?:wenn|sobald)) es (?P<gets>dunkel|hell|dämmert)(?: (?:wird|ist|draußen))*"
    rf"|bei {_DUSK})\b")
_DARK_AFTER_MIN = 30
_SHORTLY_MIN = 15  # "(kurz) vor Sonnenuntergang"

_ON_AND_OFF = re.compile(r"(?P<order>.+?) an (?:und )?(?:dann )?(?:in|nach) (?P<span>(?:[\w.]+ ){1,3}?(?:sekunden?|minuten?|stunden?|viertelstunde)) (?:dann )?wieder aus")
_TELL = re.compile(
    r"^(?:(?:bitte )?(?:sage?|gib|gebe|melde?(?: dich)?|informiere?|benachrichtige?|warne?|erinnere?)(?: (?:mir|mich|uns|bitte|dann|kurz|doch|mal|sofort|gleich|immer|jedes mal))*"
    r"(?: bescheid)?|kannst du (?:mir |uns |mich |bitte )*(?:bescheid (?:sagen|geben)|melden|informieren|warnen))$")
_REMIND = re.compile(r"^(?:bitte )?(?:erinnere?|erinner) (?:mich|uns)(?: bitte)? (?P<rest>.+)$")
_WAKE_UP = re.compile(r"^(?:bitte )?(?:wecke?) (?:mich|uns)(?: bitte)? (?P<rest>.+)$")

_LEFT_LEAD = re.compile(rf"\b(?:(?:{_DAY})s?|{_PART}|uhr|um|wochen?|monate?|jede[nrs]?|alle|täglich|werktags|wochenende|bis|ab)\b")
_LEFT_OVER = re.compile(rf"\bund (?:um|ab|am|jede[nrs]?|(?:{_DAY})s?|werktags|mach|schalt|fahr|stell|öffne|spiel)\w*\b|\b(?:nächster|übernächster|jeder|jede) (?:\w+ )?woche\b|\balle \w+ (?:tage|wochen|monate)\b|\bjeden \w+ tag\b")
_GET_UP = "Guten Morgen. Es ist Zeit aufzustehen."
_ALARM_CLOCK = re.compile(r"^(?:(?:stelle?|mache?|setze?|richte?)(?: mir| uns)? )?(?:(?:den|einen|meinen) )?wecker(?: (?:für|auf|an|am|um|ein|stellen))*$")
_FOR_A_WHILE = re.compile(rf"\b(?:für (?P<span>(?:die nächsten? )?(?:[\wäöüß]+ ){{1,3}}?(?:sekunden?|minuten?|stunden?|viertelstunde))|(?P<long>(?:\d+|\w+)(?: halbe)? (?:sekunden?|minuten?|stunden?|viertelstunde)) lang|bis (?:um )?(?P<until>{_CLOCK_WORDS}))\b")
_ORDER = re.compile(r"^(?:bitte )?(?:mach|schalt|stell|fahr|dreh|dimm|spiel|start|öffn|schließ|lass|setz|aktivier|deaktivier|heiz|lüft)\w*\b"
                    r"|\b(?:an|aus|ein|hoch|runter|herunter|heller|dunkler|heizen)$")
_QUESTION = re.compile(r"^(?:wie|was|wann|warum|wieso|weshalb|wer|wo|welche\w*|ist|sind|hat|haben|gibt|war|wird|werden)\b")

_FOR = r"(?:(?:seit |schon |für )?(?:länger als |mehr als |mindestens |seit )(?P<for>(?:[\wäöüß.]+ ){1,3}?(?:sekunden?|minuten?|stunden?|viertelstunde)) )?"
_VALUE = r"(?P<value>(?:minus )?[\wäöüß.]+?)(?: ?(?P<unit>grad|prozent|kilowatt|watt|kw|lux|°|%))?"
_PREDICATES = (
    ("open", rf"(?:noch )?(?:offen|auf|geöffnet|aufgemacht|offen steht)(?: (?:ist|steht|sind|wird|werden|bleibt|gemacht wird))?|aufgeht|aufgehen|(?:sich )?öffnet|offensteht|aufmacht"),
    ("closed", rf"(?:wieder )?(?:zu|geschlossen|zugemacht)(?: (?:ist|sind|wird|werden))|zugeht|zugehen|(?:sich )?schließt"),
    ("off", rf"(?:wieder )?(?:aus|ausgeschaltet|fertig|durchgelaufen|leer|inaktiv)(?: (?:ist|sind|wird|geht|gelaufen ist))|ausgeht|nicht mehr (?:läuft|an ist|aktiv ist)|(?:fertig|durch) ist|niemand(?:en)? mehr (?:da|dort) ist"),
    ("on", rf"(?:wieder )?(?:an|eingeschaltet|aktiv|angeschaltet)(?: (?:ist|sind|wird|geht))|angeht|anspringt|läuft|sich bewegt|auslöst|(?:jemanden|bewegung) (?:erkennt|meldet)"),
    ("above", rf"(?:auf )?(?:über|mehr als|höher als|wärmer als|größer als) {_VALUE}(?: warm)?(?: (?:steigt|liegt|ist|sind|hat|klettert|geht|verbraucht|wird))"),
    ("below", rf"(?:auf )?(?:unter|weniger als|niedriger als|kälter als|kleiner als) {_VALUE}(?: kalt)?(?: (?:fällt|sinkt|liegt|ist|sind|hat|geht|verbraucht|wird))"),
)
_PREDICATE = [(what, re.compile(rf"(?:^|(?<= )){_FOR}(?:{pattern})(?= |$)")) for what, pattern in _PREDICATES]
_RAIN = re.compile(r"^es (?:anfängt zu regnen|zu regnen (?:anfängt|beginnt)|regnet)(?= |$)")
_AT = r"(?:im|in der|in dem|auf der|auf dem|am|an der|vor der|vor dem) [\wäöüß-]+(?: [\wäöüß-]+)?"
_SOMEONE = re.compile(rf"^(?:sich )?(?:(?:jemand|wer|etwas|bewegung)(?: sich)? (?P<place>{_AT}?)|(?P<front>{_AT}?)(?: sich)? (?:jemand|wer|etwas|bewegung)(?: sich)?) (?:ist|kommt|bewegt|erkannt wird|gemeldet wird|geht|steht)(?= |$)")
_IF = re.compile(r"(?:^|(?<= ))(?P<always>immer |jedes mal |jedesmal |immer dann )?(?P<word>wenn|sobald|falls)(?= )")
_SKIP = {"der", "die", "das", "dem", "den", "des", "ein", "eine", "einer", "einem", "im", "in", "am", "an", "auf", "vom", "von", "es", "mal", "etwas",
         "draußen", "mein", "meine", "unser", "unsere", "irgendein", "irgendeine", "steht", "wieder", "noch"}
_NOBODY = re.compile(rf"^(?:(?:niemand|keiner) (?:mehr )?(?P<place>{_AT}?)|(?P<front>{_AT}?) (?:niemand|keiner)(?: mehr)?) ist(?= |$)")
_DARK = re.compile(r"es (?:schon |draußen |bereits |noch )*(?:(?:dunkel|finster|nacht)|(?P<light>hell|tag)) (?:ist|wird)(?= |$)")
# Words for a kind of device and the groups or types they may stand for.
_KINDS = {
    "fenster": {"window", "Window", "WindowMonitor", "InfoOnlyDigital"}, "tür": {"window", "gate", "InfoOnlyDigital"}, "tor": {"gate"},
    "licht": {"light"}, "lampe": {"light"}, "temperatur": {"IRoomControllerV2"}, "warm": {"IRoomControllerV2"}, "raumtemperatur": {"IRoomControllerV2"},
    "rollo": {"shading"}, "jalousie": {"shading"}, "rollladen": {"shading"}, "raffstore": {"shading"}, "beschattung": {"shading"},
    "verbrauch": {"Meter"}, "stromverbrauch": {"Meter"}, "bewegung": {"PresenceDetector"},
}

_CALLED = {"shading": "rollo rollos rollladen rollläden rolladen rolläden jalousie jalousien raffstore beschattung",
           "light": "licht lichter lampe lampen beleuchtung", "climate": "heizung heizungen temperatur", "music": "musik"}

_THING = r"(?:regeln?|abläufe?n?|ablauf|automationen|automation|automatisierung(?:en)?|zeitpläne?|zeitplan|zeitschaltungen|dauerauftr[aä]ge?)"
_LIST = re.compile(
    rf"(?:(?:welche|was für|nenn(?:e)?(?: mir)?|zeig(?:e)?(?: mir)?|lies(?: mir)?|sag(?:e)?(?: mir)?)(?: (?:alle|die|meine|unsere|aktiven?|eingerichteten?))* {_THING}(?: (?:auf|vor|an))?"
    rf"(?: (?:gibt es|sind|laufen|existieren|habe ich|haben wir|hast du)(?: (?:gerade|aktuell|zurzeit|momentan|schon|denn|alles|noch|hier|im haus|bei uns))*(?: (?:eingerichtet|aktiv|gespeichert|angelegt|eingestellt|vorgemerkt))?)?"
    rf"|was (?:ist|hast du|haben wir)(?: (?:alles|denn|gerade|schon|so|noch|im haus|für heute|für morgen|heute|morgen))* (?:geplant|vorgemerkt|eingeplant|eingerichtet))")
_CHANGE = re.compile(
    rf"(?P<verb>lösch\w*|entfern\w*|streich\w*|vergiss|vergesse|beend\w*|deaktivier\w*|pausier\w*|stopp?\w*|aktivier\w*|schalte?)(?: bitte)?"
    rf"(?: (?P<which>alle|die letzte|den letzten|die|den|das|meine|unsere))* ?(?P<thing>{_THING})"
    rf"(?: (?:nummer )?(?P<number>\d+|eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn))?"
    rf"(?: (?P<about>.+?))?(?: (?P<tail>ab|aus|ein|an|wieder ein|wieder an))?")
_OPERATE = re.compile(r"^(?:(?:kannst|könntest|würdest) du )?(?:mach|schalt|öffn|schließ|schliess|sperr|versperr|verriegel|entriegel|fahr|aktivier|deaktivier|stell)"
                      r"|\b(?:öffnen|schließen|zusperren|aufsperren|abschließen|aufmachen|zumachen|scharf\w*|unscharf\w*|auf|zu)$")
_SAFETY_WORDS = re.compile(r"\b(?:\w*tor|haustür|\w*schloss|alarmanlage|alarm|türöffner)\b")


@dataclass
class Moment:
    """When something shall happen, and the sentence without that part."""

    trigger: dict | None
    rest: str
    once: bool = False
    error: str = ""


def words_of(text: str) -> str:
    woke, rest = split_wake(text or "")
    said = (rest if woke else text or "").lower()
    said = re.sub(r"(?<=\d),(?=\d)", ".", said)  # "21,5 Grad" stays one number.
    said = re.sub(rf"\b((?:{_DAY})s?),\s*(?=(?:{_DAY})s?\b)", r"\1 und ", said)
    said = re.sub(r"[!?;„“”\"()]|,|(?<!\d)[.:]|[.:](?!\d| ?(?:" + _MONTH + r"))", " ", said)
    said = re.sub(r"\b(?:bitte|jarvis|friday)\b", " ", said)
    return re.sub(r"\s+", " ", said).strip()


def _number(word: str | None) -> int | None:
    value = when.word_number(word) if word else None
    return None if value is None else int(value)


def _clock(match: re.Match, part: str) -> tuple[int, int] | None:
    """Hour and minute of a clock phrase; "acht Uhr abends" is 20:00, a bare "acht" stays eight in the morning."""
    if match["name"]:
        return 0, 0
    if match["noon"]:
        return 12, 0
    if match["quarter"]:
        hour, lead = _number(match["qhour"]), match["quarter"]
        if hour is None:
            return None
        shift = 0
        if lead != "halb":
            size = 15 if lead.startswith("viertel") else _number(lead.split()[0]) or 0
            shift = -size if re.search(r"\bvor\b", lead) else size
        if lead.endswith("halb"):
            shift -= 30
    else:
        hour = _number(match["hour"] or match["oclock"] or match["bare"])
        shift = _number(match["minute"] or match["past"]) or 0
    if hour is None or hour > 24 or shift > 59:
        return None
    total = (hour * 60 + shift) % (24 * 60)
    if part in {"nachmittag", "abend"} and total <= 12 * 60:
        total += 12 * 60
    elif part == "mittag" and total < 6 * 60:
        total += 12 * 60
    elif part == "nacht" and 8 * 60 <= total <= 12 * 60:
        total += 12 * 60
    return (total // 60) % 24, total % 60


def _scale(said: str | None, reported: str) -> float:
    """3000 Watt are 3 on a meter that reports kilowatts."""
    spoken, reported = {"kilowatt": "kw", "watt": "w"}.get(said or "", said or ""), reported.lower()
    return 0.001 if (spoken, reported) == ("w", "kw") else 1000.0 if (spoken, reported) == ("kw", "w") else 1.0


def _cut(text: str, match: re.Match) -> str:
    return re.sub(r"\s+", " ", text[:match.start()] + " " + text[match.end():]).strip()


def _days(text: str) -> list[int]:
    names = [d.lower() for d in DAYS]
    return sorted({names.index("samstag" if d == "sonnabend" else d) for d in re.findall(rf"({_DAY})", text)})


def _plain(order: str) -> str:
    """ "das Licht im Flur soll angehen" -> "das Licht im Flur an", the way an order is said at once."""
    if not re.search(r"\b(?:soll|sollen|sollst|möchte|will)\b", order):
        return order
    order = re.sub(r"^(?:ich (?:möchte|will)(?: gern)? dass(?: du)?|du sollst) ", "", order)
    order = re.sub(r"\b(?:soll|sollen)\b ?", "", order)
    order = re.sub(r"\b(an|aus|hoch|runter|herunter|auf|zu)(?:gehen|geht|geschaltet werden|gemacht werden|fahren|gefahren werden)$", r"\1", order)
    return order.strip()


def _partly(word: str, token: str, tokens: set[str], room: str | None) -> bool:
    """ "Garagentor" in "Garage Tor". A "Kellerfenster" is not just any "Fenster"."""
    if len(token) < 4 or len(word) < 4:
        return False
    if word in token:
        return True
    if token not in word:
        return False
    rest = word.replace(token, "", 1).strip("s")
    return token not in _KINDS or not rest or any(rest in t for t in {*tokens, (room or "").lower()} - {token})


def _reminding(text: str) -> str:
    """What is said when a returning reminder is due. "dass ich den Müll rausbringe" is turned to the listener."""
    if match := re.match(r"^(?:dass )?ich (.+?) ?(\w+)$", text):
        what, verb = match[1], match[2]
        if verb == "muss":
            return f"Sie müssen {what}."
        if verb.endswith("e"):
            return f"Sie wollten {what} {verb}n."
    return f"Zur Erinnerung: {text}."


_BEFORE_DEVICE = re.compile(r"(?P<lead>.+?)\b(?:alle|alles|sämtliche|überall|\w*licht(?:er)?|\w*lampen?|\w*leuchten?|\w*roll(?:l?aden|l?äden|os?)|jalousien?|raffstores?|heizung(?:en)?|musik)\b")


class Orders:
    def __init__(self, house: "House"):
        self.house = house

    # -------------------------------------------------------------- moments
    def moment(self, text: str, now: datetime) -> Moment | None:
        """The day and time in a sentence. None when there is none, or only a plain "um acht" for today."""
        rest, days, day, part = text, None, None, ""
        skipped: list[int] = []
        if match := _EXCEPT.search(rest):
            skipped = [5, 6] if match["days"] == "wochenende" else _days(match["days"])
            rest = _cut(rest, match)
        for pattern, meant in _EVERY:
            if match := pattern.search(rest):
                days, rest = list(meant), _cut(rest, match)
                found = match.groupdict()
                part = (found.get("part") or found.get("night") or "").rstrip("s")
                break
        else:
            if match := _WEEKLY.search(rest):
                days = _days(match[0])
                part, rest = (match["part"] or "").rstrip("s"), _cut(rest, match)
            elif match := _ONCE.search(rest):
                day = None if match["alone"] else self._day(match, now)
                if day is None and not match["alone"]:
                    return None
                part, rest = (match["part"] or match["alone"] or "").rstrip("s"), _cut(rest, match)
        if skipped:
            days = [d for d in days or [] if d not in skipped]
            if not days:
                return None  # An exception without "jeden Tag" is not understood.
        if match := _SUN.search(rest):
            return self._sun_moment(match, _cut(rest, match), days, day, now)
        match = _CLOCK.search(rest)
        if match is None:
            if days is None and (day is None or (day == now.date() and not part)):
                return None  # "Mach heute mal die Rollos runter" means now.
            return Moment(None, rest, error="Um wie viel Uhr soll das sein? Ich habe noch nichts vorgemerkt.")
        part = re.sub(r"^(?:in der|am) ", "", match["part"] or "").rstrip("s") or part
        clock = _clock(match, part)
        if clock is None:
            return None
        rest = _cut(rest, match)
        if days is not None:
            return Moment({"kind": "time", "at": f"{clock[0]:02d}:{clock[1]:02d}", "days": days}, rest)
        named = day is not None
        if day is not None and clock == (0, 0) and (day == now.date() or match["name"] or (match["oclock"] or "") == "24"):
            day += timedelta(days=1)  # "heute um Mitternacht" is the end of the day.
            part = ""
        if day is None:
            if not part:
                return None  # "um acht" alone: the next eight o'clock, which the plain timer already knows.
            day = now.date()
            if datetime(day.year, day.month, day.day, *clock, tzinfo=now.tzinfo) <= now:
                day += timedelta(days=1)
        at = datetime(day.year, day.month, day.day, *clock, tzinfo=now.tzinfo)
        if at.hour < (8 if part == "nacht" else 4) and part in {"nacht", "abend"} and named and (at <= now or day != now.date()):
            at += timedelta(days=1)  # "heute Nacht um eins" is after midnight.
        if at <= now and not part and 0 < clock[0] < 12 and at + timedelta(hours=12) > now:
            at += timedelta(hours=12)  # "heute um acht", said in the afternoon
        if at <= now:
            return Moment(None, rest, error="Dieser Zeitpunkt ist schon vorbei. Ich habe nichts vorgemerkt.")
        return Moment({"kind": "date", "ts": at.timestamp()}, rest, once=True)

    @staticmethod
    def _day(match: re.Match, now: datetime) -> date | None:
        today = now.date()
        if match["rel"]:
            return today + timedelta(days=("heute", "morgen", "übermorgen").index(match["rel"]))
        if match["day"]:
            ahead = (_days(match["day"])[0] - today.weekday()) % 7
            return today + timedelta(days=ahead or 7)
        number = {"ersten": 1, "zweiten": 2, "dritten": 3}.get(match["num"]) or int(match["num"])
        months = [m.lower() for m in MONTHS]
        month = months.index(match["month"]) + 1 if match["month"] in months else int(match["month"])
        try:
            day = date(int(match["year"] or today.year), month, number)
            return day if match["year"] or day >= today else day.replace(year=today.year + 1)
        except ValueError:
            return None

    def _sun_moment(self, match: re.Match, rest: str, days, day, now: datetime) -> Moment:
        event = match["event"] or match["event2"]
        offset, standing = 0, bool(re.search(r"\bimmer\b", match.string))
        if event:
            up = event == "sonnenaufgang"
            if match["ahead"]:
                ahead = re.sub(rf"^.*?\b(?=(?:eine|einer|ein|\d+|{_MINUTE}|{_HOUR}|anderthalb|halbe|dreiviertel\w*|viertel\w*)\b)", "", match["ahead"])
                seconds = when.parse_duration(ahead)
                if not seconds:
                    return Moment(None, rest, error="Wie lange vor oder nach dem Sonnenstand? Das habe ich nicht verstanden.")
                rest = re.sub(r"\s+", " ", match["ahead"][: len(match["ahead"]) - len(ahead)] + " " + rest).strip() if not rest else \
                    self._rejoin(match, ahead, rest)
                offset = round(seconds / 60) * (-1 if match["side"] == "vor" else 1)
            elif match["near"].endswith(("vor", "nach")):
                offset = _SHORTLY_MIN * (-1 if match["near"].endswith("vor") else 1)
        elif match["moves"]:
            up, standing = match["moves"].startswith("auf"), True
        elif match["gets"]:
            up, standing = match["gets"] == "hell", True
            offset = _DARK_AFTER_MIN if match["gets"] == "dunkel" else 0
        else:
            up, offset = False, _DARK_AFTER_MIN if "dunkel" in match[0] else 0
        name = "up" if up else "down"
        if day is not None:
            at = self.house.agenda._moment({"kind": "sun", "event": name, "offset": offset}, day, now.tzinfo)
            if at is None:
                return Moment(None, rest, error="Dafür muss ich wissen, wo das Haus steht. Der Standort lässt sich auf der Übersicht eintragen.")
            if at <= now:
                return Moment(None, rest, error="Dieser Zeitpunkt ist schon vorbei. Ich habe nichts vorgemerkt.")
            return Moment({"kind": "date", "ts": at.timestamp()}, rest, once=True)
        return Moment({"kind": "sun", "event": name, "offset": offset, "days": days or list(range(7))}, rest,
                      once=days is None and not standing)

    @staticmethod
    def _rejoin(match: re.Match, ahead: str, rest: str) -> str:
        """ "mach eine halbe Stunde vor Sonnenuntergang das Licht an": the words before the duration belong to the order."""
        lead = match["ahead"][: len(match["ahead"]) - len(ahead)].strip()
        if not lead:
            return rest
        before = match.string[:match.start()].strip()
        after = match.string[match.end():].strip()
        return " ".join(filter(None, [before, lead, after]))

    # ----------------------------------------------------------- conditions
    def _both(self, text: str, area) -> tuple[dict, str, str] | None:
        """ "es dunkel ist und jemand im Bad ist": both at once. None when it is a single condition."""
        for cut in re.finditer(r" und (?:wenn |gleichzeitig |zugleich )?", text):
            left, right = text[:cut.start()], text[cut.end():]
            if night := _DARK.fullmatch(left):
                first, second = self.condition(right, area), {"sun": "light" if night["light"] else "dark"}
                after = first[2] if first else ""
            else:
                first = self.condition(left, area)
                if first is None or first[2]:
                    continue
                if night := _DARK.match(right):
                    second, after = {"sun": "light" if night["light"] else "dark"}, right[night.end():].strip()
                elif (other := self.condition(right, area)) is not None and other[0]["uuid"] and not other[0].get("for"):
                    second, after = {k: v for k, v in other[0].items() if k != "kind"}, other[2]
                else:
                    continue
            if first is None or first[0]["uuid"] is None:
                continue
            return {**first[0], "and": second}, first[1], after
        return None

    def condition(self, text: str, area) -> tuple[dict, str, str] | None:
        """(trigger, the subject as spoken, what follows the condition). text starts right after "wenn"."""
        catalog = self.house.catalog
        if match := _RAIN.match(text):
            entry = catalog.get(self.house.settings.get("house.rain_contact"))
            return {"kind": "state", "uuid": entry.uuid if entry else None, "is": "on"}, "es", text[match.end():].strip()
        for pattern, what in ((_SOMEONE, "on"), (_NOBODY, "off")):
            if match := pattern.match(text):
                entry = self._watchable(match["place"] or match["front"], what, area, {"PresenceDetector"})
                return None if entry is None else ({"kind": "state", "uuid": entry.uuid, "is": what}, "", text[match.end():].strip())
        found = []
        for what, pattern in _PREDICATE:
            for match in pattern.finditer(text):
                if match.start() > 0:
                    found.append((match.start(), -match.end(), what, match))
        for _, _, what, match in sorted(found, key=lambda f: f[:2]):
            subject = text[:match.start()].strip()
            groups = match.groupdict()
            trigger: dict = {"kind": "state", "is": what}
            if groups.get("for"):
                seconds = when.parse_duration(groups["for"])
                if not seconds:
                    continue
                trigger["for"] = seconds
            if what in ("above", "below"):
                said = groups["value"].replace("minus ", "-")
                value = float(said) if re.fullmatch(r"-?\d+(?:\.\d+)?", said) else when.word_number(said)
                if value is None:
                    continue
                trigger["value"] = value
                if "draußen" in subject or "im freien" in subject or (subject == "es" and value < 10):
                    subject = "die außentemperatur"
                elif subject.startswith("es "):
                    subject = f"{subject} temperatur"
            entry = self._watchable(subject, what, area)
            if entry is not None:
                trigger["uuid"] = entry.uuid
                if "value" in trigger:
                    trigger["value"] *= _scale(groups.get("unit"), value_unit(self.house, entry))
                return trigger, subject, text[match.end():].strip()
        return None

    def _watchable(self, subject: str, what: str, area, types: set[str] | None = None) -> "Entry | None":
        """The one enabled device meant by "das Garagentor" or "die Temperatur im Bad" that can report this."""
        rooms = self.house.coordinator.room_names()
        norm = self.house.coordinator.normalized(subject)
        room = next((real for spoken, real in rooms.items() if re.search(rf"\b{re.escape(spoken)}\b", norm)), None)
        words = [w for w in re.findall(r"[\wäöüß]+", norm) if w not in _SKIP and w not in {t for r in rooms for t in r.split()}]
        best: list[tuple[float, Entry]] = []
        for entry in self.house.catalog.entries(only_allowed=True):
            if what not in conditions(entry) or (types and entry.type not in types):
                continue
            names = [n.lower() for n in (entry.name, *entry.aliases)]
            tokens = {t for n in names for t in re.findall(r"[\wäöüß]+", n)}
            in_room = room is not None and (entry.room == room or room.lower() in entry.name.lower())
            if room is not None and not in_room:
                continue
            score = 0.0
            generic = entry.type == "WindowMonitor"  # It speaks for all windows, never for one that is named.
            for word in words:
                kinds = next((k for name, k in _KINDS.items() if word == name or word == name + "en" or word == name + "s"), None)
                if word in tokens or word in names:
                    score += 3
                elif not generic and any(_partly(word, t, tokens, entry.room) for t in tokens):
                    score += 2
                elif kinds and kinds & {entry.group, entry.type}:
                    score += 1
                else:
                    break
            else:
                if not words and not (types and in_room):
                    continue
                if entry.name.lower() == " ".join(words) or subject.endswith(entry.name.lower()):
                    score += 5
                if room is None and entry.room in area.rooms:
                    score += 0.5
                best.append((score, entry))
        best.sort(key=lambda item: -item[0])
        if not best or (len(best) > 1 and best[0][0] == best[1][0]):
            return None
        return best[0][1]

    # --------------------------------------------------------------- orders
    async def handle(self, turn: Turn) -> str | None:
        """The reply when this sentence sets up, lists or removes a standing order; None when it is something else."""
        text = words_of(turn.text)
        if turn.lang != "de" or len(text) < 6:
            return None
        if (reply := self._manage(text, turn)) is not None:
            return reply
        now = datetime.now(self.house.settings.tz)
        if (when_ := _IF.search(text)) and _DARK.search(text) and self._both(text[when_.end():].strip(), turn.area):
            return await self._conditional(text, turn)  # "Wenn es dunkel ist und jemand im Flur ist" is no time of day.
        moment = self.moment(text, now)
        start = moment.rest if moment else text  # "Jeden Dienstag um acht erinnere mich an ..." starts with the moment.
        if match := (_REMIND.match(text) or _WAKE_UP.match(text) or _REMIND.match(start) or _WAKE_UP.match(start)):
            if moment is None:
                return None if _IF.search(text) is None else await self._conditional(text, turn)
            return self._reminder(match, moment, turn, now)
        if moment is not None:
            if _ALARM_CLOCK.match(moment.rest):
                return self._reminder(_WAKE_UP.match("weck mich so"), moment, turn, now)
            return await self._timed(moment, turn)
        return await self._conditional(text, turn)

    async def later(self, turn: Turn) -> str | None:
        """ "Um 22 Uhr alle Lichter aus und die Rollos runter": more than one plain order for a single moment."""
        now = datetime.now(self.house.settings.tz)
        text, found = words_of(turn.text), quick.split_delay(turn.text, exceptions=True)
        if turn.lang != "de":
            return None
        if back := _ON_AND_OFF.fullmatch(text):
            # "Mach das Licht im Bad an, in fünf Minuten wieder aus": both halves, not only the second one.
            return await self.for_a_while(replace(turn, text=f"{back['order']} für {back['span']} an"))
        if found is not None:
            rest, seconds, clock = found
            at = when.parse_clock(clock, now) if clock else now + timedelta(seconds=int(seconds or 0))
        else:
            # "um acht", "um zehn vor halb acht": clocks the simple pattern does not know.
            match = _CLOCK.search(text)
            if match is None or not match[0].startswith(("um ", "gegen ")) and text[max(0, match.start() - 3):match.start()] != "um ":
                return None
            if not _ORDER.search(text) or _QUESTION.match(text) or (at_clock := _clock(match, "")) is None:
                return None
            rest = re.sub(r"\bum$|\bum (?=\S)", "", _cut(text, match)).strip() if not match[0].startswith(("um ", "gegen ")) else _cut(text, match)
            at = now.replace(hour=at_clock[0], minute=at_clock[1], second=0, microsecond=0)
            if at <= now and 0 < at_clock[0] < 12 and at + timedelta(hours=12) > now:
                at += timedelta(hours=12)
            elif at <= now:
                at += timedelta(days=1)
        if at is None or re.search(r"\b(?:wenn|falls|sobald|nicht|oder|kein\w*)\b", rest):
            return None
        actions = await self._actions(_plain(words_of(rest)), turn) or self._warmer(_plain(words_of(rest)), turn)
        if isinstance(actions, str):
            return actions
        return self._store(turn, {"kind": "date", "ts": at.timestamp()}, actions, "", True) if actions else None

    async def for_a_while(self, turn: Turn) -> str | None:
        """ "Mach das Licht im Flur für zehn Minuten an": on now, off again by itself."""
        text = words_of(turn.text)
        match = _FOR_A_WHILE.search(text)
        if turn.lang != "de" or match is None or not _ORDER.search(text) or _IF.search(text):
            return None
        now = datetime.now(self.house.settings.tz)
        span = match["span"] or match["long"]
        if span:
            seconds = when.parse_duration(span.removeprefix("die nächsten ").removeprefix("die nächste "))
            end = now + timedelta(seconds=seconds) if seconds else None
        else:
            end = when.parse_clock(match["until"], now)
        order = _cut(text, match)
        if end is None or end - now > timedelta(hours=24) or self.moment(order, now) is not None:
            return None
        actions = await self._actions(order, turn) or self._warmer(order, turn)
        if isinstance(actions, str):
            return actions
        if actions and all(a["action"] == "off" for a in actions):
            # What is dark already stays out of it: it must not come on by itself afterwards.
            actions = [a for a in actions if (e := self.house.catalog.find(a["uuid"])) is None or quick.lit(self.house, e) is not False]
            if not actions:
                return "Dort ist schon alles aus. Ich habe nichts vorgemerkt."
        if actions and all(a["action"] in ("temperature", "up", "down", "position") for a in actions):
            return await self._and_back(turn, actions, end, when.in_duration(round((end - now).total_seconds())) if span else f"um {when.human_clock(end)}")
        back = {"on": "off", "dim": "off", "scene": "off", "off": "on"}
        if not actions or any(a["action"] not in back for a in actions):
            return None
        entries = [self.house.catalog.find(a["uuid"]) for a in actions]
        if any(e is None or e.critical or back[a["action"]] not in ACTIONS.get(e.type, ()) for e, a in zip(entries, actions)):
            return None
        results = await self.house.brain.runner.execute_all(
            [(e, a["action"], a["value"], a["value2"]) for e, a in zip(entries, actions)], turn)
        sent = [a for a, result in zip(actions, results) if result.get("ok")]
        if not sent:
            return "Das hat gerade nicht geklappt. Ich habe auch nichts vorgemerkt."
        reply = self.house.coordinator.confirmation(turn)
        try:
            rule = self.house.agenda.add(area=turn.area.id, trigger={"kind": "date", "ts": end.timestamp()}, once=True, origin=turn.origin,
                                         actions=[{"uuid": a["uuid"], "action": back[a["action"]]} for a in sent])
        except RuleError as exc:
            return f"{reply} Zurückschalten kann ich es aber nicht von selbst: {exc}"
        if (last := undo.record(turn)) is not None:
            last.rules.append(rule.id)
        until = when.in_duration(round((end - now).total_seconds())) if span else f"um {when.human_clock(end)}"
        return f"{reply} {until[:1].upper()}{until[1:]} geht es wieder {'aus' if sent[0]['action'] != 'off' else 'an'}."

    def _warmer(self, order: str, turn: Turn) -> list[dict] | None:
        """ "Im Bad zwei Grad wärmer": the targets that means right now."""
        coordinator = self.house.coordinator
        understood = slots.understand(coordinator.normalized(order), self.house, turn.area, coordinator.room_names())
        command = understood.command if understood else quick.parse(order)
        if command is None or command.kind != "climate" or command.action != "warmer":
            return None
        rooms = quick.targets(self.house, turn.area, replace(command, action="temperature", value=20.0))[0]
        return [{"uuid": e.uuid, "action": "temperature", "value": target, "value2": None}
                for e in rooms if (target := coordinator._warmer([e], command.value)) is not None]

    async def _and_back(self, turn: Turn, actions: list[dict], end: datetime, until: str) -> str:
        """Heating or blinds for a while: afterwards exactly what the Miniserver reports now, or nothing at all."""
        house = self.house
        entries = [house.catalog.find(a["uuid"]) for a in actions]
        before = [undo.former(house, e, a["action"]) if e is not None and not e.critical else None for e, a in zip(entries, actions)]
        if any(state is None for state in before):
            return "Den jetzigen Stand kenne ich nicht und könnte ihn danach nicht wiederherstellen. Ich habe nichts geändert."
        results = await house.brain.runner.execute_all([(e, a["action"], a["value"], a["value2"]) for e, a in zip(entries, actions)], turn)
        sent = [(e, state) for e, state, result in zip(entries, before, results) if result.get("ok")]
        if not sent:
            return "Das hat gerade nicht geklappt. Ich habe auch nichts vorgemerkt."
        reply = house.coordinator.confirmation(turn, named_room=True)
        try:
            rule = house.agenda.add(area=turn.area.id, trigger={"kind": "date", "ts": end.timestamp()}, once=True, origin=turn.origin,
                                    actions=[{"uuid": e.uuid, "action": op, "value": value, "value2": value2} for e, (op, value, value2) in sent])
        except RuleError as exc:
            return f"{reply} Zurückstellen kann ich es aber nicht von selbst: {exc}"
        if (last := undo.record(turn)) is not None:
            last.rules.append(rule.id)
        back = f"auf {limit_text(house, sent[0][0], float(sent[0][1][1]))} zurück" if len(sent) == 1 and sent[0][1][0] == "temperature" else "wieder zurück"
        return f"{reply} {until[:1].upper()}{until[1:]} stelle ich {back}."

    def not_now(self, turn: Turn) -> bool:
        """An order that names another moment, but was not understood. It must never be carried out at once."""
        text = words_of(turn.text)
        if turn.lang != "de" or not _ORDER.search(text) or _QUESTION.match(text):
            return False
        music = text.startswith("spiel")  # "Spiel Guten Morgen Sonnenschein" is a title.
        if any(p.search(text) for p, _ in _EVERY) or _WEEKLY.search(text):
            return True
        once = _ONCE.search(text)
        if once and once["rel"] != "heute" and not music:
            return True
        if not music and self._stray_number(text):
            return True
        return quick.split_delay(turn.text, exceptions=True) is not None or (_CLOCK.search(text) is not None and not re.search(r"\b(?:timer|minuten?|stunden?)\b", text))

    def _stray_number(self, text: str) -> bool:
        """ "Ach kommt zweiundzwanzig nur alle Lichter aus": a number in front that belongs to nothing was a time of day."""
        lead = _BEFORE_DEVICE.match(text)
        if lead is None:
            return False
        words = re.findall(r"[a-zäöüß]+|\d+(?:[.,:]\d+)?", lead["lead"])
        for at, word in enumerate(words):
            if word in {"a", "an", "ein", "eine", "einen", "einem", "einer", "eins", "halb", "halbe"} or when.word_number(word) is None:
                continue
            if at + 1 < len(words) and re.fullmatch(r"prozent|grad|minuten?|stunden?|sekunden?|stufen?|räumen?|mal|tagen?|wochen?|euro|personen", words[at + 1]):
                continue
            if any(re.search(rf"(?<!\d){re.escape(word)}(?!\d)", name.casefold()) for e in self.house.catalog.entries(only_allowed=True)
                   for name in (e.name, e.room or "", *e.aliases)):
                continue  # "Zone 2 Licht an" names a device.
            return True
        return False

    async def _timed(self, moment: Moment, turn: Turn) -> str | None:
        if not moment.rest or _LEFT_OVER.search(moment.rest) or re.search(r"\b(?:wenn|falls|sobald|nicht|oder|kein\w*)\b", moment.rest):
            return None
        rest = _plain(re.sub(r"\s+", " ", re.sub(r"\b(?:dann|einmal|immer)\b", "", moment.rest)).strip())
        actions = await self._actions(rest, turn) or self._warmer(rest, turn)
        if isinstance(actions, str):
            return actions
        if not actions:
            return None
        if moment.trigger is None:
            return self._ask_time(turn, moment)
        return self._store(turn, moment.trigger, actions, "", moment.once)

    @staticmethod
    def _ask_time(turn: Turn, moment: Moment) -> str:
        """Whoever asks for the time has to expect "Um sieben" next."""
        spoken = turn.text.strip(" .!?")
        turn.pending = Pending("gap", moment.error, person_id=turn.person_id, lang=turn.lang, state={"wants": "clock", "text": f"{spoken} {{}}"})
        return moment.error

    async def _conditional(self, text: str, turn: Turn) -> str | None:
        match = _IF.search(text)
        if match is None:
            return None
        before = text[:match.start()].strip()
        said_if = text[match.end():].strip()
        found = self._both(said_if, turn.area) or self.condition(said_if, turn.area)
        if found is None:
            return None
        trigger, subject, after = found
        after = re.sub(r"^dann ", "", after)
        if before and after:
            return None
        order = before or after
        always = bool(match["always"]) or bool(re.search(r"\b(?:immer|jedes mal)\b", order))
        order = re.sub(r"\b(?:immer|jedes mal|dann)\b", "", order)
        order = _plain(re.sub(r"\s+", " ", order).strip())
        if not order or "and" in trigger and self.moment(order, datetime.now(self.house.settings.tz)) is not None:
            return None
        if trigger["uuid"] is None:
            if _TELL.match(order) or quick.parse(order):
                return "Dafür brauche ich einen Regenmelder. Auf der Übersicht lässt er sich unter „Regenhinweis“ auswählen."
            return None
        if _TELL.match(order):
            said = "es " + subject[3:] if subject.startswith("es ") else quick.original_words(turn.text, subject)
            say = self._report(trigger, said)
            if "and" in trigger:
                say = f"{say.rstrip('.')}, während {self.house.agenda.second_text(trigger['and'])}."
            return self._store(turn, trigger, [], say, once=not always)
        actions = await self._actions(order, turn)
        if isinstance(actions, str):
            return actions
        if not actions:
            return None
        return self._store(turn, trigger, actions, "", once=match["word"] == "sobald" and not always)

    async def _actions(self, order: str, turn: Turn) -> list[dict] | str | None:
        """The devices and orders of a plain command, found exactly as if it were said now, but nothing is sent."""
        command = quick.parse(order)
        if command is not None and command.kind in ("gate", "alarm"):
            return "Tore, Schlösser und den Alarm bediene ich nie von allein. Dafür brauche ich jedes Mal ein gesprochenes Ja."
        degrees = re.search(r"\bauf (\d+(?:\.\d+)?) grad\b", self.house.coordinator.normalized(order))
        if degrees and not 5 <= float(degrees[1]) <= 30:
            return "Die Heizung lässt sich zwischen 5 und 30 Grad einstellen. Ich habe nichts vorgemerkt."
        actions = await self.house.coordinator.rehearse(turn.area, order)
        if not actions and _SAFETY_WORDS.search(order) and _OPERATE.search(order):
            return "Tore, Schlösser und den Alarm bediene ich nie von allein. Dafür brauche ich jedes Mal ein gesprochenes Ja."
        return actions

    def _store(self, turn: Turn, trigger: dict, actions: list[dict], say: str, once: bool) -> str:
        try:
            rule = self.house.agenda.add(area=turn.area.id, trigger=trigger, actions=actions, say=say, once=once,
                                         origin=turn.origin, lang=turn.lang)
        except RuleError as exc:
            return f"{exc} Ich habe nichts eingerichtet."
        turn.done.append(f"Ablauf {rule.title}")
        if (last := undo.record(turn)) is not None:
            last.rules.append(rule.id)
        reply = f"{saying.lead()} {self.house.agenda.when_text(rule)} wecke ich Sie." if say == _GET_UP else self.house.agenda.promise(rule)
        if trigger["kind"] == "state" and not trigger.get("for") and self.house.agenda._truth.get(rule.id):
            reply += " Im Moment ist das schon so, ich achte auf das nächste Mal."
        return reply

    def _report(self, trigger: dict, subject: str) -> str:
        """The sentence that is spoken later: "Das Garagentor ist seit mehr als zehn Minuten offen."""
        what, limit = trigger["is"], f"{trigger.get('value', 0):g}".replace(".", ",")
        since = f"seit mehr als {when.in_duration(trigger['for']).removeprefix('in ')} " if trigger.get("for") else ""
        if not subject:
            return "Hinweis: Bewegung erkannt."
        if subject == "es":
            return "Hinweis: Es regnet."
        if subject.startswith("es "):
            place = subject[3:].replace(" temperatur", "").strip()
            place = re.sub(r"(?<= )(\w)(?=\w+$)", lambda m: m[1].upper(), place)
            return f"Hinweis: {(place or 'es')[:1].upper()}{(place or 'es')[1:]} ist es {'wärmer' if what == 'above' else 'kälter'} als {limit} Grad."
        entry = self.house.catalog.find(trigger["uuid"])
        limit = limit_text(self.house, entry, trigger.get("value", 0)) if entry else limit
        name = subject[:1].upper() + subject[1:]
        subject = subject.lower()
        plural = bool(re.match(r"^die (?:\w+(?:en|er|s|tore|türen)|fenster)$", subject)) and not re.search(r"(?:maschine|heizung|lüftung)$", subject)
        verb = "sind" if plural else "ist"
        return f"Hinweis: {name} " + {
            "open": f"{verb} {since}offen", "closed": f"{verb} {since}geschlossen", "on": f"{verb} {since}an",
            "off": f"{verb} fertig" if re.search(r"maschine|trockner|geschirrspüler|spüler", subject) else f"{verb} {since}aus",
            "above": f"liegt {since}über {limit}", "below": f"liegt {since}unter {limit}",
        }[what] + "."

    def _reminder(self, match: re.Match, moment: Moment, turn: Turn, now: datetime) -> str | None:
        """A reminder on another day or a returning one. Plain "um acht" and "in zehn Minuten" stay with the timers."""
        wake = match.re is _WAKE_UP
        said = (_WAKE_UP if wake else _REMIND).match(moment.rest)
        reason = said["rest"].strip() if said else ""
        if not wake and not reason:
            return None
        if moment.trigger is None:
            return self._ask_time(turn, moment)
        if _LEFT_OVER.search(reason) or (wake and " und " in reason) or _LEFT_LEAD.search(re.split(r"\b(?:ans?|daran|dass)\b", reason, maxsplit=1)[0]):
            return None  # Part of the time was not understood. Half a rule would be wrong without anyone noticing.
        text = quick.reminder_text(turn.text, reason) if reason else ""
        if re.search(r"\b(?:außer|wenn|falls|sobald|aber)\b", reason):
            return None
        text = re.sub(r"^(?:ans?|daran)\s+", "", text)
        text = re.sub(r"\bzu (\w+(?:en|ern|eln))$", r"\1", text)  # "die Blumen zu gießen" is said as "die Blumen gießen".
        house, area = self.house, turn.area
        if moment.trigger["kind"] == "date":
            at = datetime.fromtimestamp(moment.trigger["ts"], now.tzinfo)
            wake_label = "Wecker" if wake else quick.timer_label(turn.text, reason) or "Erinnerung"
            timer = house.timers.add(kind="timer" if wake else "reminder", due_at=moment.trigger["ts"], label=wake_label, text=text,
                             bereich_id=area.id, lang=turn.lang, origin=turn.origin)
            turn.done.append(f"{'Wecker' if wake else 'Erinnerung'} {wake_label}")
            if (last := undo.record(turn)) is not None:
                last.timers.append(timer["id"])
            anrede = house.coordinator._anrede(turn)
            return quick.naming(house.phrases.pick("wake_set" if wake else "reminder_set", turn.lang, anrede=anrede, wert=date_text(at, now)), text, turn.lang)
        say = _GET_UP if wake else _reminding(text)
        return self._store(turn, moment.trigger, [], say, moment.once)

    # --------------------------------------------------------------- manage
    def _manage(self, text: str, turn: Turn) -> str | None:
        agenda = self.house.agenda
        if (reply := self._alarm_clocks(text, turn)) is not None:
            return reply
        if _LIST.fullmatch(text):
            return self.overview(turn)
        match = _CHANGE.fullmatch(text)
        if match is None or (match["verb"].startswith("schalt") and match["tail"] is None):
            return None
        rules = agenda.list()
        planned = self._planned(turn)
        if not rules and not planned:
            return "Es ist kein Ablauf eingerichtet."
        verb, tail = match["verb"], match["tail"] or ""
        switch = None
        if verb.startswith(("deaktivier", "pausier")) or (verb.startswith("schalt") and tail in ("ab", "aus")):
            switch = False
        elif verb.startswith("aktivier") or (verb.startswith("schalt") and tail):
            switch = True
        index = (_number(match["number"]) or 0) - 1 - len(rules) if match["number"] else -1
        if switch is None and 0 <= index < len(planned):
            timer = planned[index]
            self.house.timers.cancel(bereich_id=None, timer_id=timer["id"])
            turn.done.append(f"Vorgemerktes gestrichen: {timer['label']}")
            return f"Gestrichen. {timer['label']}."
        if not rules:
            return "Diesen Ablauf finde ich nicht. " + self.overview(turn)
        if re.search(r"\balle\b", text[: match.end("thing")]):
            named = bool(self._about(match))
            if named:
                rules = self._pick(match, rules, text)
                if not rules:
                    return "Dazu finde ich keinen Ablauf. " + self.overview(turn)
            if switch is None:
                question = (f"Soll ich wirklich {'diese' if named else 'alle'} {len(rules)} Abläufe löschen?" if len(rules) > 1
                            else f"Soll ich diesen Ablauf löschen: {agenda.describe(rules[0])}?")
                turn.pending = Pending("clear_rules", question, state={"ids": [r.id for r in rules]}, person_id=turn.person_id)
                return question
            for rule in rules:
                agenda.set_enabled(rule.id, switch)
            turn.done.append("Abläufe aktiviert" if switch else "Abläufe angehalten")
            which = "Alle Abläufe" if not named else f"{len(rules)} Abläufe" if len(rules) > 1 else f"„{agenda.describe(rules[0])}“"
            is_one = named and len(rules) == 1
            return f"{which} {'ist' if is_one else 'sind'} wieder aktiv." if switch else f"{which} {'ruht' if is_one else 'ruhen'}, bis Sie {'ihn' if is_one else 'sie'} wieder aktivieren."
        chosen = self._pick(match, rules, text)
        if not chosen:
            return "Diesen Ablauf finde ich nicht. " + self.overview(turn)
        if len(chosen) > 1:
            names = "; ".join(f"Nummer {rules.index(r) + 1}, {agenda.describe(r)}" for r in chosen[:3])
            return f"Welcher ist gemeint? {names}. Sagen Sie mir die Nummer."
        rule = chosen[0]
        title = agenda.describe(rule)
        if switch is None:
            agenda.remove(rule.id)
            undo.also(turn, lambda: agenda.restore(rule))
            turn.done.append(f"Ablauf gelöscht: {title}")
            return f"Gelöscht. {title}."
        agenda.set_enabled(rule.id, switch)
        undo.also(turn, lambda: agenda.get(rule.id) is not None and bool(agenda.set_enabled(rule.id, not switch)))
        turn.done.append(f"Ablauf {'aktiviert' if switch else 'angehalten'}: {title}")
        return f"{'Wieder aktiv' if switch else 'Angehalten'}. {title}."

    def _alarm_clocks(self, text: str, turn: Turn) -> str | None:
        """ "Welche Wecker sind gestellt?" and "Lösch den Wecker": a returning one is a rule, a single one a timer."""
        house = self.house
        asked = re.fullmatch(r"(?:welche|wie viele|was für|zeig(?:e)?(?: mir)?|nenn(?:e)?(?: mir)?)(?: (?:die|meine|alle))* wecker(?: .*)?"
                             r"|(?:ist|sind)(?: (?:ein|der|noch|die|mein|meine|irgendwelche))* wecker(?: noch)? (?:gestellt|an|aktiv|eingestellt)"
                             r"|(?:wann|um wie ?viel uhr|auf wann|auf wie ?viel uhr) (?:klingelt|geht|läutet|kommt|ist|steht|habe ich)(?: (?:morgen|heute|der|mein|den|meinen|nächste|nächsten))* wecker(?: (?:morgen|heute|früh|los|an|gestellt|eingestellt))*"
                             r"|(?:wann|um wie ?viel uhr) weckst du (?:mich|uns)(?: (?:morgen|heute|früh))*"
                             r"|(?:habe? ich|haben wir|gibt es|läuft)(?: (?:noch|schon|morgen|einen|ein|den|heute))* wecker(?: (?:gestellt|eingestellt|für morgen|morgen))?", text)
        gone = re.fullmatch(r"(?:lösch\w*|streich\w*|entfern\w*|deaktivier\w*|stell\w*|schalt\w*)(?P<all> alle)?(?: (?:den|die|meinen|meine))? wecker(?: (?:ab|aus))?", text)
        if not asked and not gone:
            return None
        now = datetime.now(house.settings.tz)
        rules = [r for r in house.agenda.list() if r.say == _GET_UP]
        single = [t for t in house.timers.list(turn.area.id) if t["label"] == "Wecker"]
        if asked:
            lines = [date_text(datetime.fromtimestamp(t["due_at"], now.tzinfo), now) for t in single]
            lines += [house.agenda.describe(r).split(":")[0] + ("" if r.enabled else " (angehalten)") for r in rules]
            return f"Gestellt {'ist ein Wecker' if len(lines) == 1 else f'sind {len(lines)} Wecker'}: {'; '.join(lines)}." if lines else "Es ist kein Wecker gestellt."
        if not rules:
            return None  # The timers know how to do that.
        if len(rules) + len(single) > 1 and not gone["all"]:
            return "Es ist mehr als ein Wecker gestellt. Sagen Sie „Lösch alle Wecker“, oder nennen Sie mir den Ablauf."
        for rule in rules:
            house.agenda.remove(rule.id)
        for timer in single:
            house.timers.cancel(bereich_id=None, timer_id=timer["id"])
        turn.done.append("Wecker gelöscht")
        return "Der Wecker ist gelöscht." if len(rules) + len(single) == 1 else "Alle Wecker sind gelöscht."

    def _pick(self, match: re.Match, rules: list, text: str) -> list:
        if match["number"]:
            index = (_number(match["number"]) or 0) - 1
            return [rules[index]] if 0 <= index < len(rules) else []
        if re.search(r"\bletzte", text):
            return [rules[-1]]
        about = self._about(match)
        if not about:
            return rules if len(rules) > 1 else list(rules)
        scored = [(sum(w.rstrip("se") in self._words_for(r) for w in about), r) for r in rules]
        top = max(s for s, _ in scored)
        return [r for s, r in scored if s == top] if top else []

    @staticmethod
    def _about(match: re.Match) -> list[str]:
        return [w for w in re.findall(r"[\wäöüß]+", match["about"] or "")
                if len(w) > 2 and w not in _SKIP | {"für", "mit", "zum", "zur", "bei", "um", "wieder", "uhr"}]

    def _words_for(self, rule) -> str:
        """Everything a rule may be called by: what it says, its devices, their rooms and kinds."""
        words = [self.house.agenda.describe(rule).lower()]
        for uuid in [rule.trigger.get("uuid"), *(a["uuid"] for a in rule.actions)]:
            if entry := self.house.catalog.find(uuid):
                words += [entry.name.lower(), (entry.room or "").lower(), _CALLED.get(entry.group, "")]
        return " ".join(words)

    def _planned(self, turn: Turn) -> list[dict]:
        return [t for t in self.house.timers.list(turn.area.id) if t["kind"] == "action"]

    def confirm(self, state: dict) -> str:
        gone = sum(self.house.agenda.remove(rule_id) for rule_id in state["ids"])
        return ("Der Ablauf ist gelöscht." if gone == 1 else "Die Abläufe sind gelöscht.") if gone else "Es war nichts mehr zu löschen."

    def overview(self, turn: Turn) -> str:
        """Everything that will happen on its own, short enough to listen to."""
        house = self.house
        rules = house.agenda.list()
        planned = self._planned(turn)
        if not rules and not planned:
            return "Im Moment ist nichts eingerichtet und nichts vorgemerkt."
        now = datetime.now(house.settings.tz)
        lines = [house.agenda.describe(r) + ("" if r.enabled else ", zurzeit angehalten") for r in rules]
        lines += [(at := date_text(datetime.fromtimestamp(t["due_at"], now.tzinfo), now))[:1].upper() + f"{at[1:]}: {t['label']}" for t in planned]
        lead = "Ein Ablauf ist eingerichtet. " if len(lines) == 1 else f"{len(lines)} Abläufe sind eingerichtet. "
        more = f" Dazu {len(lines) - 5} weitere, alle stehen auf der Seite Abläufe." if len(lines) > 5 else ""
        shown = [f"{i}. {line}" if len(lines) > 1 else line for i, line in enumerate(lines[:5], start=1)]
        return lead + ". ".join(_ordinal(line) for line in shown) + "." + more


def _ordinal(line: str) -> str:
    names = ("Erstens", "Zweitens", "Drittens", "Viertens", "Fünftens")
    match = re.match(r"^(\d)\. (.*)$", line, re.S)
    return f"{names[int(match[1]) - 1]}, {saying._lower_first(match[2][:1].lower() + match[2][1:])}" if match else line
