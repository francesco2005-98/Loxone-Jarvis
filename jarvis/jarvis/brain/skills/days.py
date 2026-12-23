"""The calendar: weekdays, days until, week numbers, leap years, holidays of the federal states, clock changes, ages.

Everything is computed. Easter follows the Gregorian rule, the holidays the laws of the sixteen states since 2023.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

from ...agenda import DAYS, MONTHS
from .words import DAY, MONTH, count, day_text, joined, number, ordinal, upper, year_text

_MONTHS = {m.lower(): i for i, m in enumerate(MONTHS, start=1)} | {"jänner": 1, "feber": 2}
_DAYS = [d.lower() for d in DAYS]

STATES = {
    "BW": "Baden-Württemberg", "BY": "Bayern", "BE": "Berlin", "BB": "Brandenburg", "HB": "Bremen", "HH": "Hamburg", "HE": "Hessen",
    "MV": "Mecklenburg-Vorpommern", "NI": "Niedersachsen", "NW": "Nordrhein-Westfalen", "RP": "Rheinland-Pfalz", "SL": "Saarland",
    "SN": "Sachsen", "ST": "Sachsen-Anhalt", "SH": "Schleswig-Holstein", "TH": "Thüringen",
}
_IN_STATE = {"SL": "im Saarland"}


def easter(year: int) -> date:
    """Easter Sunday of the Gregorian calendar (after Gauss, Butcher and Meeus)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    j = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * j) // 451
    month, day = divmod(h + j - 7 * m + 114, 31)
    return date(year, month, day + 1)


def advent(year: int, number_: int = 1) -> date:
    """The four Sundays before Christmas Day."""
    eve = date(year, 12, 24)
    fourth = eve - timedelta(days=(eve.weekday() + 1) % 7)
    return fourth - timedelta(weeks=4 - number_)


def _off(days: int) -> Callable[[int], date]:
    return lambda year: easter(year) + timedelta(days=days)


def _on(month: int, day: int) -> Callable[[int], date]:
    return lambda year: date(year, month, day)


def _nth(month: int, weekday: int, nth: int) -> Callable[[int], date]:
    def find(year: int) -> date:
        if nth < 0:
            last = date(year, month, calendar.monthrange(year, month)[1])
            return last - timedelta(days=(last.weekday() - weekday) % 7)
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))
    return find


@dataclass(frozen=True)
class Feast:
    name: str  # as the subject of a sentence, with its article where it has one
    when: Callable[[int], date]
    spoken: tuple[str, ...]
    # Where it is a public holiday: "all", a tuple of states, or nothing.
    off: str | tuple[str, ...] = ()
    partly: str = ""  # a restriction to parts of a state, said along
    since: int = 0


FEASTS: tuple[Feast, ...] = (
    Feast("Neujahr", _on(1, 1), ("neujahr", "neujahrstag"), "all"),
    Feast("Heilige Drei Könige", _on(1, 6), ("heilige 3 könige", "dreikönigstag", "dreikönige", "heilig 3 könig", "3 könige"), ("BW", "BY", "ST")),
    Feast("Valentinstag", _on(2, 14), ("valentinstag",)),
    Feast("Weiberfastnacht", _off(-52), ("weiberfastnacht", "altweiber", "altweiberfastnacht", "schmotziger donnerstag")),
    Feast("Rosenmontag", _off(-48), ("rosenmontag", "karneval", "fasching", "fastnacht")),
    Feast("Faschingsdienstag", _off(-47), ("faschingsdienstag", "fastnachtsdienstag", "veilchendienstag")),
    Feast("Aschermittwoch", _off(-46), ("aschermittwoch",)),
    Feast("der Internationale Frauentag", _on(3, 8), ("frauentag", "weltfrauentag", "internationaler frauentag", "internationale frauentag"), ("BE", "MV")),
    Feast("Palmsonntag", _off(-7), ("palmsonntag",)),
    Feast("Gründonnerstag", _off(-3), ("gründonnerstag",)),
    Feast("Karfreitag", _off(-2), ("karfreitag",), "all"),
    Feast("Ostersonntag", _off(0), ("ostern", "ostersonntag", "osterfest", "osterwochenende"), ("BB",)),
    Feast("Ostermontag", _off(1), ("ostermontag",), "all"),
    Feast("der Tag der Arbeit", _on(5, 1), ("tag der arbeit", "maifeiertag"), "all"),
    Feast("Muttertag", _nth(5, 6, 2), ("muttertag",)),
    Feast("Christi Himmelfahrt", _off(39), ("christi himmelfahrt", "himmelfahrt", "vatertag", "herrentag"), "all"),
    Feast("Pfingstsonntag", _off(49), ("pfingsten", "pfingstsonntag", "pfingstfest"), ("BB",)),
    Feast("Pfingstmontag", _off(50), ("pfingstmontag",), "all"),
    Feast("Fronleichnam", _off(60), ("fronleichnam",), ("BW", "BY", "HE", "NW", "RP", "SL"), "in einzelnen Gemeinden in Sachsen und Thüringen"),
    Feast("der Siebenschläfertag", _on(6, 27), ("siebenschläfer", "siebenschläfertag")),
    Feast("Mariä Himmelfahrt", _on(8, 15), ("mariä himmelfahrt", "maria himmelfahrt"), ("SL",), "in den überwiegend katholischen Gemeinden Bayerns"),
    Feast("der Weltkindertag", _on(9, 20), ("weltkindertag",), ("TH",)),
    Feast("der Tag der Deutschen Einheit", _on(10, 3), ("tag der deutschen einheit", "tag der einheit"), "all"),
    Feast("Halloween", _on(10, 31), ("halloween",)),
    Feast("der Reformationstag", _on(10, 31), ("reformationstag",), ("BB", "HB", "HH", "MV", "NI", "SN", "ST", "SH", "TH")),
    Feast("Allerheiligen", _on(11, 1), ("allerheiligen",), ("BW", "BY", "NW", "RP", "SL")),
    Feast("Allerseelen", _on(11, 2), ("allerseelen",)),
    Feast("der Martinstag", _on(11, 11), ("martinstag", "sankt martin", "st martin")),
    Feast("der Volkstrauertag", lambda y: advent(y) - timedelta(weeks=2), ("volkstrauertag",)),
    Feast("der Buß- und Bettag", lambda y: advent(y) - timedelta(days=11), ("buß und bettag", "buß- und bettag", "bußtag"), ("SN",)),
    Feast("Totensonntag", lambda y: advent(y) - timedelta(weeks=1), ("totensonntag", "ewigkeitssonntag")),
    Feast("der erste Advent", lambda y: advent(y, 1), ("1. advent", "1. adventssonntag", "advent")),
    Feast("der zweite Advent", lambda y: advent(y, 2), ("2. advent", "2. adventssonntag")),
    Feast("der dritte Advent", lambda y: advent(y, 3), ("3. advent", "3. adventssonntag")),
    Feast("der vierte Advent", lambda y: advent(y, 4), ("4. advent", "4. adventssonntag")),
    Feast("Nikolaus", _on(12, 6), ("nikolaus", "nikolaustag")),
    Feast("Heiligabend", _on(12, 24), ("heiligabend", "heiligabends", "heiliger abend", "heilig abend", "weihnachtsabend")),
    Feast("der erste Weihnachtstag", _on(12, 25), ("weihnachten", "1. weihnachtstag", "1. weihnachtsfeiertag"), "all"),
    Feast("der zweite Weihnachtstag", _on(12, 26), ("2. weihnachtstag", "2. weihnachtsfeiertag"), "all"),
    Feast("Silvester", _on(12, 31), ("silvester", "sylvester")),
)
# 17 June 2028, once, in Berlin only: 75 years after the uprising in East Germany.
_ONCE = {date(2028, 6, 17): ("der Jahrestag des Volksaufstands", ("BE",))}
_BY_NAME = {name: feast for feast in FEASTS for name in feast.spoken}
_FEAST = "|".join(sorted(map(re.escape, _BY_NAME), key=len, reverse=True))
_FIRST_YEAR = 2023  # The states changed their laws before that.

