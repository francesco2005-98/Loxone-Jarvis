"""Figures, units, dates and abbreviations, written out the way they are said in German.

The voice reads "10–12 Uhr" as "zehn zwölf Uhr", "8:05 Uhr" as "acht Uhr null fünf Uhr", "z. B." as two sentences and
"kWh" half in English. What it reads properly by itself (22,5 and 384.000 and 55 %) is left alone.
"""

from __future__ import annotations

import re

_ONES = ("null", "ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf",
         "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn")
_TENS = ("", "", "zwanzig", "dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig")
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
_DAYS = {"Mo": "Montag", "Di": "Dienstag", "Mi": "Mittwoch", "Do": "Donnerstag", "Fr": "Freitag", "Sa": "Samstag", "So": "Sonntag"}

# What an ordinal can stand before, with its gender. Before any other word "22." ends a sentence.
_ORDERED = {
    **dict.fromkeys((*_MONTHS, "Jänner", "Feber", "Stock", "Tag", "Monat", "Timer", "Termin", "Wecker", "Punkt", "Eintrag", "Titel", "Versuch", "Teil",
                     "Advent", "Weihnachtstag", "Weihnachtsfeiertag", "Feiertag", "Geburtstag", "Weltkrieg", "Platz", "Gang", "Raum"), "m"),
    **dict.fromkeys(("Etage", "Woche", "Stunde", "Aufgabe", "Regel", "Staffel", "Folge", "Klasse", "Liga", "Bundesliga", "Halbzeit",
                     "Person", "Runde", "Stufe"), "f"),
    **dict.fromkeys(("Obergeschoss", "Untergeschoss", "Geschoss", "OG", "UG", "Jahr", "Quartal", "Mal", "Lied", "Jahrhundert",
                     "Zimmer", "Halbjahr"), "n"),
}

# unit -> one of it, several of it, "eine" before a single one
_UNITS: dict[str, tuple[str, str, bool]] = {
    "°C": ("Grad", "Grad", False), "°F": ("Grad Fahrenheit", "Grad Fahrenheit", False), "°": ("Grad", "Grad", False),
    "ct/kWh": ("Cent pro Kilowattstunde", "Cent pro Kilowattstunde", False),
    "€/kWh": ("Euro pro Kilowattstunde", "Euro pro Kilowattstunde", False),
    "kWh": ("Kilowattstunde", "Kilowattstunden", True), "MWh": ("Megawattstunde", "Megawattstunden", True),
    "Wh": ("Wattstunde", "Wattstunden", True), "kWp": ("Kilowatt Piek", "Kilowatt Piek", False),
    "kW": ("Kilowatt", "Kilowatt", False), "MW": ("Megawatt", "Megawatt", False), "W": ("Watt", "Watt", False),
    "V": ("Volt", "Volt", False), "mA": ("Milliampere", "Milliampere", False),
    "km/h": ("Kilometer pro Stunde", "Kilometer pro Stunde", False), "m/s": ("Meter pro Sekunde", "Meter pro Sekunde", False),
    "l/min": ("Liter pro Minute", "Liter pro Minute", False), "l/h": ("Liter pro Stunde", "Liter pro Stunde", False),
    "l/100 km": ("Liter auf hundert Kilometer", "Liter auf hundert Kilometer", False),
    "l/m²": ("Liter pro Quadratmeter", "Liter pro Quadratmeter", False),
    "m³/h": ("Kubikmeter pro Stunde", "Kubikmeter pro Stunde", False),
    "µg/m³": ("Mikrogramm pro Kubikmeter", "Mikrogramm pro Kubikmeter", False),
    "km": ("Kilometer", "Kilometer", False), "cm": ("Zentimeter", "Zentimeter", False), "mm": ("Millimeter", "Millimeter", False),
    "m²": ("Quadratmeter", "Quadratmeter", False), "qm": ("Quadratmeter", "Quadratmeter", False),
    "m³": ("Kubikmeter", "Kubikmeter", False), "m": ("Meter", "Meter", False),
    "ml": ("Milliliter", "Milliliter", False), "l": ("Liter", "Liter", False),
    "kg": ("Kilogramm", "Kilogramm", False), "mg": ("Milligramm", "Milligramm", False), "g": ("Gramm", "Gramm", False),
    "kcal": ("Kilokalorie", "Kilokalorien", True), "EL": ("Esslöffel", "Esslöffel", False), "TL": ("Teelöffel", "Teelöffel", False),
    "hPa": ("Hektopascal", "Hektopascal", False), "mbar": ("Millibar", "Millibar", False), "bar": ("Bar", "Bar", False),
    "lx": ("Lux", "Lux", False), "lm": ("Lumen", "Lumen", False), "dB": ("Dezibel", "Dezibel", False),
    "kHz": ("Kilohertz", "Kilohertz", False), "MHz": ("Megahertz", "Megahertz", False), "GHz": ("Gigahertz", "Gigahertz", False),
    "Hz": ("Hertz", "Hertz", False), "Mbit/s": ("Megabit pro Sekunde", "Megabit pro Sekunde", False),
    "kB": ("Kilobyte", "Kilobyte", False), "MB": ("Megabyte", "Megabyte", False), "GB": ("Gigabyte", "Gigabyte", False),
    "TB": ("Terabyte", "Terabyte", False),
    "h": ("Stunde", "Stunden", True), "Std.": ("Stunde", "Stunden", True), "Std": ("Stunde", "Stunden", True),
    "min": ("Minute", "Minuten", True), "min.": ("Minute", "Minuten", True), "Min.": ("Minute", "Minuten", True),
    "Min": ("Minute", "Minuten", True), "s": ("Sekunde", "Sekunden", True), "sek": ("Sekunde", "Sekunden", True),
    "Sek.": ("Sekunde", "Sekunden", True), "Sek": ("Sekunde", "Sekunden", True),
    "Mio.": ("Million", "Millionen", True), "Mrd.": ("Milliarde", "Milliarden", True),
    "€": ("Euro", "Euro", False), "EUR": ("Euro", "Euro", False), "ct": ("Cent", "Cent", False), "$": ("Dollar", "Dollar", False),
}
_UNIT = re.compile(r"(?<![\w])(\d{1,12}(?:[.,]\d{1,12}){0,4})\s?(" + "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True))
                   + r")(?![\w/²³°])")
