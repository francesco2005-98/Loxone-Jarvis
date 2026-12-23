"""Moon phases, day length and the start of the seasons, computed in the house (after J. Meeus, Astronomical Algorithms).

The instants of the phases are good to a few minutes, those of the seasons to about a minute.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone, tzinfo

from ...agenda import DAYS
from ...location import sun_times
from .words import DAY, clock_text, count, day_text

_NEW, _FIRST, _FULL, _LAST = 0, 1, 2, 3
_NAMES = {_NEW: "Neumond", _FIRST: "erstes Viertel", _FULL: "Vollmond", _LAST: "letztes Viertel"}
SEASONS = ("Frühling", "Sommer", "Herbst", "Winter")


def _delta_t(year: float) -> float:
    """Seconds between dynamical and universal time, near enough for this century."""
    t = year - 2000
    return 62.92 + 0.32217 * t + 0.005589 * t * t


def _moment(jde: float) -> datetime:
    """A Julian ephemeris day as universal time."""
    at = datetime(2000, 1, 1, 12, tzinfo=timezone.utc) + timedelta(days=jde - 2451545.0)
    return at - timedelta(seconds=_delta_t(at.year + at.month / 12))


def _phase(k: float) -> datetime:
    """The instant of lunation k since January 2000: whole numbers are new moons, .25, .5 and .75 the other phases."""
    t = k / 1236.85
    jde = 2451550.09766 + 29.530588861 * k + 0.00015437 * t * t - 0.00000015 * t**3
    e = 1 - 0.002516 * t - 0.0000074 * t * t
    m = math.radians(2.5534 + 29.1053567 * k - 0.0000014 * t * t)
    mm = math.radians(201.5643 + 385.81693528 * k + 0.0107582 * t * t)
    f = math.radians(160.7108 + 390.67050284 * k - 0.0016118 * t * t)
    o = math.radians(124.7746 - 1.56375588 * k + 0.0020672 * t * t)
    sin, cos = math.sin, math.cos
    kind = round((k % 1) * 4) % 4
    if kind in (_NEW, _FULL):
        a, b, c, d = ((-0.40720, 0.17241, 0.01608, 0.01039) if kind == _NEW else (-0.40614, 0.17302, 0.01614, 0.01043))
        jde += (a * sin(mm) + b * e * sin(m) + c * sin(2 * mm) + d * sin(2 * f) + (0.00739 if kind == _NEW else 0.00734) * e * sin(mm - m)
                - 0.00515 * e * sin(mm + m) + 0.00209 * e * e * sin(2 * m) - 0.00111 * sin(mm - 2 * f) - 0.00057 * sin(mm + 2 * f)
                + 0.00056 * e * sin(2 * mm + m) - 0.00042 * sin(3 * mm) + 0.00042 * e * sin(m + 2 * f) + 0.00038 * e * sin(m - 2 * f)
                - 0.00024 * e * sin(2 * mm - m) - 0.00017 * sin(o))
    else:
        jde += (-0.62801 * sin(mm) + 0.17172 * e * sin(m) - 0.01183 * e * sin(mm + m) + 0.00862 * sin(2 * mm) + 0.00804 * sin(2 * f)
                + 0.00454 * e * sin(mm - m) + 0.00204 * e * e * sin(2 * m) - 0.00180 * sin(mm - 2 * f) - 0.00070 * sin(mm + 2 * f)
                - 0.00040 * sin(3 * mm) - 0.00034 * e * sin(2 * mm - m) + 0.00032 * e * sin(m + 2 * f) + 0.00032 * e * sin(m - 2 * f)
                - 0.00017 * sin(o))
        w = (0.00306 - 0.00038 * e * cos(m) + 0.00026 * cos(mm) - 0.00002 * cos(mm - m) + 0.00002 * cos(mm + m) + 0.00002 * cos(2 * f))
        jde += w if kind == _FIRST else -w
    for start, step, size in ((299.77, 0.107408, 325), (251.88, 0.016321, 165), (251.83, 26.651886, 164), (349.42, 36.412478, 126),
                              (84.66, 18.206239, 110), (141.74, 53.303771, 62), (207.14, 2.453732, 60), (154.84, 7.306860, 56)):
        jde += size * 1e-6 * sin(math.radians(start + step * k))
    return _moment(jde)


def phases(after: datetime, count_: int = 5) -> list[tuple[int, datetime]]:
    """The next phases behind a moment, in order."""
    k = math.floor((after.year + (after.timetuple().tm_yday - 1) / 365.25 - 2000) * 12.3685 * 4) / 4 - 1
    found = []
    while len(found) < count_:
        at = _phase(k)
        if at > after:
            found.append((round((k % 1) * 4) % 4, at))
        k += 0.25
    return found


def next_phase(kind: int, after: datetime) -> datetime:
    return next(at for what, at in phases(after, 5) if what == kind)


def moon_light(at: datetime) -> float:
    """The lit part of the disc, 0 to 1."""
    t = (at - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400 / 36525
    d = math.radians(297.8501921 + 445267.1114034 * t)
    m = math.radians(357.5291092 + 35999.0502909 * t)
    mm = math.radians(134.9633964 + 477198.8675055 * t)
    i = (180 - math.degrees(d) - 6.289 * math.sin(mm) + 2.100 * math.sin(m) - 1.274 * math.sin(2 * d - mm)
         - 0.658 * math.sin(2 * d) - 0.214 * math.sin(2 * mm) - 0.110 * math.sin(d))
    return (1 + math.cos(math.radians(i))) / 2


_SEASON_TERMS = (
    (485, 324.96, 1934.136), (203, 337.23, 32964.467), (199, 342.08, 20.186), (182, 27.85, 445267.112), (156, 73.14, 45036.886),
    (136, 171.52, 22518.443), (77, 222.54, 65928.934), (74, 296.72, 3034.906), (70, 243.58, 9037.513), (58, 119.81, 33718.147),
    (52, 297.17, 150.678), (50, 21.02, 2281.226), (45, 247.54, 29929.562), (44, 325.15, 31555.956), (29, 60.93, 4443.417),
    (18, 155.12, 67555.328), (17, 288.79, 4562.452), (16, 198.04, 62894.029), (14, 199.76, 31436.921), (12, 95.39, 14577.848),
    (12, 287.11, 31931.756), (12, 320.81, 34777.259), (9, 227.73, 1222.114), (8, 15.45, 16859.074))


def season_start(year: int, index: int) -> datetime:
    """Equinox or solstice: 0 spring, 1 summer, 2 autumn, 3 winter, on the northern half of the earth."""
    y = (year - 2000) / 1000
    a, b, c, d, e = ((2451623.80984, 365242.37404, 0.05169, -0.00411, -0.00057), (2451716.56767, 365241.62603, 0.00325, 0.00888, -0.00030),
                     (2451810.21715, 365242.01767, -0.11575, 0.00337, 0.00078), (2451900.05952, 365242.74049, -0.06223, -0.00823, 0.00032))[index]
    jde = a + b * y + c * y**2 + d * y**3 + e * y**4
    t = (jde - 2451545.0) / 36525
    w = math.radians(35999.373 * t - 2.47)
    shift = 1 + 0.0334 * math.cos(w) + 0.0007 * math.cos(2 * w)
    total = sum(size * math.cos(math.radians(start + step * t)) for size, start, step in _SEASON_TERMS)
    return _moment(jde + 0.00001 * total / shift)


# ------------------------------------------------------------------- sentences
_MOON_NOW = re.compile(
    r"(?:welche mondphase (?:haben wir|ist|gibt es)(?: heute)?|mondphase(?: heute)?|(?:wie steht|wie ist|wie voll ist) der mond(?: heute)?|"
    r"(?:nimmt der mond|ist der mond)(?: heute| noch)? (?:zu oder ab|ab oder zu|zu|ab|zunehmend|abnehmend|voll)|"
    r"(?:ist|haben wir)(?: heute| heute nacht)? (?P<sure>vollmond|neumond)(?: heute)?)")
_MOON_NEXT = re.compile(
    r"wann (?:ist|haben wir|gibt es|kommt)(?: wieder| das nächste mal| der nächste| den nächsten| nächster)* (?P<what>vollmond|neumond|halbmond)(?: wieder)?|"
    r"(?:nächster|der nächste) (?P<what2>vollmond|neumond)|wie lange (?:ist es |dauert es )?(?:noch )?bis zum (?:nächsten )?(?P<what3>vollmond|neumond)|"
    r"wie viele tage (?:sind es )?(?:noch )?bis zum (?:nächsten )?(?P<what4>vollmond|neumond)")
_DAYLIGHT = re.compile(
    r"wie lang(?:e)? (?:ist (?:der |heute der )?(?:lichte )?tag(?: heute)?|ist es (?:heute )?hell|scheint (?:heute )?(?:die )?sonne(?: heute)? (?:maximal|höchstens)|bleibt es (?:heute )?hell)|"
    r"wie viele stunden (?:tageslicht (?:haben wir|gibt es)|ist es)(?: heute)?(?: hell)?|tageslänge(?: heute)?")
_LEFT = re.compile(r"wie lange (?:ist|bleibt) es (?:heute )?noch hell(?: heute)?|wie lange haben wir (?:heute )?noch (?:tageslicht|licht draußen)")
_LONGER = re.compile(r"werden die tage(?: schon| wieder| nun)* (?P<way>länger|kürzer)|(?:ab wann|wann) werden die tage (?:wieder )?(?P<way2>länger|kürzer)")
_EXTREME = re.compile(r"wann ist (?:der |dieses jahr der |in diesem jahr der )?(?P<what>kürzeste|längste) (?:tag|nacht)(?: des jahres| im jahr)?|"
                      r"wann ist (?:die )?(?P<what2>sommersonnenwende|wintersonnenwende|sonnenwende)")
_SEASON = re.compile(
    r"wann (?:ist|beginnt|fängt|startet|kommt)(?: endlich| wieder| in diesem jahr| dieses jahr)? (?:der |kalendarisch der |astronomisch der )?(?:(?P<s>frühling|frühjahr|sommer|herbst|winter)|(?P<s2>frühlings|sommer|herbst|winter)anfang)"
    r"(?: an)?(?: (?P<year>20\d\d))?(?: kalendarisch| astronomisch| wieder)?|wann ist (?P<s3>frühlings|sommer|herbst|winter)anfang(?: (?P<year2>20\d\d))?")
_SEASON_NOW = re.compile(r"welche jahreszeit (?:haben wir|ist)(?: heute)?")
_SUN_OTHER = re.compile(rf"wann (?:geht (?P<d1>morgen|übermorgen|am (?:{DAY})) die sonne (?P<way1>auf|unter)|geht die sonne (?P<d2>morgen|übermorgen|am (?:{DAY})) (?P<way2>auf|unter)|"
                        rf"(?:ist|haben wir) (?P<d3>morgen|übermorgen|am (?:{DAY})) sonnen(?P<way3>aufgang|untergang))")


def _local(at: datetime, tz: tzinfo) -> datetime:
    """The nearest full minute on the clock of the house."""
    return (at + timedelta(seconds=30)).replace(second=0, microsecond=0).astimezone(tz)


def _hours(seconds: float) -> str:
    minutes = round(seconds / 60)
    parts = [count(minutes // 60, "eine Stunde", "Stunden")] if minutes >= 60 else []
    if minutes % 60 or not parts:
        parts.append(count(minutes % 60, "eine Minute", "Minuten"))
    return " und ".join(parts)


def _ahead(day: date, today: date) -> str:
    days = (day - today).days
    return {0: "heute", 1: "morgen", 2: "übermorgen"}.get(days, f"am {DAYS[day.weekday()]}, dem {day_text(day, year=day.year != today.year)}, in {days} Tagen")


def answer(text: str, now: datetime, place: tuple[float | None, float | None]) -> str | None:
    today, tz = now.date(), now.tzinfo
    if match := _MOON_NOW.fullmatch(text):
        return _moon_now(now, match["sure"])
    if match := _MOON_NEXT.fullmatch(text):
        what = next(filter(None, match.groups()))
        if what == "halbmond":
            kind, at = next((k, a) for k, a in phases(now) if k in (_FIRST, _LAST))
            return f"Der nächste Halbmond ist {_ahead(at.astimezone(tz).date(), today)}, {'zunehmend' if kind == _FIRST else 'abnehmend'}."
        at = _local(next_phase(_FULL if what == "vollmond" else _NEW, now), tz)
        return f"Der nächste {what.capitalize()} ist {_ahead(at.date(), today)}, um {clock_text(at)}."
    if _SEASON_NOW.fullmatch(text):
        starts = [season_start(now.year, i) for i in range(4)]
        index = sum(now >= s for s in starts) - 1
        nxt = season_start(now.year + 1, 0) if index == 3 else starts[index + 1]
        return f"Es ist {SEASONS[index]}. {SEASONS[(index + 1) % 4]} wird es {_ahead(nxt.astimezone(tz).date(), today)}."
    if match := _SEASON.fullmatch(text):
        said = match["s"] or match["s2"] or match["s3"]
        index = {"frühling": 0, "frühjahr": 0, "frühlings": 0, "sommer": 1, "herbst": 2, "winter": 3}[said]
        year = match["year"] or match["year2"]
        at = season_start(int(year or now.year), index)
        if not year and at.astimezone(tz).date() < today:
            at = season_start(now.year + 1, index)
        at = _local(at, tz)
        return (f"Astronomisch beginnt der {SEASONS[index]} am {day_text(at.date())} um {clock_text(at)}, "
                f"für die Wetterdienste schon am ersten {('März', 'Juni', 'September', 'Dezember')[index]}.")
    if match := _EXTREME.fullmatch(text):
        what = match["what"] or match["what2"]
        night = text.find("nacht") >= 0
        short = (what == "kürzeste") != night if match["what"] else what == "wintersonnenwende"
        if what == "sonnenwende":
            at = min(a for y in (now.year, now.year + 1) for i in (1, 3) if (a := season_start(y, i)).astimezone(tz).date() >= today)
            short = at.month == 12
        else:
            at = next(a for y in (now.year, now.year + 1) if (a := season_start(y, 3 if short else 1)).astimezone(tz).date() >= today)
        day = at.astimezone(tz).date()
        name = "Der kürzeste Tag des Jahres" if short else "Der längste Tag des Jahres"
        length = _length(day, place, tz)
        return f"{name} ist {_ahead(day, today)}." + (f" Dann ist es {_hours(length)} hell." if length else "")
    # ---------------------------------------------- needs the place of the house
    if match := _SUN_OTHER.fullmatch(text):
        if None in place:
            return None
        said, way = next((match[f"d{i}"], match[f"way{i}"]) for i in "123" if match[f"d{i}"])
        names = [d.lower() for d in DAYS]
        ahead = {"morgen": 1, "übermorgen": 2}.get(said)
        if ahead is None:
            ahead = (names.index("samstag" if said.endswith("sonnabend") else said.split()[-1]) - today.weekday()) % 7 or 7
        up = way.startswith("auf")
        at = sun_times(place[0], place[1], today + timedelta(days=ahead), tz)[0 if up else 1]
        lead = said if ahead < 3 and not said.startswith("am") else f"am {DAYS[(today.weekday() + ahead) % 7]}"
        return None if at is None else f"Die Sonne geht {lead} um {clock_text(at)} {'auf' if up else 'unter'}."
    if _LEFT.fullmatch(text):
        rise, sets = sun_times(place[0], place[1], today, tz) if None not in place else (None, None)
        if not rise or not sets:
            return None
        if now < rise or now >= sets:
            return f"Die Sonne ist {'noch gar nicht auf' if now < rise else f'schon um {clock_text(sets)} unter'}gegangen."
        return f"Noch {_hours((sets - now).total_seconds())}, bis die Sonne um {clock_text(sets)} untergeht. Danach dämmert es etwa eine halbe Stunde."
    if _DAYLIGHT.fullmatch(text):
        length, before = _length(today, place, tz), _length(today - timedelta(days=1), place, tz)
        if not length or not before:
            return None
        change = round((length - before) / 60)
        trend = "ungefähr so viel wie gestern" if not change else f"{count(abs(change), 'eine Minute', 'Minuten')} {'mehr' if change > 0 else 'weniger'} als gestern"
        return f"Heute sind es {_hours(length)} Tageslicht, {trend}."
    if match := _LONGER.fullmatch(text):
        starts = sorted(season_start(y, i) for y in (now.year - 1, now.year, now.year + 1) for i in (1, 3))
        nxt = next(a for a in starts if a > now)
        growing = nxt.month == 6
        word, other = ("länger", "kürzer") if growing else ("kürzer", "länger")
        asked = match["way"] or match["way2"]
        turn = f"{'Kürzer' if growing else 'Länger'} werden sie wieder nach dem {day_text(nxt.astimezone(tz).date(), year=False)}."
        if match["way2"] and asked == word:
            return f"Das tun sie schon. Die Tage werden gerade {word}."
        if match["way2"]:
            return turn
        return f"Ja, die Tage werden gerade {word}." if asked == word else f"Nein, noch werden sie {word}. {turn}" if other == asked else None
    return None


def _length(day: date, place: tuple[float | None, float | None], tz: tzinfo) -> float | None:
    if None in place:
        return None
    rise, sets = sun_times(place[0], place[1], day, tz)
    return (sets - rise).total_seconds() if rise and sets else None


def _moon_now(now: datetime, sure: str | None) -> str:
    tz, today = now.tzinfo, now.date()
    near = [(kind, _local(at, tz)) for kind, at in phases(now - timedelta(days=2), 3)]
    exact = next(((kind, at) for kind, at in near if at.date() == today), None)
    if sure:
        kind = _FULL if sure == "vollmond" else _NEW
        if exact and exact[0] == kind:
            return f"Ja, heute um {clock_text(exact[1])} ist {_NAMES[kind]}."
        return f"Nein. Der nächste {_NAMES[kind]} ist {_ahead(next_phase(kind, now).astimezone(tz).date(), today)}."
    if exact:
        lead = {_NEW: "Heute ist Neumond", _FULL: "Heute ist Vollmond", _FIRST: "Heute ist zunehmender Halbmond", _LAST: "Heute ist abnehmender Halbmond"}[exact[0]]
        return f"{lead}, genau um {clock_text(exact[1])}."
    kind, _ = phases(now, 1)[0]
    growing = kind in (_FIRST, _FULL)
    target = _FULL if growing else _NEW
    lit = min(99, max(1, round(moon_light(now) * 100)))
    return (f"Der Mond nimmt {'zu' if growing else 'ab'} und ist zu {lit} Prozent beleuchtet. "
            f"{_NAMES[target]} ist {_ahead(next_phase(target, now).astimezone(tz).date(), today)}.")