_ART = r"(?:(?:der|den|dem|die|das|am|zum|zur|an|auf|zu) )*"
_WHEN = (rf"{_ART}(?:(?P<rel>heute|gestern|vorgestern|morgen|übermorgen)|(?:(?P<which>nächsten|kommenden|diesen|letzten|vergangenen|nächster|nächste) )?(?P<wday>{DAY})"
         rf"|(?P<d>\d{{1,2}})\. (?P<m>{MONTH})(?: (?P<y>\d{{4}}))?|(?P<feast>{_FEAST})(?: (?:im jahr )?(?P<fy>\d{{4}})| (?P<fr>nächstes jahr|dieses jahr|letztes jahr))?)")


def _named(prefix: str) -> str:
    return re.sub(r"\?P<(\w+)>", lambda m: f"?P<{prefix}{m[1]}>", _WHEN)


@dataclass
class Day:
    day: date
    said: str = ""  # how to name it: "Der erste Advent"
    fixed: bool = False  # a full date with its year was given
    feast: Feast | None = None


def find_day(groups: dict, today: date, prefix: str = "", *, past: bool = False) -> Day | None:
    """The day a _WHEN match means. Without a year the next one, with past the last one."""
    get = lambda key: groups.get(prefix + key)  # noqa: E731
    if get("rel"):
        return Day(today + timedelta(days={"vorgestern": -2, "gestern": -1, "heute": 0, "morgen": 1, "übermorgen": 2}[get("rel")]), get("rel"))
    if get("wday"):
        index = _DAYS.index("samstag" if get("wday") == "sonnabend" else get("wday"))
        if get("which") in ("letzten", "vergangenen") or past:
            return Day(today - timedelta(days=(today.weekday() - index) % 7 or 7))
        return Day(today + timedelta(days=(index - today.weekday()) % 7 or 7))
    if get("feast"):
        feast = _BY_NAME[get("feast")]
        year = int(get("fy")) if get("fy") else {"nächstes jahr": today.year + 1, "dieses jahr": today.year, "letztes jahr": today.year - 1}.get(get("fr") or "")
        if year is not None:
            return Day(feast.when(year), feast.name, True, feast) if 1600 <= year <= 3000 else None
        found = feast.when(today.year)
        if past and found > today:
            found = feast.when(today.year - 1)
        elif not past and found < today:
            found = feast.when(today.year + 1)
        return Day(found, feast.name, False, feast)
    number_, month = int(get("d")), _MONTHS[get("m")]
    if get("y"):
        try:
            return Day(date(int(get("y")), month, number_), fixed=True) if 1583 <= int(get("y")) <= 9000 else None
        except ValueError:
            return None
    step = -1 if past else 1
    for year in range(today.year, today.year + 9 * step, step):  # 29 February waits for its year.
        try:
            found = date(year, month, number_)
        except ValueError:
            continue
        if found == today or (found < today) == past:
            return Day(found)
    return None


def _bad_day(groups: dict, prefix: str = "") -> str | None:
    """ "31. April": say that there is no such day instead of asking anyone else."""
    if not groups.get(prefix + "d"):
        return None
    number_, month, year = int(groups[prefix + "d"]), _MONTHS[groups[prefix + "m"]], groups.get(prefix + "y")
    longest = 29 if month == 2 and (year is None or calendar.isleap(int(year))) else calendar.monthrange(2023, month)[1]
    if 1 <= number_ <= longest:
        return None
    return f"Einen {day_text(date(2024, month, 1), year=False).replace('ersten', ordinal(number_) if number_ else 'nullten')} gibt es nicht." if number_ < 100 else None