_LONE_UNIT = re.compile(r"(?<![\w/])(ct/kWh|kWh|kWp|kW|km/h|m²|m³)(?![\w/²³])")
_KELVIN = re.compile(r"(\d{4})\s?K\b")

# "1 Minute" is "eine Minute", and "in 1 Minute" is "in einer Minute".
_FEMININE = ("Kilowattstunde", "Megawattstunde", "Wattstunde", "Stunde", "Minute", "Sekunde", "Woche", "Million", "Milliarde", "Person",
             "Kilokalorie")
_OTHERS = ("Uhr", "Grad", "Prozent", "%", "Liter", "Meter", "Kilometer", "Zentimeter", "Millimeter", "Quadratmeter", "Kubikmeter", "Euro",
           "Cent", "Dollar", "Watt", "Kilowatt", "Megawatt", "Volt", "Gramm", "Kilogramm", "Kilo", "Tag", "Monat", "Jahr", "Timer",
           "Termin", "Lux", "Bar", "Hektopascal", "Esslöffel", "Teelöffel")
_SINGLE = re.compile(r"(?:\b(in|vor|nach|seit|mit|von|aus)\s+)?(?<![\w.,:/-])1 (?=(" + "|".join(map(re.escape, (*_FEMININE, *_OTHERS)))
                     + r")(?!\w))", re.I)

