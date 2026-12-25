"""Conversions: length, area, volume, weight, speed, temperature, time, energy, and what is in the kitchen drawer.

No currencies: their rates change every day and nothing in this house knows them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from .calc import money
from .words import NUM, count, joined, number, rounded, shorten, upper, value_of


@dataclass(frozen=True)
class Unit:
    kind: str
    size: Fraction
    one: str  # "eine Meile"
    more: str  # "Meilen"


def _u(kind: str, size, one: str, more: str, *spoken: str) -> dict[str, Unit]:
    unit = Unit(kind, Fraction(size), one, more)
    return dict.fromkeys(spoken, unit)


UNITS: dict[str, Unit] = {
    # length in metres
    **_u("length", "0.001", "ein Millimeter", "Millimeter", "millimeter", "millimetern", "mm"),
    **_u("length", "0.01", "ein Zentimeter", "Zentimeter", "zentimeter", "zentimetern", "cm"),
    **_u("length", "0.1", "ein Dezimeter", "Dezimeter", "dezimeter", "dezimetern", "dm"),
    **_u("length", 1, "ein Meter", "Meter", "meter", "metern", "m"),
    **_u("length", 1000, "ein Kilometer", "Kilometer", "kilometer", "kilometern", "km"),
    **_u("length", "0.0254", "ein Zoll", "Zoll", "zoll", "inch", "inches"),
    **_u("length", "0.3048", "ein Fuß", "Fuß", "fuß", "feet"),
    **_u("length", "0.9144", "ein Yard", "Yards", "yard", "yards"),
    **_u("length", "1609.344", "eine Meile", "Meilen", "meile", "meilen"),
    **_u("length", 1852, "eine Seemeile", "Seemeilen", "seemeile", "seemeilen"),
    # area in square metres
    **_u("area", "0.0001", "ein Quadratzentimeter", "Quadratzentimeter", "quadratzentimeter", "quadratzentimetern"),
    **_u("area", 1, "ein Quadratmeter", "Quadratmeter", "quadratmeter", "quadratmetern", "qm"),
    **_u("area", 100, "ein Ar", "Ar", "ar"),
    **_u("area", 10000, "ein Hektar", "Hektar", "hektar"),
    **_u("area", 10**6, "ein Quadratkilometer", "Quadratkilometer", "quadratkilometer", "quadratkilometern"),
    **_u("area", 7140, "ein Fußballfeld", "Fußballfelder", "fußballfeld", "fußballfelder", "fußballfeldern"),
    # volume in litres
    **_u("volume", "0.001", "ein Milliliter", "Milliliter", "milliliter", "millilitern", "ml", "kubikzentimeter", "kubikzentimetern"),
    **_u("volume", "0.01", "ein Zentiliter", "Zentiliter", "zentiliter", "zentilitern", "cl"),
    **_u("volume", "0.1", "ein Deziliter", "Deziliter", "deziliter", "dezilitern", "dl"),
    **_u("volume", 1, "ein Liter", "Liter", "liter", "litern", "l"),
    **_u("volume", 100, "ein Hektoliter", "Hektoliter", "hektoliter", "hektolitern"),
    **_u("volume", 1000, "ein Kubikmeter", "Kubikmeter", "kubikmeter", "kubikmetern"),
    **_u("volume", "0.25", "eine Tasse", "Tassen", "tasse", "tassen", "becher", "bechern"),
    **_u("volume", "0.015", "ein Esslöffel", "Esslöffel", "esslöffel", "esslöffeln", "el"),
    **_u("volume", "0.005", "ein Teelöffel", "Teelöffel", "teelöffel", "teelöffeln", "tl"),
    **_u("volume", "0.02", "ein Schnapsglas", "Schnapsgläser", "schnapsglas", "schnapsgläser", "schnapsgläsern"),
    **_u("volume", "3.785411784", "eine Gallone", "Gallonen", "gallone", "gallonen"),
    # weight in grams
    **_u("weight", "0.001", "ein Milligramm", "Milligramm", "milligramm", "mg"),
    **_u("weight", 1, "ein Gramm", "Gramm", "gramm", "g"),
    **_u("weight", 1000, "ein Kilo", "Kilo", "kilogramm", "kilo", "kg"),
    **_u("weight", 500, "ein Pfund", "Pfund", "pfund"),
    **_u("weight", 50000, "ein Zentner", "Zentner", "zentner"),
    **_u("weight", 10**6, "eine Tonne", "Tonnen", "tonne", "tonnen"),
    **_u("weight", "28.349523125", "eine Unze", "Unzen", "unze", "unzen"),
    # speed in metres per second
    **_u("speed", Fraction(5, 18), "ein Kilometer pro Stunde", "Kilometer pro Stunde", "kilometer pro stunde", "kilometern pro stunde", "km pro stunde", "stundenkilometer", "stundenkilometern", "kmh"),
    **_u("speed", 1, "ein Meter pro Sekunde", "Meter pro Sekunde", "meter pro sekunde", "metern pro sekunde"),
    **_u("speed", "0.44704", "eine Meile pro Stunde", "Meilen pro Stunde", "meilen pro stunde", "meile pro stunde"),
    **_u("speed", Fraction(1852, 3600), "ein Knoten", "Knoten", "knoten"),
    # time in seconds
    **_u("time", 1, "eine Sekunde", "Sekunden", "sekunde", "sekunden"),
    **_u("time", 60, "eine Minute", "Minuten", "minute", "minuten"),
    **_u("time", 3600, "eine Stunde", "Stunden", "stunde", "stunden"),
    **_u("time", 86400, "ein Tag", "Tage", "tag", "tage", "tagen"),
    **_u("time", 604800, "eine Woche", "Wochen", "woche", "wochen"),
    # energy in joules
    **_u("energy", 1, "ein Joule", "Joule", "joule"),
    **_u("energy", 1000, "ein Kilojoule", "Kilojoule", "kilojoule"),
    **_u("energy", 4184, "eine Kilokalorie", "Kilokalorien", "kilokalorie", "kilokalorien", "kalorien", "kalorie"),
    **_u("energy", 3600, "eine Wattstunde", "Wattstunden", "wattstunde", "wattstunden"),
    **_u("energy", 3600000, "eine Kilowattstunde", "Kilowattstunden", "kilowattstunde", "kilowattstunden", "kwh"),
    # power in watts
    **_u("power", 1, "ein Watt", "Watt", "watt"),
    **_u("power", 1000, "ein Kilowatt", "Kilowatt", "kilowatt", "kw"),
    **_u("power", "735.49875", "ein PS", "PS", "ps", "pferdestärken", "pferdestärke"),
    # data in bytes
    **_u("data", 10**6, "ein Megabyte", "Megabyte", "megabyte"),
    **_u("data", 10**9, "ein Gigabyte", "Gigabyte", "gigabyte"),
    **_u("data", 10**12, "ein Terabyte", "Terabyte", "terabyte"),
}
_KITCHEN = {UNITS["tasse"], UNITS["esslöffel"], UNITS["teelöffel"]}
# Grams in one litre of the loose food, as kitchen tables give them. Flour packs tighter, so everything is "etwa".
_DENSITY = {
    "mehl": 600, "weizenmehl": 600, "zucker": 850, "puderzucker": 560, "butter": 950, "milch": 1030, "wasser": 1000, "öl": 920, "olivenöl": 920,
    "honig": 1400, "reis": 850, "haferflocken": 400, "salz": 1200, "sahne": 1000, "kakao": 500, "grieß": 700, "speisestärke": 600,
}
_SPOKEN = "|".join(sorted(map(re.escape, UNITS), key=len, reverse=True))
_FOOD = "|".join(sorted(_DENSITY, key=len, reverse=True))
_SCALES = {"celsius": "Grad Celsius", "grad celsius": "Grad Celsius", "fahrenheit": "Grad Fahrenheit", "grad fahrenheit": "Grad Fahrenheit", "kelvin": "Kelvin"}
_FROM = rf"(?P<n>{NUM})(?P<gap> )(?P<a>{_SPOKEN})"
_TO = rf"(?P<b>{_SPOKEN})"
_IS = r"(?:sind|ist|wären|macht|machen|ergibt|ergeben|entsprechen|entspricht|haben|hat|passen in|passt in|gehen in|stecken in)"
_ASKED = r"(?:(?:wie ?viel|was|wie viele) (?:sind|ist|wären|macht|machen|ergibt|entsprechen|entspricht) )"
_FORMS = tuple(re.compile(pattern) for pattern in (
    rf"wie ?viele? {_TO}(?: (?P<food>{_FOOD}))? {_IS}(?: es)?(?: in)? {_FROM}",
    rf"wie ?viele? {_TO} (?:hat|haben|passen in|passt in|gehen in|stecken in|sind in|sind) (?:der |die |das )?{_FROM}",
    rf"{_ASKED}?{_FROM}(?: (?P<food>{_FOOD}))? (?:in|auf|nach|zu) {_TO}",
    rf"{_FROM}(?: (?P<food>{_FOOD}))? {_IS} wie ?viele? {_TO}",
    rf"(?:rechne|wandle?|konvertiere?) (?:mir )?{_FROM}(?: (?P<food>{_FOOD}))? (?:in|auf|nach|zu) {_TO}(?: um| umrechnen| umwandeln)?",
    rf"wie ?viele? {_TO}(?: (?P<food>{_FOOD}))? (?:wiegen|wiegt|sind|ist|hat|haben) {_FROM}(?: (?P<food2>{_FOOD}))?",
))
_WEIGH = re.compile(rf"(?:wie ?viel|was) (?:wiegen|wiegt) {_FROM} (?P<food>{_FOOD})")
_HEAT = tuple(re.compile(pattern) for pattern in (
    rf"{_ASKED}?(?P<n>(?:minus )?{NUM}) (?P<a>grad celsius|grad fahrenheit|grad|fahrenheit|celsius|kelvin) (?:in|nach|auf) (?P<b>grad celsius|grad fahrenheit|celsius|fahrenheit|kelvin)",
    rf"wie ?viele? (?P<b>grad celsius|grad fahrenheit|celsius|fahrenheit|kelvin|grad) (?:sind|ist) (?P<n>(?:minus )?{NUM}) (?P<a>grad celsius|grad fahrenheit|fahrenheit|celsius|kelvin|grad)",
    rf"(?:rechne|wandle?) (?P<n>(?:minus )?{NUM}) (?P<a>grad celsius|grad fahrenheit|grad|fahrenheit|celsius|kelvin) (?:in|nach) (?P<b>grad celsius|grad fahrenheit|celsius|fahrenheit|kelvin)(?: um)?",
))
_PRICE = r"(?P<price>\d+(?:\.\d+)?)(?P<coin> cent| euro)(?P<rest> \d\d?)?(?: (?:pro|je|die|für eine) (?:kilowattstunde|kwh))?"
_COST = (
    re.compile(rf"was (?:kosten|kostet) (?P<kwh>{NUM}) (?:kilowattstunden?|kwh)(?: strom)? (?:bei|zu|für|mit) (?:einem (?:strompreis|preis) von )?{_PRICE}"),
    re.compile(rf"was (?:kosten|kostet)(?: es)?(?: wenn)?(?: ein gerät mit)? (?P<watt>{NUM}) (?P<unit>watt|kilowatt)(?: (?:für|in))? (?P<h>{NUM}) (?:stunden?)(?: lang)?(?: läuft| laufen)? (?:bei|zu|für|mit) (?:einem (?:strompreis|preis) von )?{_PRICE}"),
)
_USED = re.compile(rf"wie ?viele? (?:kilowattstunden?|kwh|strom) (?:verbrauchen|verbraucht|sind|braucht|brauchen) (?:ein gerät mit )?(?P<watt>{NUM}) (?P<unit>watt|kilowatt) (?:in|für|über) (?P<h>{NUM}) (?P<time>stunden?|tage?n?)")
_YEAR = re.compile(r"wie ?viele? (?P<b>tage|wochen|stunden|minuten|sekunden|monate) (?:hat|haben|sind|sind in) ein(?:em)? (?P<leap>schalt)?jahr")


def _amount(value: Fraction, unit: Unit) -> str:
    said, cut = shorten(value)
    if said == 1:
        return f"{'rund ' if cut else ''}{unit.one}"
    return f"{'rund ' if cut else ''}{number(said)} {unit.more}"


def _span(seconds: Fraction, unit: Unit) -> str | None:
    """200 minutes in hours are "3 Stunden und 20 Minuten", not 3,33."""
    if unit.size not in (60, 3600, 86400, 604800) or seconds.denominator != 1:
        return None
    left, parts = int(seconds), []
    for size, one, more in ((604800, "eine Woche", "Wochen"), (86400, "ein Tag", "Tage"), (3600, "eine Stunde", "Stunden"), (60, "eine Minute", "Minuten"), (1, "eine Sekunde", "Sekunden")):
        if size > unit.size:
            continue
        many, left = divmod(left, size)
        if many:
            parts.append(count(many, one, more))
    return joined(parts) if 1 < len(parts) <= 3 else None


# "0,5 Stunden" is what a computer says.
_SPOKEN_HOURS = {"0,25": "eine Viertelstunde", "0,5": "eine halbe Stunde", "0,75": "eine Dreiviertelstunde", "1,5": "anderthalb Stunden"}
_HOURS = re.compile(r"\b(0,25|0,5|0,75|1,5) Stunden\b")


def answer(text: str) -> str | None:
    for part in (_year, _costs, _temperature, _weigh, _convert):
        if (reply := part(text)) is not None:
            return upper(_HOURS.sub(lambda m: _SPOKEN_HOURS[m[1]], reply))
    return None


def _convert(text: str) -> str | None:
    for form in _FORMS:
        if match := form.fullmatch(text):
            break
    else:
        return None
    groups = match.groupdict()
    value, a, b = value_of(match["n"]), UNITS[match["a"]], UNITS[match["b"]]
    food = groups.get("food") or groups.get("food2")
    if value is None or value < 0 or a == b:
        return None
    if food or (a.kind != b.kind and {a.kind, b.kind} == {"volume", "weight"}):
        return _food(value, a, b, food)
    if a.kind != b.kind:
        return None
    base = value * a.size
    said = _span(base, b) if a.kind == "time" else None
    note = ", die Tasse zu 250 Millilitern gerechnet" if UNITS["tasse"] in (a, b) and not (value == 1 and b.more == "Milliliter") else ""
    said = said or _amount(base / b.size, b)
    if match["a"] in ("kalorie", "kalorien") or match["b"] in ("kalorie", "kalorien"):
        note = ". Gemeint sind die Kilokalorien auf der Packung"
    if UNITS["fußballfeld"] in (a, b):
        note = ", ein übliches Feld hat 105 mal 68 Meter"
    return f"{upper(_amount(value, a))} sind {said}{note}."


def _food(value: Fraction, a: Unit, b: Unit, food: str | None) -> str | None:
    if food is None or {a.kind, b.kind} - {"volume", "weight"}:
        return None
    thing = "Öl" if food == "öl" else "Olivenöl" if food == "olivenöl" else upper(food)
    if a.kind == b.kind:
        return f"{upper(_amount(value, a))} {thing} sind {_amount(value * a.size / b.size, b)}."
    if a.kind == "volume":
        grams = value * a.size * _DENSITY[food]
        result = grams / b.size
    else:
        result = value * a.size / _DENSITY[food] / b.size
    step = Fraction(1, 2) if b in _KITCHEN else Fraction(5) if b.more in ("Gramm", "Milliliter") and result > 20 else Fraction(1) if b.more in ("Gramm", "Milliliter") else None
    rough = rounded(result / step, 0) * step if step else shorten(result)[0]
    if not rough:
        return None
    level = " gestrichen" if a in _KITCHEN or b in _KITCHEN else ""
    return f"{upper(_amount(value, a))} {thing} {'sind' if value != 1 else 'sind'} etwa {_amount(rough, b)}{',' + level + ' gemessen' if level else ''}."


def _weigh(text: str) -> str | None:
    match = _WEIGH.fullmatch(text)
    if not match or UNITS[match["a"]].kind != "volume":
        return None
    return _food(value_of(match["n"]) or Fraction(0), UNITS[match["a"]], UNITS["gramm"], match["food"])


def _temperature(text: str) -> str | None:
    for form in _HEAT:
        if match := form.fullmatch(text):
            break
    else:
        return None
    a, b = match["a"].removeprefix("grad ").strip(), match["b"].removeprefix("grad ").strip()
    if a == "grad":
        a = "fahrenheit" if b == "celsius" else "celsius"
    if b == "grad":
        b = "celsius"
    value = value_of(match["n"])
    if a == b or value is None:
        return None
    celsius = {"celsius": value, "fahrenheit": (value - 32) * 5 / 9, "kelvin": value - Fraction("273.15")}[a]
    if celsius < Fraction("-273.15"):
        return "So kalt wird es nirgends. Der absolute Nullpunkt liegt bei minus 273,15 Grad Celsius."
    result = {"celsius": celsius, "fahrenheit": celsius * 9 / 5 + 32, "kelvin": celsius + Fraction("273.15")}[b]
    said, tidy = number(value), rounded(result, 1) if b != "kelvin" else rounded(result, 2)
    return f"{upper('ein' if said == '1' else said)} {_SCALES[a]} sind {number(tidy)} {_SCALES[b]}."


def _costs(text: str) -> str | None:
    if match := _USED.fullmatch(text):
        hours = value_of(match["h"]) * (24 if match["time"].startswith("tag") else 1)
        used = value_of(match["watt"]) * hours / (1000 if match["unit"] == "watt" else 1)
        return f"Das sind {_amount(used, UNITS['kwh'])}."
    for form in _COST:
        if match := form.fullmatch(text):
            break
    else:
        return None
    groups = match.groupdict()
    used = value_of(groups["kwh"]) if groups.get("kwh") else value_of(match["watt"]) * value_of(match["h"]) / (1000 if match["unit"] == "watt" else 1)
    price = Fraction(match["price"]) + Fraction(int((match["rest"] or "0").strip()), 100)
    price = price / 100 if match["coin"] == " cent" else price
    if used is None or used < 0:
        return None
    lead = "" if groups.get("kwh") else f"Das sind {_amount(used, UNITS['kwh'])}, also "
    cost = money(used * price)
    return f"{lead}{cost}." if lead else f"Das macht {re.sub(r'^ein Euro', 'einen Euro', cost)}."


def _year(text: str) -> str | None:
    match = _YEAR.fullmatch(text)
    if not match:
        return None
    days = 366 if match["leap"] else 365
    what = "Ein Schaltjahr" if match["leap"] else "Ein Jahr"
    if match["b"] == "monate":
        return "Ein Jahr hat zwölf Monate."
    if match["b"] == "wochen":
        return f"{what} hat 52 Wochen und {'zwei Tage' if match['leap'] else 'einen Tag'}."
    many = days * {"tage": 1, "stunden": 24, "minuten": 1440, "sekunden": 86400}[match["b"]]
    extra = ", ein Schaltjahr 366" if match["b"] == "tage" and not match["leap"] else "" if match["leap"] else ", das Schaltjahr ausgenommen"
    return f"{what} hat {number(many)} {upper(match['b'])}{extra}."