# ---------------------------------------------------------------- the sentences
_NUM = r"(?:\d+|ein|eine[nmr]?)"
_SPAN = rf"(?P<n>{_NUM}) (?P<u>tag(?:en?)?|wochen?|monat(?:en?)?|jahr(?:en?)?)"
_WEEKDAY = tuple(re.compile(p) for p in (
    rf"(?:welcher|was für ein) (?:wochen)?tag (?:ist|war|wird|haben wir|hatten wir) {_WHEN}(?: (?:gewesen|sein))?",
    rf"(?:welcher|was für ein) (?:wochen)?tag {_WHEN} (?:ist|war|wird)",
    rf"(?:auf )?(?:welchen|was für einen) (?:wochen)?tag (?:fällt|fiel|haben wir|hatten wir) {_WHEN}",
    rf"was (?:ist|war) {_WHEN} für ein (?:wochentag|tag|datum)",
    rf"(?:ist|war|fällt) {_WHEN} (?:ein|auf einen|auf ein) (?P<guess>{DAY}|wochenende)",
))
_DATE_OF = tuple(re.compile(p) for p in (
    rf"(?:welches datum|der wievielte|den wievielten) (?:ist|war|haben wir|hatten wir) {_WHEN}",
    rf"wann (?:ist|war|haben wir|feiern wir|feiert man|kommt)(?: eigentlich| genau| wieder)* (?P<own>{_ART}(?:{_FEAST})(?: (?:im jahr )?\d{{4}}| (?:nächstes|dieses|letztes) jahr)?)(?: wieder)?",
    rf"(?:an welchem|welches) (?:tag|datum) (?:ist|hat) (?P<own>{_ART}(?:{_FEAST})(?: (?:im jahr )?\d{{4}}| (?:nächstes|dieses|letztes) jahr)?)",
))
_AHEAD = tuple(re.compile(p) for p in (
    rf"(?:welcher (?:wochen)?tag|welches datum|was für ein (?:wochen)?tag|was für ein datum|der wievielte) (?:ist|wird|haben wir|wäre)(?: es)?(?: heute)? in {_SPAN}(?: sein)?",
    rf"was (?:ist|haben wir) in {_SPAN} für ein (?:wochentag|tag|datum)",
    rf"(?:heute|von heute) (?:in|plus) {_SPAN}(?: ist welcher tag| ist welches datum)?",
    rf"(?:welcher (?:wochen)?tag|welches datum|was für ein (?:wochen)?tag|der wievielte) war (?:es )?(?P<ago>vor) {_SPAN}",
))
_UNTIL = tuple(re.compile(p) for p in (
    rf"wie ?viele? (?P<what>tage|wochen|nächte)(?: sind es| ist es| sinds| dauert es| haben wir)?(?: noch)?(?: genau)? bis {_WHEN}(?: noch)?(?: sind es)?",
    rf"wie ?viele? (?P<what>tage|wochen|nächte) (?:es )?(?:noch )?(?:sind )?(?:es )?bis {_WHEN}(?: sind)?",
    rf"wie lange(?: ist es| dauert es| haben wir)?(?: noch)? bis {_WHEN}(?: noch)?",
    rf"wie oft (?:muss ich|müssen wir|muss man)?(?: noch)? ?schlafen bis {_WHEN}",
    rf"in wie ?vielen (?P<what>tagen|wochen) (?:ist|haben wir) {_WHEN}",
    rf"wie lange dauert es noch bis {_WHEN}",
    rf"countdown (?:bis )?{_WHEN}",
))
_SINCE = tuple(re.compile(p) for p in (
    rf"wie ?viele? (?P<what>tage|wochen)(?: sind| ist)?(?: es)? seit {_WHEN}(?: vergangen| her)?",
    rf"wie ?viele? (?P<what>tage|wochen) (?:ist|liegt) {_WHEN} (?:her|zurück)",
    rf"(?:vor )?wie ?viele?n? (?P<what>tagen|wochen) war {_WHEN}",
    rf"wie lange ist {_WHEN} her",
))
_BETWEEN = re.compile(rf"wie ?viele? (?P<what>tage|wochen) (?:liegen |sind |sind es |liegt )?(?:zwischen|von|vom) {_named('a')} (?:und|bis) {_named('b')}(?: vergangen)?")
_WEEK = re.compile(rf"(?:(?:in )?welche(?:r)? (?:kalenderwoche|kw|woche) (?:ist|haben wir|sind wir|liegt|war|fällt)(?: (?P<of>{_WHEN}))?|(?:die )?wievielte (?:kalenderwoche|woche) (?:ist|haben wir)(?: heute)?|kalenderwoche(?: heute)?|(?:die )?aktuelle kalenderwoche)")
_WEEK_START = re.compile(r"(?:wann (?:ist|beginnt|war)|von wann bis wann (?:geht|ist)) (?:die )?(?:kalenderwoche|kw) (?P<w>\d{1,2})(?: (?P<y>\d{4}))?|wann (?:ist|beginnt) (?:die )?(?P<w2>\d{1,2})\. kalenderwoche(?: (?P<y2>\d{4}))?")
_WEEKS_IN = re.compile(r"wie viele (?:kalenderwochen|wochen) hat (?:das jahr )?(?P<y>\d{4}|dieses jahr|das jahr)")
_LEAP = re.compile(r"(?:ist|war|wird) (?:das jahr )?(?P<y>\d{4}|dieses jahr|nächstes jahr) ein schaltjahr|wann ist (?:das nächste|wieder ein|wieder|das nächste mal ein) schaltjahr|(?:ist|haben wir)(?: heuer| dieses jahr) ein schaltjahr")
_MONTH_DAYS = re.compile(rf"wie viele tage hat (?:der (?:monat )?)?(?P<m>{MONTH}|dieser monat|nächste monat)(?: (?:im jahr )?(?P<y>\d{{4}}))?")
_NUMBER_OF_DAY = re.compile(r"(?:der |den )?wievielte(?:r|n)? tag (?:des jahres|im jahr) (?:ist|haben wir)(?: heute)?|wie viele tage (?:hat (?:das|dieses) jahr noch|sind es noch in diesem jahr|bleiben noch in diesem jahr|bleiben in diesem jahr noch)")
_CLOCKS = re.compile(
    r"wann (?:wird|werden)(?: wieder| das nächste mal)? (?:die )?(?:uhr|uhren|zeit)(?: wieder| das nächste mal)? (?:umgestellt|vorgestellt|zurückgestellt)|"
    r"wann (?:ist|kommt)(?: wieder| die nächste| die)* (?:zeitumstellung|uhrumstellung)|wann (?:beginnt|ist|fängt)(?: wieder)? (?:die )?(?P<w>sommerzeit|winterzeit|normalzeit)(?: an)?|"
    r"(?:haben wir|ist)(?: gerade| noch| schon)? (?P<now>sommerzeit|winterzeit)|(?:wird|werden) die (?:uhr|uhren)(?: im (?P<month>märz|oktober|frühling|frühjahr|herbst|sommer|winter))? (?P<way>vor|zurück)(?:gestellt)?(?: oder (?:vor|zurück)(?:gestellt)?)?")