_NUMBER = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?"
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE = re.compile(r"(?<![\w.,])(\d{1,2})\.\s?(\d{1,2})\.(?:\s?(\d{4}|\d{2})(?!\d|[.,:]\d|\s?(?:Uhr|Grad|Prozent|%|°)))?(?!\d)")
_CLOCK = re.compile(r"(?<![\d:.,])([01]?\d|2[0-4])(?::([0-5]\d)(?![:\d])(?:\s?Uhr\b)?|\.([0-5]\d)\s?Uhr\b)")
_AT = re.compile(r"\b((?:[Uu]m|[Gg]egen|[Aa]b|[Bb]is) )([01]?\d|2[0-4])\.([0-5]\d)(?=\s*(?:[,!?]|\.?\s*$|\.\s))")
_RATIO = re.compile(r"(?<![\d:.,])(\d{1,3}):(\d{1,2})(?![:\d])")
_RANGE = re.compile(rf"(?<![\w.,/-])([-−]?(?!0\d)(?:{_NUMBER})(?: Uhr(?: \d+)?| ?°C?| ?%)?)\s?[-–—]\s?(?=[-−]?(?:[1-9]|0[,.]|0 Uhr))")
# "Draußen - 5 Lampen an" has a dash, "-5 Grad" a minus.
_MINUS = re.compile(r"(?<![\w.,°%)–-])[-–−](?=\d)|−\s?(?=\d)")
_POINT = re.compile(r"(?<![\w.,])(\d+)\.(\d+)(?![\w]|[.,]\d)")
_MONEY = re.compile(r"(?<![\w.,])(\d+(?:\.\d{3})*),(\d{2}) ?(€|EUR\b|Euro\b)(?!/)")
_NOUNS = "|".join(sorted(_ORDERED, key=len, reverse=True))
_ORDINAL = re.compile(rf"(?<![\w.,])(\d{{1,2}})\.\s?({_NOUNS})((?:e?s)?)\b")
# "vom 23. bis 27. Dezember", "der 3. und der 4. Advent": the first number belongs to the noun as well.
_PAIR = re.compile(
    rf"(?<![\w.,])(\d{{1,2}})\.( ?(?:,|und|oder|bis) ?(?:(?:zum|der|die|das|dem|den|am|vom) )?)"
    rf"(?=\d{{1,2}}\.(?: ?(?:,|und|oder|bis) \d{{1,2}}\.){{0,4}}\s?({_NOUNS})(?:e?s)?\b)")
_FOLLOWS = re.compile(rf"^(.*?)(?<![\w.,])\d{{1,2}}\.(?:\s?\d{{1,2}}\.|\s?(?:{_NOUNS}))?(?:\s?\d{{4}})? ?(?:,|und|oder|bis) $")
# 1100 to 1999 is read "neunzehnhundert ..." where it is a year for certain. "1500 Watt" and "1987 Euro" stay numbers.
_Y = r"(1[1-9]\d\d)(?![\d%°€$]|[.,:]\d| ?[%°€$]| [A-ZÄÖÜ]| (?:mm|cm|m|km|kg|g|l|ml|ppm|lx|lm|mal)\b)"
_YEAR = tuple(re.compile(pattern) for pattern in (
    r"\b((?:Jahr|Jahre|Jahren|Jahres|" + "|".join(_MONTHS) + r") )(1[1-9]\d\d)\b(?![.,]\d| (?:Uhr|Watt|Lux|Euro))",
    rf"\b((?:[Ss]eit|[Aa]nno|Jahrgang|[Gg]eboren|Sommer|Winter|Herbst|Frühling|Frühjahr|Anfang|Mitte|Ende) ){_Y}",
    rf"((?:^|[.!?] ))(1[1-9]\d\d)(?= (?:wurde|war|starb|begann|endete|fiel|kam|erschien|entstand)\b)",
    rf"(\b(?:[Vv]on|[Zz]wischen) )(1[5-9]\d\d)(?= (?:bis|und) {_Y})",
    rf"()\b{_Y}(?=[^.!?]{{0,60}}\b(?:geboren|gestorben|gegründet|erbaut|gebaut|erfunden|entdeckt|eröffnet|erschienen|uraufgeführt)\b)",
    r"(\b(?:[Ee]s war|starb|endete|begann|fiel|entstand|erschien|siegte|regierte|trat) )(1[1-9]\d\d)(?=[.,!?;]|$| (?:und|in|im|bei|an|nach|mit)\b)",
    rf"(\b\w+hundert(?: \d{{1,2}})? (?:und|bis|oder) ){_Y}",
))
_FLOORS = {"EG": "Erdgeschoss", "OG": "Obergeschoss", "UG": "Untergeschoss", "DG": "Dachgeschoss"}

