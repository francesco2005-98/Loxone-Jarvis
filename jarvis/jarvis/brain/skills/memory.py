"""Reading back what the household asked to remember: birthdays, places of things, numbers, dates of its own.

The notes themselves are written by household.py. A question that fits no note, or more than one, is left to Gemini.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from ...agenda import MONTHS
from .days import find_day, on_day
from .words import MONTH, count, day_text, joined, normal, upper

_DATE = rf"(?P<d>\d{{1,2}})\. (?P<m>{MONTH})(?: (?P<y>\d{{4}}))?"
_WHO = r"(?P<name>[a-zäöüß][a-zäöüß .-]{0,40}?)"
_BIRTHDAY = tuple(re.compile(p) for p in (
    rf"(?:dass )?{_WHO} (?:hat|habe|feiert) (?:am |immer am )?{_DATE} (?:ihren |seinen |meinen )?geburtstag",
    rf"dass {_WHO} (?:am )?{_DATE} geburtstag (?:hat|habe|feiert)",
    rf"(?:dass )?{_WHO} geburtstag (?:ist )?(?:am |der )?{_DATE}(?: ist)?",
    rf"(?:dass )?(?:der )?geburtstag von {_WHO} (?:ist )?(?:am |der )?{_DATE}(?: ist)?",
    rf"(?:dass )?{_WHO} (?:ist|wurde|bin) (?:am )?{_DATE} geboren",
    rf"dass {_WHO} (?:am )?{_DATE} geboren (?:ist|wurde|bin)",
))
_Q_WHEN = re.compile(rf"wann (?:hat|habe|feiert) {_WHO}(?: noch)?(?: wieder)? geburtstag|wann (?:ist|war) (?:der )?geburtstag von {_WHO.replace('name', 'name2')}|wann (?:ist|war) {_WHO.replace('name', 'name3')} geburtstag|wann (?:wurde|ist|bin) {_WHO.replace('name', 'name4')} geboren")
_Q_AGE = re.compile(rf"wie alt (?:ist|wird|bin|werde) {_WHO}(?: (?:jetzt|heute|dieses jahr|bald|am geburtstag))?")
_Q_UNTIL = re.compile(rf"(?:wie viele tage|wie lange)(?: sind es| ist es| dauert es)?(?: noch)? bis (?:zu |zum )?(?:geburtstag von {_WHO}|{_WHO.replace('name', 'name2')} geburtstag)")
_Q_WHO = re.compile(rf"(?:wer|wessen) (?:hat|ist|feiert)(?: als)?(?: der)? ?(?P<when>nächstes|nächste|heute|morgen|übermorgen|diese woche|nächste woche|diesen monat|nächsten monat|im (?P<m>{MONTH})|bald)?(?: als nächstes)? ?geburtstag(?: (?P<when2>heute|morgen|diese woche|diesen monat|als nächstes))?|"
                    rf"(?:welche|was für) geburtstage (?:stehen|kommen|sind|gibt es)(?: (?P<when3>diese woche|diesen monat|nächsten monat|im (?P<m2>{MONTH})|demnächst|bald|als nächstes))?(?: an)?|(?:wann ist der |der |welcher ist der )?nächste geburtstag")
_VERB = r"(?:liegt|liegen|ist|sind|steht|stehen|hängt|hängen|befindet sich|befinden sich|steckt|stecken|parkt)"
_PLACE = re.compile(r"\b(?:in|im|ins|auf|unter|unterm|neben|bei|beim|hinter|hinterm|über|am|an|zwischen|vor)\b")
_Q_WHERE = re.compile(rf"wo {_VERB} (?:(?:noch|nochmal|noch mal|denn|gleich) )*(?P<what>.+?)(?: (?:noch|nochmal))?|wo (?:habe ich|haben wir|hab ich|hatte ich) (?P<what2>.+?) (?:hingelegt|hingetan|hingestellt|abgelegt|versteckt|geparkt|abgestellt|gelassen|aufgehoben|verstaut)")
_Q_VALUE = re.compile(r"(?:wie|was) (?:ist|sind|lautet|lauten|war) (?:(?:noch|nochmal|noch mal|gleich) )*(?P<what>(?:der|die|das|mein|meine|unser|unsere) .+)")
_Q_EVENT = re.compile(r"(?:wie viele tage|wie lange)(?: sind es| ist es| dauert es)?(?: noch)? bis (?:zum |zur |zu |zu unserem |zu unserer |zu meinem |zu meiner )?(?P<what>[a-zäöüß -]{3,40})|wann (?:ist|sind|beginnt|beginnen|haben wir|habe ich|war|fängt|geht)(?: noch| nochmal)* (?:der |die |das |den |mein |meine |meinen |unser |unsere |unseren )?(?P<what2>[a-zäöüß -]{3,40}?)(?: an| los)?")
_ARTICLE = re.compile(r"^(?:der|die|das|den|dem|ein|eine|einen|mein|meine|meinen|unser|unsere|unseren|ihr|ihre|eigentlich) ")
_WEAK = {"noch", "denn", "eigentlich", "alles", "jetzt", "heute", "morgen", "nächste", "nächsten", "geburtstag", "der", "die", "das", "und", "von", "für", "ich", "wir"}


def _stem(word: str) -> str:
    return re.sub(r"(?:en|es|er|e|n|s)$", "", word) if len(word) > 4 else word


def _own(name: str) -> str:
    """ "mein vater" as Jarvis says it: "Ihr Vater"."""
    return re.sub(r"^(mein|unser)(e[rnms]?)?\b", lambda m: f"Ihr{m[2] or ''}", name, flags=re.I)


def _named(name: str, capitals: dict[str, str]) -> str:
    return " ".join(capitals.get(w, upper(w)) if w not in ("mein", "meine", "unser", "unsere", "und", "von", "die", "der") else w for w in name.split())


def _capitals(line: str) -> dict[str, str]:
    return {w.lower(): w for w in re.findall(r"[\wäöüßÄÖÜ-]+", line) if w[:1].isupper()}


def birthdays(lines: list[str]) -> list[tuple[str, int, int, int | None]]:
    """(name, day, month, year) of every note that is about a birthday."""
    found = []
    for line in lines:
        text = normal(line)
        match = next((m for p in _BIRTHDAY if (m := p.fullmatch(text))), None)
        if not match:
            continue
        name = match["name"].strip()
        if "geburtstag" in (match.re.pattern.split("(?P<d>")[0]) and re.search(r"\S(?:s|')$", name) and "geburtstag von" not in text and not name.startswith("mein geb"):
            name = re.sub(r"'?s$", "", name)  # "Annas Geburtstag"
        if name in ("mein", "ich"):
            name = "ich"
        month = [m.lower() for m in MONTHS].index({"jänner": "januar", "feber": "februar"}.get(match["m"], match["m"])) + 1
        day, year = int(match["d"]), int(match["y"]) if match["y"] else None
        if 1 <= day <= (29 if month == 2 else calendar.monthrange(2023, month)[1]):
            found.append((_named(name, _capitals(line)) if name != "ich" else "ich", day, month, year))
    return list(dict.fromkeys(found))


def _next(day: int, month: int, today: date) -> date:
    for year in (today.year, today.year + 1):
        try:
            at = date(year, month, day)
        except ValueError:
            at = date(year, 3, 1)  # 29 February in a common year.
        if at >= today:
            return at
    return date(today.year + 1, month, min(day, 28))


def _same(asked: str, name: str) -> bool:
    asked, name = asked.casefold().strip(), name.casefold()
    return asked == name or (asked.endswith("s") and asked[:-1] == name) or (name.startswith("mein") and asked == name.split(" ", 1)[-1]) or _ARTICLE.sub("", asked) == _ARTICLE.sub("", name)


def _in_days(day: date, today: date) -> str:
    days = (day - today).days
    return {0: "heute", 1: "morgen", 2: "übermorgen"}.get(days, f"in {days} Tagen")


def birthday_today(lines: list[str], today: date) -> str | None:
    """ "Heute hat Anna Geburtstag.", for the good morning."""
    names = [_own(name) for name, day, month, _ in birthdays(lines) if _next(day, month, today) == today and name != "ich"]
    if any(name == "ich" and _next(day, month, today) == today for name, day, month, _ in birthdays(lines)):
        return "Und meinen herzlichen Glückwunsch zum Geburtstag."
    return f"Heute {'hat' if len(names) == 1 else 'haben'} {joined(names)} Geburtstag." if names else None


def answer(text: str, lines: list[str], today: date) -> str | None:
    if not lines:
        return None
    return _birthday(text, birthdays(lines), today) or _where(text, lines) or _value(text, lines) or _event(text, lines, today)


def _birthday(text: str, known: list[tuple[str, int, int, int | None]], today: date) -> str | None:
    if not known:
        return None
    match = _Q_WHEN.fullmatch(text) or _Q_UNTIL.fullmatch(text)
    if match:
        asked = next(v for k, v in match.groupdict().items() if k.startswith("name") and v)
        if asked in ("mein", "meinen"):
            asked = "ich"
        hits = [row for row in known if _same(asked, row[0])]
        if len(hits) != 1:
            return None
        name, day, month, year = hits[0]
        at = _next(day, month, today)
        said = day_text(date(2024, month, day), year=False)
        lead = "Sie haben" if name == "ich" else f"{_own(name)} hat"
        turns = f" und wird {at.year - year}" if year and name != "ich" else f" und werden {at.year - year}" if year else ""
        return f"{lead} am {said} Geburtstag{turns}. Das ist {_in_days(at, today)}."
    if match := _Q_AGE.fullmatch(text):
        hits = [row for row in known if _same(match["name"], row[0])]
        if len(hits) != 1 or hits[0][3] is None:
            return None
        name, day, month, year = hits[0]
        at = _next(day, month, today)
        turning = at.year - year
        who = "Sie sind" if name == "ich" else f"{_own(name)} ist"
        if at == today:
            return f"{who} heute {turning} geworden."
        return f"{who} {turning - 1} und {'werden' if name == 'ich' else 'wird'} am {day_text(at, year=False)} {turning}." if turning > 0 else None
    match = _Q_WHO.fullmatch(text)
    if not match:
        return None
    rows = sorted((_next(day, month, today), name, year) for name, day, month, year in known)
    when = match["when"] or match["when2"] or match["when3"] or ""
    month_said = match["m"] or match["m2"]
    if month_said:
        rows = [r for r in rows if MONTHS[r[0].month - 1].lower() == month_said]
    elif when in ("heute", "morgen", "übermorgen"):
        goal = today + timedelta(days={"heute": 0, "morgen": 1, "übermorgen": 2}[when])
        rows = [r for r in rows if r[0] == goal]
        if not rows:
            return f"{upper(when)} hat nach meinen Notizen niemand Geburtstag."
        return f"{upper(when)} {'hat' if len(rows) == 1 and rows[0][1] != 'ich' else 'haben'} {joined([_who(r) for r in rows])} Geburtstag."
    elif "woche" in when:
        start = today if when == "diese woche" else today + timedelta(days=7 - today.weekday())
        end = today + timedelta(days=6 - today.weekday()) if when == "diese woche" else start + timedelta(days=6)
        rows = [r for r in rows if start <= r[0] <= end]
    elif "monat" in when:
        month = today.month if when == "diesen monat" else today.month % 12 + 1
        rows = [r for r in rows if r[0].month == month]
    elif when in ("nächstes", "nächste", "als nächstes") or "nächste geburtstag" in text:
        rows = [r for r in rows if r[0] == rows[0][0]]
        at = rows[0][0]
        verb = "hat" if len(rows) == 1 and rows[0][1] != "ich" else "haben"
        name, year = rows[0][1:]
        turns = f" {_own(name)} wird {at.year - year}." if len(rows) == 1 and year and name != "ich" else ""
        when = _in_days(at, today) + (f", {on_day(at, today)}" if (at - today).days > 2 else "")
        return f"Als Nächstes {verb} {joined([_who(r) for r in rows])} Geburtstag, {when}.{turns}"
    if not rows:
        return "In dieser Zeit steht nach meinen Notizen kein Geburtstag an."
    return f"{'Es haben' if len(rows) > 1 else 'Nach meinen Notizen hat'} {joined([f'{_who(r)} am {day_text(r[0], year=False)}' for r in rows[:6]])} Geburtstag."


def _who(row: tuple[date, str, int | None]) -> str:
    return "Sie" if row[1] == "ich" else _own(row[1])


def _clause(line: str) -> str:
    """A note as a sentence of Jarvis: "Dass X ..." is one he was told."""
    line = line.strip().rstrip(".")
    if line.lower().startswith("dass "):
        return f"Sie haben mir gesagt, {line[0].lower()}{line[1:]}."
    if re.match(r"(?:ich|wir|mein\w*|unser\w*)\b", line, re.I):
        line = _own(line)
        return f"Ihre Notiz lautet: {line}." if re.match(r"(?:ich|wir)\b", line, re.I) else f"{upper(line)}."
    return f"{upper(line)}."


def _words(what: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-zäöüß0-9-]+", _ARTICLE.sub("", what.strip())) if w not in _WEAK]


def _where(text: str, lines: list[str]) -> str | None:
    match = _Q_WHERE.fullmatch(text)
    if not match:
        return None
    wanted = _words(match["what"] or match["what2"])
    if not wanted or len(wanted) > 4:
        return None
    hits = []
    for line in lines:
        said = normal(line)
        found = _PLACE.search(said)
        if not found or not re.search(rf"\b(?:{_VERB[3:-1]}|geparkt|gelegt|hingelegt|abgestellt|versteckt|gestellt|verstaut|gehängt)\b", said):
            continue
        # The thing stands in front of the place: "Der Schlüssel liegt in der Kommode" says nothing about where the chest is.
        before = [_stem(w) for w in re.findall(r"[a-zäöüß0-9-]+", said[:found.start()])]
        if all(w in before for w in wanted):
            hits.append(line)
    return _clause(hits[0]) if len(hits) == 1 else None


def _value(text: str, lines: list[str]) -> str | None:
    match = _Q_VALUE.fullmatch(text)
    if not match:
        return None
    subject = match["what"]
    hits = []
    for line in lines:
        found = re.fullmatch(rf"(?i)(?P<s>{re.escape(subject)}) (?P<v>ist|sind|lautet|lauten) (?P<r>.+)", re.sub(r"\s+", " ", line.strip().rstrip(".")))
        if found:
            hits.append(found)
    if len(hits) != 1:
        return None
    found = hits[0]
    value = re.sub(r"\d[\d /-]{3,}\d|\d{5,}", lambda m: ", ".join(re.findall(r"\d", m[0])), found["r"])
    return f"{upper(_own(found['s']))} {found['v']} {value}."


def _event(text: str, lines: list[str], today: date) -> str | None:
    match = _Q_EVENT.fullmatch(text)
    if not match:
        return None
    wanted = _words(match["what"] or match["what2"])
    if not wanted or len(wanted) > 3:
        return None
    hits = []
    for line in lines:
        said = normal(line)
        when = re.search(rf"\b{_DATE}", said)
        if when and "geburtstag" not in said and " geboren" not in said and all(w in [_stem(x) for x in re.findall(r"[a-zäöüß0-9-]+", said)] for w in wanted):
            hits.append((line, when.groupdict()))
    if len(hits) != 1:
        return None
    line, groups = hits[0]
    found = find_day(groups | {k: None for k in ("rel", "wday", "which", "feast", "fy", "fr")}, today)
    if found is None:
        return None
    days = (found.day - today).days
    if days < 0:
        return f"Das war {on_day(found.day, today)}."
    if days == 0:
        return "Das ist heute."
    return f"Noch {count(days, 'einen Tag', 'Tage')}, {on_day(found.day, today)}."