_ZODIAC = tuple(re.compile(p) for p in (
    rf"(?:welches|was für ein) sternzeichen (?:ist|hat|bin ich|haben|hat jemand|hat man)(?: (?:wenn )?(?:ich|man|jemand))?(?: der| die)?(?: ist| bin)? ?(?:geboren )?{_WHEN}(?: (?:geboren(?: (?:ist|bin|wurde))?|geburtstag(?: habe| hat)?))?",
    rf"(?:ich|jemand) (?:bin|ist) {_WHEN} geboren (?:was|welches) (?:ist mein |sternzeichen bin ich|sternzeichen ist das)(?:sternzeichen)?",
    rf"sternzeichen (?:für |von |am )?{_WHEN}",
))
_AGE = tuple(re.compile(p) for p in (
    rf"wie alt (?:ist|wird|wäre|bin|werde)(?: (?:ich|jemand|man|einer|eine|eine person))(?: heute| dieses jahr)?(?: (?:wenn (?:ich|er|sie|man)|der|die))?(?: am| im jahr| in)? (?:(?P<d>\d{{1,2}})\. (?P<m>{MONTH}) )?(?P<y>1[89]\d\d|20\d\d)(?: (?:geboren(?: (?:ist|wurde|bin|wird))?|auf die welt (?:kam|gekommen ist)))",
    rf"(?:ich bin|ich wurde)(?: am| im jahr| in)? (?:(?P<d>\d{{1,2}})\. (?P<m>{MONTH}) )?(?P<y>1[89]\d\d|20\d\d) geboren wie alt bin ich",
))
_HOLIDAY = re.compile(
    rf"(?:ist|war|haben wir|hat)(?: denn)? (?:der tag )?{_WHEN}(?: (?:denn |eigentlich )?(?:in|im) (?P<state>[\wäöüß-]+(?: ?-? ?(?:württemberg|vorpommern|westfalen|pfalz|anhalt|holstein))?))? (?:ein |ein gesetzlicher |gesetzlicher |auch )?feiertag(?: (?:in|im) (?P<state2>[\wäöüß -]+?))?")
_NEXT_HOLIDAY = re.compile(r"(?:wann|welcher) ist (?:der |unser )?(?:nächste[rn]? )(?:gesetzliche )?feiertag(?: (?:in|im) (?P<state>[\wäöüß -]+?))?|(?:nächster|der nächste) feiertag|wann haben wir (?:wieder|das nächste mal|den nächsten) (?:einen )?feiertag")
_HOLIDAYS_OF = re.compile(rf"(?:welche|was für) (?:gesetzlichen? )?feiertage (?:gibt es|sind|haben wir|kommen)(?: noch)?(?: (?:im (?P<m>{MONTH})|(?:im jahr )?(?P<y>\d{{4}})|dieses jahr|in diesem jahr))?(?: noch)?(?: (?:in|im) (?P<state>[\wäöüß -]+?))?")
_WHERE_OFF = re.compile(rf"(?:wo|in welchen (?:bundes)?ländern) ist {_ART}(?P<feast>{_FEAST}) (?:ein )?(?:gesetzlicher )?feiertag|ist {_ART}(?P<feast2>{_FEAST}) (?:ein )?(?:gesetzlicher )?feiertag")

_SIGNS = (("Steinbock", 1, 20), ("Wassermann", 2, 19), ("Fische", 3, 20), ("Widder", 4, 20), ("Stier", 5, 20), ("Zwillinge", 6, 21), ("Krebs", 7, 22),
          ("Löwe", 8, 23), ("Jungfrau", 9, 23), ("Waage", 10, 23), ("Skorpion", 11, 22), ("Schütze", 12, 21), ("Steinbock", 12, 31))


def _of(patterns, text: str) -> re.Match | None:
    return next((m for p in patterns if (m := p.fullmatch(text))), None)


def on_day(day: date, today: date) -> str:
    """ "am Montag, dem dritten Mai", with the year only when it is not this one."""
    return f"am {DAYS[day.weekday()]}, dem {day_text(day, year=day.year != today.year)}"


def _apart(days: int) -> str:
    """How far away, in days, and in weeks where that helps."""
    text = count(days, "ein Tag", "Tage")
    weeks, rest = divmod(days, 7)
    if days > 14:
        text += f", also {number(weeks)} Wochen" + (f" und {count(rest, 'ein Tag', 'Tage')}" if rest else "")
    return text