_SHORT: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(pattern), full) for pattern, full in (
    (r"\bz\. ?B\.", "zum Beispiel"), (r"\bZ\. ?B\.", "Zum Beispiel"), (r"\bd\. ?h\.", "das heißt"), (r"\bD\. ?h\.", "Das heißt"),
    (r"\bu\. ?a\.", "unter anderem"), (r"\bu\. ?U\.", "unter Umständen"), (r"\bz\. ?T\.", "zum Teil"), (r"\bv\. ?a\.", "vor allem"),
    (r"\bi\. ?d\. ?R\.", "in der Regel"), (r"\bo\. ?Ä\.", "oder Ähnliches"), (r"\b[Cc]a\.", "zirka"), (r"\bbzw\.", "beziehungsweise"),
    (r"\b[Ee]vtl\.", "eventuell"), (r"\b[Gg]gf\.", "gegebenenfalls"), (r"\b[Ii]nkl\.", "inklusive"), (r"\b[Ee]xkl\.", "exklusive"),
    (r"\b[Zz]zgl\.", "zuzüglich"), (r"\bMwSt\.?", "Mehrwertsteuer"), (r"\b[Mm]ax\.(?= ?[-\d])", "maximal"),
    (r"\b[Mm]in\.(?= ?[-\d])", "minimal"), (r"\bNr\.", "Nummer"), (r"\bTel\.", "Telefon"), (r"\bTemp\.", "Temperatur"),
    (r"\bDr\.", "Doktor"), (r"\bProf\.", "Professor"), (r"\bHr\.", "Herr"), (r"\bFr\.(?= [A-ZÄÖÜ][a-zäöüß])", "Frau"),
    (r"\bSt\.(?= [A-ZÄÖÜ])", "Sankt"), (r"(?<=[a-zäöüß])str\.", "straße"), (r"\bStr\.", "Straße"), (r"\bggü\.", "gegenüber"),
    (r"\bvgl\.", "vergleiche"), (r"\bvs\.", "gegen"),
))
_AND_SO_ON = re.compile(r"\b(usw|etc)\.(\s*$|\s+(?=[A-ZÄÖÜ]))?")
_DAY_RANGE = re.compile(r"\b(Mo|Di|Mi|Do|Fr|Sa|So)\.? ?[-–] ?(Mo|Di|Mi|Do|Fr|Sa|So)\b\.?")
_DAY = re.compile(r"\b(Mo|Di|Mi|Do|Fr|Sa|So)\.(?=,| ?\d)")
_TIMES = re.compile(r"(?<![\w.,])(\d+) ?[x×](?=[\s.,!?]|$)")
_NEAR = re.compile(r"[~≈]\s?(?=\d)")
_BELOW = re.compile(r"(?<!\S)([<>])\s?(?=\d)")
# Emoji, arrows and marks of written text. The voice would read them out by name.
_SIGNS = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u20E3*`]+")

# An address as it is told on the phone. Only endings somebody would really say: "Das ging gut.So" is no address.
_HOST = r"(?:[a-z0-9-]{1,40}\.){1,5}(?:com|de|at|ch|org|net|io|eu|info|tv|local)"
_MAIL = re.compile(rf"(?<![a-z0-9._+-])([a-z0-9._+-]{{1,64}})@({_HOST})\b", re.I)
_WEB = re.compile(rf"(?:\bhttps?://|\bwww\.)([a-z0-9-]{{1,60}}(?:\.[a-z0-9-]{{1,60}}){{0,6}})(?::(\d+))?(?:/[^\s,;!?]*[^\s,;!?.])?/?|(?<![\w.-])({_HOST})\b(?:/[^\s,;!?]*[^\s,;!?.])?", re.I)
_IP = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d]|\.\d)(?::(\d+))?")
_PHONE = re.compile(r"(?<![\w.,:])(?:(?:\+\d{2}|0\d{2,5})(?:[ /-]{1,3}\d{2,}){1,5}|0\d{7,14})(?![\w]|[.,:]\d)")
_PARTS = {"3": "Drittel", "4": "Viertel", "5": "Fünftel", "8": "Achtel", "10": "Zehntel"}
_SMALL = str.maketrans({"½": "12", "¼": "14", "¾": "34", "⅓": "13", "⅔": "23", "⅛": "18"})
_GLYPH = re.compile(r"(\d ?)?([½¼¾⅓⅔⅛])(?= ?(\w+)?)")
_HALVES = re.compile(r"(?<![\d.,/])(\d{1,2}) 1/2(?![\d/])")
_MEASURES = {**dict.fromkeys(("Liter", "l", "Becher", "Bund", "Teelöffel", "Esslöffel"), ("einen", "en", "einem")),
             **dict.fromkeys(("Stunde", "Tasse", "Packung"), ("eine", "e", "einer")), "Kilo": ("ein", "es", "einem")}
_FRACTION = re.compile(rf"(?:\b([Ii]n|[Nn]ach|vor|seit|von|mit) )?(?<![\d.,/])(\d) ?/ ?(2|3|4|5|8|10)(?= (der|des|vom|von|Stunden|Tassen|{'|'.join(_MEASURES)})\b)")
_EQUALS = re.compile(r"(?<=[\d)%]) ?= ?(?=[-\d])")
_LESS = re.compile(r"(?<=\d) ?[-–−] ?(?=\d+(?:,\d+)? ?=)")
_SPOONS = re.compile(r"\b(TL|EL)\b")
_PLUS = re.compile(r"(?:(?<=\d) ?|(?<![\w+]))\+ ?(?=\d)")
_WIND = {"N": "Nord", "NO": "Nordost", "O": "Ost", "SO": "Südost", "S": "Süd", "SW": "Südwest", "W": "West", "NW": "Nordwest"}
_FROM = re.compile(r"\b(aus|nach|Richtung) (N[OW]?|S[OW]?|O|W)\b(?=[\s.,;!?]|$)")

# "Ludwig XIV." is "Ludwig der Vierzehnte". Only behind names of rulers and popes: "Player I." and "Vitamin C." are no ordinals.
_ROMAN = r"(X{0,3}(?:IX|IV|V?I{1,3}|V)|X{1,3})"
_QUEENS = ("Elisabeth", "Elizabeth", "Katharina", "Christina", "Margarethe", "Margrethe", "Maria", "Beatrix")
_KINGS = ("Ludwig", "Heinrich", "Karl", "Friedrich", "Wilhelm", "Joseph", "Josef", "Franz", "Otto", "Benedikt", "Paul", "Johannes", "Leo", "Pius",
          "Philipp", "Peter", "Nikolaus", "Alexander", "Georg", "George", "Richard", "Maximilian", "Leopold", "Rudolf", "Ferdinand",
          "Napoleon", "Charles", "Gustav", "Konrad", "Innozenz", "Gregor", "Clemens", "Urban", "Ramses", "Edward", "Eduard", "Jakob", "Carl",
          "Harald", "Christian", "Viktor", "Albert", "James", "Louis", "Henry", "Leopold", "Franziskus", "Juan Carlos", "Felipe")
_RULER = re.compile(rf"(?:\b(von|mit|unter|bei|nach|zu|seit|für|gegen|durch|den|dem) (?:(?:Kaiserin|Kaiser|Königin|König|Papst|Zar|Zarin) )?(?:[A-ZÄÖÜ]\w+ )?)?"
                    rf"\b((?:{'|'.join(_KINGS + _QUEENS)})(s?)) {_ROMAN}(?:\.|(?=[\s,;!?]|$))")
_ROMAN_NOUN = re.compile(rf"\b{_ROMAN}\. ?(?=(?:{_NOUNS})\b|(?:und|oder|bis) (?:der |die |das |dem |den )?[IVX]{{1,5}}\. (?:{_NOUNS})\b)")
_NEW = re.compile(r"\s+(?:Das|Der|Die|Es|Er|Sie|Ich|Im|In|Am|Um|Heute|Morgen|Und|Ihr|Ihre|Sein|Seine)\b")


def _roman(letters: str) -> int:
    values = [{"I": 1, "V": 5, "X": 10}[letter] for letter in letters]
    return sum(-v if v < next_ else v for v, next_ in zip(values, [*values[1:], 0]))


def _ruler(match: re.Match) -> str:
    before, name, genitive, letters = match.groups()
    queen = name.rstrip("s") in _QUEENS
    if genitive and name not in _KINGS:
        article, ending = ("der" if queen else "des"), "en"
    elif before in ("von", "mit", "unter", "bei", "nach", "zu", "seit", "dem"):
        article, ending = ("der" if queen else "dem"), "en"
    elif before:
        article, ending = ("die", "e") if queen else ("den", "en")
    else:
        article, ending = ("die" if queen else "der"), "e"
    rest = match.string[match.end():]
    stop = "." if match[0].endswith(".") and (not rest.strip() or _NEW.match(rest)) else ""
    lead = match[0][:match.start(2) - match.start()]
    return f"{lead}{name} {article} {_ordinal(_roman(letters), ending).capitalize()}{stop}"


def _dots(host: str) -> str:
    return re.sub(r"^www\.", "", host).strip(".").replace(".", " Punkt ")


def addresses(text: str) -> str:
    """Web and mail addresses, device addresses and telephone numbers. Before spoken()."""
    text = _MAIL.sub(lambda m: f"{_dots(m[1])} ät {_dots(m[2])}", text)
    text = _WEB.sub(lambda m: _dots(m[1] or m[3]) + (f" Port {m[2]}" if m[2] else ""), text)
    text = _IP.sub(lambda m: " Punkt ".join(m.group(1, 2, 3, 4)) + (f" Port {m[5]}" if m[5] else ""), text)
    return _PHONE.sub(_phone, text)


def _phone(match: re.Match) -> str:
    """One figure after the other, with a breath between the groups."""
    groups = re.findall(r"\+?\d+", match[0])
    return ", ".join(" ".join(group).replace("+", "plus") for group in groups)


def _glyph(match: re.Match) -> str:
    many, part = match[2].translate(_SMALL)
    if match[1]:
        return f"{match[1].strip()} {many}/{part}"
    if part == "2":
        return "1/2" if match[3] in _MEASURES else "ein halb"
    return f"{'ein' if many == '1' else _word(int(many))} {_PARTS[part]}"


def _fraction(match: re.Match) -> str:
    before, many, part, noun = f"{match[1]} " if match[1] else "", int(match[2]), match[3], match[4]
    if part == "2":
        if many != 1 or noun not in _MEASURES:
            return match[0]
        article, ending, dative = _MEASURES[noun]
        return f"{before}{dative} halben" if before else f"{article} halb{ending}"
    return f"{before}{'ein' if many == 1 else _word(many)} {_PARTS[part]}"


def _word(number: int) -> str:
    """0 to 99 in words."""
    if number < 20:
        return "eins" if number == 1 else _ONES[number]
    tens, one = divmod(number, 10)
    return f"{_ONES[one]}und{_TENS[tens]}" if one else _TENS[tens]


def _year(year: int) -> str:
    century, rest = divmod(year, 100)
    if 11 <= century <= 19:
        return f"{_word(century)}hundert{f' {rest}' if rest else ''}"
    return str(year)  # The voice says 2026 properly, and better than the long word.


def _ordinal(number: int, ending: str) -> str:
    irregular = {1: "erst", 3: "dritt", 7: "siebt", 8: "acht"}
    stem = irregular.get(number) or _word(number) + ("t" if number < 20 else "st")
    return stem + ending


_ARTICLE = re.compile(
    r"\b(?:(in|auf|an|aus|von|mit|zu|bei|nach|seit|vor|ab) )?(am|im|vom|zum|zur|beim|ins|dem|den|des|der|die|das|bis|ab|seit|vor|nach|"
    r"diesem|diesen|dieser|jeden|jedem)(?: (?:Mon|Diens|Donners|Frei|Sams|Sonn)tag,?| Mittwoch,?| Sonnabend,?)?(?: (?:den|dem))? ?$", re.I)


def _ending(before: str, gender: str = "m") -> str:
    found = _ARTICLE.search(before)
    if found is None and (first := _FOLLOWS.search(before)):
        return _ending(first.group(1), gender)  # "am 23. und 24. Dezember": both hang on the same word.
    if found is None:
        return {"m": "er", "f": "e", "n": "es"}[gender]
    article = found.group(2).lower()
    if article == "der":
        return "en" if found.group(1) or found.group(0).rstrip(", ").endswith(("den", "dem")) else "e"
    if article in ("die", "das", "dieser", "ins"):
        return "e"
    return "en"


def _stop(match: re.Match) -> str:
    """The period of an abbreviation at the very end closes the sentence as well."""
    return "." if match[0].endswith(".") and not match.string[match.end():].strip() else ""


def _date(match: re.Match) -> str:
    day, month, year = int(match[1]), int(match[2]), match[3]
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return match[0]
    said = f"{_ordinal(day, _ending(match.string[max(0, match.start() - 60):match.start()]))} {_MONTHS[month - 1]}"
    if year:
        number = int(year) if len(year) == 4 else 2000 + int(year)
        return f"{said} {_year(number)}"
    rest = match.string[match.end():]
    ends = not rest.strip() or re.match(r"\s+(?:Das|Der|Die|Es|Ich|Sie|Im|Am|Um|Heute|Morgen|Und|Ihr|Ihre)\b", rest)
    return said + ("." if ends else "")


def _order(match: re.Match) -> str:
    number, noun = int(match[1]), match[2]
    if number == 0:
        return match[0]
    ending = _ending(match.string[max(0, match.start() - 60):match.start()], _ORDERED[noun])
    return f"{_ordinal(number, ending)} {_FLOORS.get(noun, noun)}{match[3]}"


def _pair(match: re.Match) -> str:
    number = int(match[1])
    if number == 0:
        return match[0]
    ending = _ending(match.string[max(0, match.start() - 60):match.start()], _ORDERED[match[3]])
    return f"{_ordinal(number, ending)}{match[2]}"


def _clock(match: re.Match) -> str:
    minute = int(match[2] or match[3])
    return f"{int(match[1])} Uhr" + (f" {minute}" if minute else "")


def _money(match: re.Match) -> str:
    euros, cents = match[1], int(match[2])
    if euros == "0" and cents:
        return f"{cents} Cent"
    return f"{euros} Euro" + (f" {cents}" if cents else "")


def _unit(match: re.Match) -> str:
    one, many, _ = _UNITS[match[2]]
    return f"{match[1]} {one if match[1] == '1' else many}{_stop(match)}"


def _single(match: re.Match) -> str:
    lead, noun = match[1], match[2]
    if noun == "Uhr":
        return f"{lead} ein " if lead else "ein "
    feminine = noun.capitalize() in _FEMININE
    if lead:
        return f"{lead} {'einer' if feminine else 'einem'} "
    return "eine " if feminine else "ein "


def _decimal(match: re.Match) -> str:
    whole, part = match[1], match[2]
    if len(part) == 3 and whole != "0" and len(whole) <= 3 and not whole.startswith("0"):
        return match[0]  # 384.000 is a German thousand.
    if re.search(r"\b(?:Version|Kapitel|Punkt|Release)\s$", match.string[max(0, match.start() - 60):match.start()], re.I):
        return match[0]
    return f"{whole},{part}"


def _ordinals(text: str) -> str:
    """Both numbers of a pair, each worked out on the text as it was written."""
    found = sorted([(m.start(), m.end(), _pair(m)) for m in _PAIR.finditer(text)]
                   + [(m.start(), m.end(), _order(m)) for m in _ORDINAL.finditer(text)])
    out, at = [], 0
    for start, end, said in found:
        out += [text[at:start], said]
        at = end
    return "".join([*out, text[at:]])


def spoken(text: str) -> str:
    """German text as it is said. Works on plain text, without phoneme markers in it."""
    text = _SIGNS.sub("", text).replace("_", " ")
    if re.search(r"[IVX]", text):
        text = _RULER.sub(_ruler, _ROMAN_NOUN.sub(lambda m: f"{_roman(m[1])}. ", text))
    text = _SPOONS.sub(lambda m: _UNITS[m[1]][0], text)
    text = _FROM.sub(lambda m: f"{m[1]} {_WIND[m[2]]}", text)
    text = _GLYPH.sub(_glyph, text)
    if "." in text:
        for pattern, full in _SHORT:
            text = pattern.sub(lambda m, full=full: full + _stop(m), text)
        text = _AND_SO_ON.sub(lambda m: ("und so weiter" if m[1] == "usw" else "et cetera") + (f".{m[2]}" if m[2] is not None else ""), text)
    text = re.sub(r"\b(OG|UG|EG|DG)\b", lambda m: _FLOORS[m[1]], text) if "G" in text else text
    text = _DAY_RANGE.sub(lambda m: f"{_DAYS[m[1]]} bis {_DAYS[m[2]]}", text)
    text = _DAY.sub(lambda m: _DAYS[m[1]], text)
    if any(char.isdigit() for char in text):
        text = _HALVES.sub(lambda m: f"{'ein' if m[1] == '1' else _word(int(m[1]))}einhalb", text)
        text = _FRACTION.sub(_fraction, text.replace("24/7", "24 7"))
        text = _PLUS.sub(lambda m: " plus " if m.start() and m.string[m.start() - 1].isdigit() else "plus ", _EQUALS.sub(" ist gleich ", _LESS.sub(" minus ", text)))
        text = _ISO.sub(lambda m: f"{int(m[3])}.{int(m[2])}.{m[1]}", text)
        text = _DATE.sub(_date, text)
        # The second half first: its ending is taken from what stands before the first.
        text = _ORDINAL.sub(_order, text) if not _PAIR.search(text) else _ordinals(text)
        text = _CLOCK.sub(_clock, text)
        text = _AT.sub(lambda m: f"{m[1]}{int(m[2])} Uhr" + (f" {int(m[3])}" if int(m[3]) else ""), text)
        text = _RATIO.sub(r"\1 zu \2", text)
        text = _POINT.sub(_decimal, text)
        text = _RANGE.sub(r"\1 bis ", text)
        text = _MINUS.sub("minus ", text)
        text = _NEAR.sub("etwa ", text)
        text = _BELOW.sub(lambda m: "unter " if m[1] == "<" else "über ", text)
        text = _TIMES.sub(lambda m: "einmal" if m[1] == "1" else f"{m[1]} mal", text)
        text = _MONEY.sub(_money, text)
        text = re.sub(r"(?<=\d),0+(?![\d])", "", text)  # 21,0 Grad are 21 Grad.
        text = _KELVIN.sub(r"\1 Kelvin", text)
        text = _UNIT.sub(_unit, text)
        for pattern in _YEAR:
            text = pattern.sub(lambda m: f"{m[1]}{_year(int(m[2]))}", text)
        text = re.sub(r"(?<= Uhr )0(?=[1-9]\b)", "", text)  # "8 Uhr 05" is said as 8 Uhr 5.
        text = _SINGLE.sub(_single, text)
    return _LONE_UNIT.sub(lambda m: _UNITS[m[1]][1], text)


_FIGURE = re.compile(r"(?<![\d,])(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?(?!\d)( (?:Uhr|Grad|Prozent|Komma)\b)?")


def whole(number: int) -> str:
    """Any number in words: 2026 -> "zweitausendsechsundzwanzig"."""
    if number < 100:
        return _word(number)
    if number < 1000:
        many, rest = divmod(number, 100)
        return f"{_ONES[many]}hundert{whole(rest) if rest else ''}"
    if number < 10**6:
        many, rest = divmod(number, 1000)
        return f"{re.sub('eins$', 'ein', whole(many))}tausend{whole(rest) if rest else ''}"
    many, rest = divmod(number, 10**6)
    return ("eine Million" if many == 1 else f"{whole(many)} Millionen") + (f" {whole(rest)}" if rest else "")


def figures(text: str) -> str:
    """Every figure that is left, in words. For voices that read figures in English inside a German sentence."""

    def written(match: re.Match) -> str:
        digits, places, noun = match[1].replace(".", ""), match[2], match[3] or ""
        if len(digits) > 9 or (len(digits) > 1 and digits[0] == "0"):
            said = " ".join(_word(int(d)) for d in digits)
        else:
            said = whole(int(digits))
        if places:
            said += " Komma " + " ".join(_word(int(d)) for d in places)
        elif said == "eins" and noun:
            said = "ein"
        before = " " if match.start() and match.string[match.start() - 1].isalpha() else ""
        after = " " if match.end() < len(match.string) and match.string[match.end()].isalpha() else ""
        return f"{before}{said}{noun}{after}"

    return re.sub(r"\s*%", " Prozent", _FIGURE.sub(written, text))