def answer(text: str, today: date, location: str = "") -> str | None:
    if re.search(r"österreich|schweiz|austria|switzerland", location, re.I):
        location = "-"  # Their public holidays are not in this table.
    if "feiertag" in text:
        text = text.replace(" in deutschland", "")
    for part in (_holidays, _weekday, _until, _weeks, _clocks, _person):
        if (reply := part(text, today, location)) is not None:
            return reply
    return None


def _shift(today: date, many: int, unit: str) -> date | None:
    try:
        if unit.startswith("tag"):
            return today + timedelta(days=many)
        if unit.startswith("woche"):
            return today + timedelta(weeks=many)
        months = many * (12 if unit.startswith("jahr") else 1)
        index = today.year * 12 + today.month - 1 + months
        year, month = divmod(index, 12)
        if not 1600 <= year <= 3000:
            return None
        return date(year, month + 1, min(today.day, calendar.monthrange(year, month + 1)[1]))
    except (OverflowError, ValueError):
        return None


def _weekday(text: str, today: date, location: str) -> str | None:
    if match := _of(_AHEAD, text):
        many = int(match["n"]) if match["n"].isdigit() else 1
        ago = bool(match.groupdict().get("ago"))
        day = _shift(today, -many if ago else many, match["u"])
        if day is None or not 1600 <= day.year <= 3000:
            return None
        unit = {"tag": ("einem Tag", "Tagen"), "woch": ("einer Woche", "Wochen"), "mona": ("einem Monat", "Monaten"), "jahr": ("einem Jahr", "Jahren")}[match["u"][:4].removesuffix("e") if match["u"].startswith("tag") else match["u"][:4]]
        return f"{'Vor' if ago else 'In'} {count(many, *unit)} {'war' if ago else 'ist'} {DAYS[day.weekday()]}, der {day_text(day, ending='e')}."
    if match := _of(_WEEKDAY, text):
        groups = match.groupdict()
        past = bool(re.search(r"\b(?:war|fiel|hatten)\b", text))
        found = find_day(groups, today, past=past)
        if found is None:
            return _bad_day(groups)
        day = found.day
        verb = "war" if day < today else "ist"
        if groups.get("guess"):
            hit = day.weekday() >= 5 if groups["guess"] == "wochenende" else DAYS[day.weekday()].lower() == groups["guess"].replace("sonnabend", "samstag")
            return f"{'Ja' if hit else 'Nein'}, {_subject(found, today)} {verb} ein {DAYS[day.weekday()]}."
        if groups.get("wday"):
            return None  # "Welcher Tag ist Montag" asks for something else.
        if groups.get("rel"):
            return f"{upper(found.said)} {verb} {DAYS[day.weekday()]}, der {day_text(day, ending='e')}."
        return f"{upper(_subject(found, today))} {verb} ein {DAYS[day.weekday()]}."
    if match := _of(_DATE_OF, text):
        groups = match.groupdict()
        past = " war " in text
        if groups.get("own"):
            inner = re.fullmatch(_WHEN, groups["own"])
            groups = inner.groupdict() if inner else {}
        elif groups.get("feast"):
            pass
        elif not groups.get("rel") and not groups.get("wday"):
            return None
        found = find_day(groups, today, past=past) if groups else None
        if found is None:
            return None
        day = found.day
        verb = "war" if day < today else "ist"
        if found.feast is None:
            lead = upper(found.said) if found.said else f"{'Der letzte' if day < today else 'Der nächste'} {DAYS[day.weekday()]}"
            tail = f"{DAYS[day.weekday()]}, der {day_text(day, ending='e')}" if found.said else f"der {day_text(day, ending='e')}"
            return f"{lead} {verb} {tail}."
        if day == today:
            return f"Heute. {upper(found.said)} ist genau heute."
        when = f"am {DAYS[day.weekday()]}, dem {day_text(day)}"
        if groups.get("feast") in ("weihnachten",):
            return f"Der erste Weihnachtstag {verb} {when}, Heiligabend am Tag davor."
        if groups.get("feast") == "advent":
            return f"Der erste Advent {verb} {when}."
        return f"{upper(found.said)} {verb} {when}."
    return None


def _subject(found: Day, today: date) -> str:
    if found.said:
        return found.said + (f" {year_text(found.day.year)}" if found.fixed else "")
    return f"der {day_text(found.day, ending='e', year=found.fixed or found.day.year != today.year)}"


def _until(text: str, today: date, location: str) -> str | None:
    if match := _BETWEEN.fullmatch(text):
        groups = match.groupdict()
        first = find_day(groups, today, "a")
        if first is None:
            return _bad_day(groups, "a")
        # Without a year the second day follows the first: "vom 20. Dezember bis zum 3. Januar".
        second = find_day(groups, first.day, "b") if not groups.get("brel") else find_day(groups, today, "b")
        if second is None:
            return _bad_day(groups, "b")
        days = abs((second.day - first.day).days)
        text = _apart(days) if match["what"] == "tage" else _weeks_apart(days)
        return f"Vom {day_text(first.day)} bis zum {day_text(second.day)} sind es {text}."
    if match := _of(_UNTIL, text):
        groups = match.groupdict()
        found = find_day(groups, today)
        if found is None:
            return _bad_day(groups)
        days = (found.day - today).days
        if groups.get("feast") == "weihnachten":
            # Christmas is counted to Christmas Eve in this country, and both are said.
            eve = (date(found.day.year, 12, 24) - today).days
            if days == 0 or eve == 0:
                return "Es ist so weit, heute ist " + ("Weihnachten." if days == 0 else "Heiligabend.")
            if eve > 0:
                left = _left(eve, text, groups)
                return f"{left} bis Heiligabend." if eve > 1 else "Morgen ist Heiligabend."
        if days < 0:
            return f"Das ist schon vorbei, {'gestern' if days == -1 else f'seit {number(-days)} Tagen'}."
        if days == 0:
            return "Das ist heute."
        if found.feast is None and not found.said:
            goal = f"zum {day_text(found.day, year=found.fixed or found.day.year != today.year)}"
        elif found.feast is None:
            goal = found.said
        else:
            goal = _to(found)
        if groups.get("wday"):
            goal = DAYS[found.day.weekday()]
        return f"{_left(days, text, groups)} bis {goal}."
    if match := _of(_SINCE, text):
        groups = match.groupdict()
        found = find_day(groups, today, past=True)
        if found is None:
            return _bad_day(groups)
        days = (today - found.day).days
        if days < 0:
            return None
        if days == 0:
            return "Das ist heute."
        span = _apart(days) if (groups.get("what") or "tage").startswith("tag") else _weeks_apart(days)
        years = _full_years(found.day, today)
        more = f" Das sind {count(years, 'ein volles Jahr', 'volle Jahre')}." if years and groups.get("y") else ""
        return f"Seit dem {day_text(found.day)} {'ist' if days == 1 else 'sind'} es {span}.{more}"
    return None


def _to(found: Day) -> str:
    """ "bis Ostersonntag", "bis zum ersten Advent"."""
    name = found.said
    if name.startswith("der "):
        words = name[4:].split(" ")
        words[0] = re.sub(r"e$", "en", words[0]) if words[0].endswith("e") and len(words) > 1 and words[0] != "Tag" else words[0]
        name = "zum " + " ".join(words)
    return name + (f" {year_text(found.day.year)}" if found.fixed else "")


def _left(days: int, text: str, groups: dict) -> str:
    if "schlafen" in text or groups.get("what") == "nächte":
        return f"Noch {count(days, 'einmal', 'Mal')} schlafen"
    if (groups.get("what") or "").startswith("woche"):
        return f"Noch {_weeks_apart(days)}"
    return f"Noch {_apart(days)}" + ("," if days > 14 else "")


def _weeks_apart(days: int) -> str:
    weeks, rest = divmod(days, 7)
    if not weeks:
        return count(days, "ein Tag", "Tage")
    return count(weeks, "eine Woche", "Wochen") + (f" und {count(rest, 'ein Tag', 'Tage')}" if rest else "")


def _full_years(start: date, end: date) -> int:
    return end.year - start.year - ((end.month, end.day) < (start.month, start.day))


def _weeks(text: str, today: date, location: str) -> str | None:
    if match := _WEEK.fullmatch(text):
        groups = match.groupdict()
        found = find_day(groups, today) if groups.get("of") else Day(today, "heute")
        if found is None:
            return _bad_day(groups)
        year, week, _ = found.day.isocalendar()
        more = f", und zwar die des Jahres {year}" if year != found.day.year else ""
        if found.day == today:
            return f"Wir haben Kalenderwoche {week}{more}."
        return f"{upper(_subject(found, today))} liegt in Kalenderwoche {week}{more}." if not groups.get("rel") else f"{upper(found.said)} ist Kalenderwoche {week}{more}."
    if match := _WEEK_START.fullmatch(text):
        week, year = int(match["w"] or match["w2"]), match["y"] or match["y2"]
        longest = lambda y: date(y, 12, 28).isocalendar()[1]  # noqa: E731
        when_ = int(year) if year else today.isocalendar()[0]
        if not 1 <= week <= 53 or not 1600 <= when_ <= 3000:
            return "Kalenderwochen gibt es von 1 bis 52, in manchen Jahren bis 53." if not 1 <= week <= 53 else None
        if week > longest(when_):
            return f"Das Jahr {year_text(when_)} hat nur 52 Kalenderwochen."
        monday = date.fromisocalendar(when_, week, 1)
        if not year and monday + timedelta(days=6) < today and week <= longest(when_ + 1):
            monday = date.fromisocalendar(when_ + 1, week, 1)
        return f"Kalenderwoche {week} geht von Montag, dem {day_text(monday)}, bis Sonntag, dem {day_text(monday + timedelta(days=6))}."
    if match := _WEEKS_IN.fullmatch(text):
        year = int(match["y"]) if match["y"].isdigit() else today.year
        return f"Das Jahr {year_text(year)} hat {date(year, 12, 28).isocalendar()[1]} Kalenderwochen." if 1600 <= year <= 3000 else None
    if match := _LEAP.fullmatch(text):
        said = match["y"]
        if said or "heuer" in text or "dieses jahr ein" in text:
            year = int(said) if said and said.isdigit() else today.year + (said == "nächstes jahr")
            if not 1583 <= year <= 9000:
                return None
            nxt = next(y for y in range(year, year + 9) if calendar.isleap(y))
            if calendar.isleap(year):
                return f"Ja, {year_text(year)} {'war' if year < today.year else 'ist'} ein Schaltjahr."
            return f"Nein, {year_text(year)} {'war' if year < today.year else 'ist'} keines. Das nächste danach ist {year_text(nxt)}."
        nxt = next(y for y in range(today.year + (calendar.isleap(today.year) and today > date(today.year, 2, 28)), today.year + 10) if calendar.isleap(y))
        return f"Das nächste Schaltjahr ist {year_text(nxt)}." if nxt != today.year else f"Dieses Jahr, {year_text(nxt)}, ist eines."
    if match := _MONTH_DAYS.fullmatch(text):
        said = match["m"]
        month = _MONTHS.get(said) or (today.month if said.startswith("dieser") else today.month % 12 + 1)
        year = int(match["y"]) if match["y"] else today.year + (said.startswith("nächste") and month == 1)
        if not 1583 <= year <= 9000:
            return None
        days = calendar.monthrange(year, month)[1]
        if month == 2 and not match["y"]:
            return f"Der Februar hat 28 Tage, in Schaltjahren 29. In diesem Jahr sind es {days}."
        return f"Der {MONTHS[month - 1]} hat {days} Tage."
    if _NUMBER_OF_DAY.fullmatch(text):
        of = today.timetuple().tm_yday
        left = 365 + calendar.isleap(today.year) - of
        return f"Heute ist der {ordinal(of, 'e')} Tag des Jahres. {upper(count(left, 'ein Tag bleibt', 'Tage bleiben'))} noch."
    return None


def _clocks(text: str, today: date, location: str) -> str | None:
    match = _CLOCKS.fullmatch(text)
    if not match:
        return None
    changes = [(_nth(m, 6, -1)(y), m == 3) for y in (today.year, today.year + 1) for m in (3, 10)]
    summer = _nth(3, 6, -1)(today.year) <= today < _nth(10, 6, -1)(today.year)
    if match["now"]:
        is_ = summer == (match["now"] == "sommerzeit")
        return f"{'Ja' if is_ else 'Nein'}, wir haben {'Sommerzeit' if summer else 'Winterzeit'}."
    want = {"sommerzeit": True, "winterzeit": False, "normalzeit": False}.get(match["w"] or "")
    if match["month"]:
        want = match["month"] in ("märz", "frühling", "frühjahr", "sommer")
    elif "vorgestellt" in text:
        want = True
    elif "zurückgestellt" in text and "vor" not in text.split("zurück")[0].split():
        want = False
    day, forward = next((d, f) for d, f in changes if d >= today and (want is None or f == want))
    return (f"In der Nacht zu {'heute' if day == today else 'morgen' if (day - today).days == 1 else f'Sonntag, dem {day_text(day)}'}. Die Uhr wird "
            + ("von zwei auf drei Uhr vorgestellt, die Nacht ist eine Stunde kürzer." if forward else "von drei auf zwei Uhr zurückgestellt, die Nacht ist eine Stunde länger."))


def zodiac(day: date) -> tuple[str, bool]:
    """(sign, whether the date is close to a border, where the year decides)."""
    sign = next(name for name, month, last in _SIGNS if (day.month, day.day) <= (month, last))
    border = any(day.month == month and abs(day.day - last) <= 1 or (day.month == month and day.day == last + 1) for _, month, last in _SIGNS[:-1])
    return sign, border


def age(born: date, today: date) -> int:
    return _full_years(born, today)


def _person(text: str, today: date, location: str) -> str | None:
    if match := _of(_ZODIAC, text):
        groups = match.groupdict()
        if groups.get("feast") or groups.get("wday"):
            return None
        found = find_day(groups, today)
        if found is None:
            return _bad_day(groups)
        sign, border = zodiac(found.day)
        name = f"der {day_text(found.day, ending='e', year=False)}"
        edge = " Der Tag liegt allerdings an der Grenze, je nach Jahr kann es auch das Zeichen daneben sein." if border else ""
        return f"{upper(name)} steht im Zeichen {'der' if sign in ('Fische', 'Zwillinge', 'Jungfrau', 'Waage') else 'des'} {_genitive(sign)}.{edge}"
    if match := _of(_AGE, text):
        year = int(match["y"])
        if match["d"]:
            try:
                born = date(year, _MONTHS[match["m"]], int(match["d"]))
            except ValueError:
                return _bad_day(match.groupdict())
            if born > today:
                return "Dieser Tag liegt noch in der Zukunft."
            years = age(born, today)
            if (born.month, born.day) == (today.month, today.day):
                return f"{count(years, 'Ein Jahr', 'Jahre')}, und das genau heute. Meinen Glückwunsch."
            return f"{count(years, 'Ein Jahr', 'Jahre')}."
        years = today.year - year
        if years < 0:
            return "Dieses Jahr liegt noch in der Zukunft."
        if years == 0:
            return "Noch kein Jahr."
        return f"{years} Jahre, wenn der Geburtstag in diesem Jahr schon war, sonst {years - 1}."
    return None


def _genitive(sign: str) -> str:
    return {"Steinbock": "Steinbocks", "Wassermann": "Wassermanns", "Widder": "Widders", "Stier": "Stiers", "Krebs": "Krebses", "Löwe": "Löwen",
            "Skorpion": "Skorpions", "Schütze": "Schützen"}.get(sign, sign)


# --------------------------------------------------------------- public holidays
def state_of(text: str) -> str | None:
    """The federal state in an address or a spoken name, None when there is none or more than one."""
    key = re.sub(r"[^a-zäöüß]", "", text.casefold())
    found = [code for code, name in STATES.items() if re.sub(r"[^a-zäöüß]", "", name.casefold()) in key]
    if "sachsenanhalt" in key and "SN" in found:
        found.remove("SN")
    if "niedersachsen" in key and "SN" in found:
        found.remove("SN")
    if not found and "nrw" in re.findall(r"[a-zäöüß]+", text.casefold()):
        found = ["NW"]
    if not found and text.strip() == "meck pomm":
        found = ["MV"]
    return found[0] if len(found) == 1 else None


def holidays(year: int) -> list[tuple[date, str, str | tuple[str, ...], str]]:
    """(day, name, where, restriction) of every public holiday, in the order of the year."""
    rows = [(f.when(year), f.name, f.off, f.partly) for f in FEASTS if f.off]
    rows += [(day, name, where, "") for day, (name, where) in _ONCE.items() if day.year == year]
    return sorted(rows, key=lambda r: r[0])


def _holds_in(where: str | tuple[str, ...], state: str) -> bool:
    return where == "all" or state in where


def _where(where: str | tuple[str, ...], partly: str) -> str:
    if where == "all":
        return "in ganz Deutschland"
    names = [STATES[s] if s != "SL" else "dem Saarland" for s in where]
    text = _IN_STATE["SL"] if where == ("SL",) else f"in {joined(names)}"
    return text + (f", dazu {partly}" if partly else "")


def _holidays(text: str, today: date, location: str) -> str | None:
    home = state_of(location)
    if match := _WHERE_OFF.fullmatch(text):
        feast = _BY_NAME[match["feast"] or match["feast2"]]
        if feast.spoken[0] == "ostern":
            feast = _BY_NAME["ostermontag"]
        elif feast.spoken[0] == "pfingsten":
            feast = _BY_NAME["pfingstmontag"]
        if location == "-":
            return None
        if feast.name == "Halloween":
            return "Halloween nicht. Am selben Tag ist aber Reformationstag, und der ist Feiertag " + _where(_BY_NAME["reformationstag"].off, "") + "."
        if not feast.off:
            return f"Nein, {feast.name} ist in Deutschland kein gesetzlicher Feiertag."
        if match["feast2"] and home:
            return _verdict(feast.name, feast.off, feast.partly, home)
        yes = "Ja, " if match["feast2"] and feast.off == "all" else ""
        return f"{yes}{feast.name if yes else upper(feast.name)} ist Feiertag {_where(feast.off, feast.partly)}."
    if match := _NEXT_HOLIDAY.fullmatch(text):
        said = match["state"]
        state = state_of(said) if said else home
        if (said and state is None) or location == "-":
            return None
        rows = [r for y in (today.year, today.year + 1) for r in holidays(y) if r[0] > today]
        day, name, _, _ = next(r for r in rows if (_holds_in(r[2], state) if state else r[2] == "all"))
        days = (day - today).days
        text = f"Der nächste {'' if state else 'bundesweite '}Feiertag ist {name}, {'morgen' if days == 1 else 'übermorgen' if days == 2 else on_day(day, today)}."
        if not state:
            early = next((r for r in rows if r[0] < day and r[2] != "all"), None)
            if early:
                text += f" Davor kommt {early[1]} {on_day(early[0], today)}, aber nur {_where(early[2], early[3])}."
        return text
    if match := _HOLIDAYS_OF.fullmatch(text):
        said = match["state"]
        state = state_of(said) if said else home
        if (said and state is None) or location == "-":
            return None
        year = int(match["y"]) if match["y"] else today.year
        if not _FIRST_YEAR <= year <= 2100:
            return None
        if match["m"] and _MONTHS[match["m"]] < today.month:
            year += 1
        rows = [r for r in holidays(year) if (_holds_in(r[2], state) if state else r[2] == "all" or match["m"])]
        rows = [r for r in rows if r[0].month == _MONTHS[match["m"]]] if match["m"] else rows if match["y"] else [r for r in rows if r[0] > today]
        if not rows:
            return f"Im {MONTHS[_MONTHS[match['m']] - 1]} gibt es keinen gesetzlichen Feiertag." if match["m"] else "In diesem Jahr kommt keiner mehr."
        parts = [f"{r[1]} am {day_text(r[0], year=False)}" + ("" if state or r[2] == "all" else f" nur {_where(r[2], r[3])}") for r in rows]
        lead = f"{upper(_IN_STATE.get(state, f'in {STATES[state]}'))}: " if state else "" if match["m"] else "Bundesweit: "
        return upper(lead + joined(parts)) + "."
    match = _HOLIDAY.fullmatch(text)
    if not match:
        return None
    groups = match.groupdict()
    said = groups["state"] or groups["state2"]
    state = state_of(said) if said else home
    if (said and state is None) or location == "-":
        return None
    found = find_day(groups, today, past=" war " in f" {text} ")
    if found is None:
        return _bad_day(groups)
    if not _FIRST_YEAR <= found.day.year <= 2100:
        return None
    rows = [r for r in holidays(found.day.year) if r[0] == found.day]
    if not rows:
        eve = next((f.name for f in FEASTS if f.when(found.day.year) == found.day), None)
        extra = f" {upper(eve)} ist kein gesetzlicher Feiertag." if eve else " Es ist allerdings ein Sonntag." if found.day.weekday() == 6 else ""
        return f"Nein, {_day_name(found, today)} {'war' if found.day < today else 'ist'} kein Feiertag.{extra}" if not eve else f"Nein.{extra}"
    day, name, where, partly = max(rows, key=lambda r: 99 if r[2] == "all" else (100 if state and state in r[2] else len(r[2])))
    if state:
        return _verdict(name, where, partly, state)
    if where == "all":
        return f"Ja, {'gestern war' if groups.get('rel') == 'gestern' else 'das ist'} {name}, in ganz Deutschland frei."
    return f"Nur in einigen Bundesländern. {upper(name)} ist Feiertag {_where(where, partly)}."


def _verdict(name: str, where: str | tuple[str, ...], partly: str, state: str) -> str:
    place = _IN_STATE.get(state, f"in {STATES[state]}")
    if where == "all":
        return f"Ja, das ist {name}, in ganz Deutschland Feiertag."
    if state in where:
        return f"Ja, {name} ist {place} Feiertag."
    if (state == "BY" and "Bayern" in partly) or (STATES[state] in partly):
        return f"Das kommt auf den Ort an. {upper(name)} ist {place} nur in einem Teil der Gemeinden Feiertag."
    return f"Nein, {place} nicht. {upper(name)} ist Feiertag {_where(where, partly)}."


def _day_name(found: Day, today: date) -> str:
    if found.said in ("heute", "morgen", "übermorgen", "gestern", "vorgestern"):
        return found.said
    return f"{DAYS[found.day.weekday()]}, der {day_text(found.day, ending='e', year=found.day.year != today.year)},"
