"""Numbers and dates in spoken German, in both directions: understood from a transcript, written for the voice.

Piper reads "3. Mai" as "drei Mai", "1 Uhr" as "eins Uhr" and "1987" as "eintausendneunhundert...". What leaves
this package is therefore written the way it is said: "dritten Mai", "ein Uhr", "neunzehnhundertsiebenundachtzig".
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime
from fractions import Fraction

from ...agenda import DAYS, MONTHS
from ...voice.wake import WAKE_WORD, split_wake

ONES = ("null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf",
        "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn")
TENS = ("", "", "zwanzig", "dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig")
_SMALL = {word: value for value, word in enumerate(ONES)} | {"ein": 1, "zwo": 2}
_TENS = {word: 10 * value for value, word in enumerate(TENS) if word} | {"dreissig": 30}
_ARTICLES = {"ein", "eine", "einen", "einer", "eines", "einem"}
_BIG = {"million": 10**6, "millionen": 10**6, "milliarde": 10**9, "milliarden": 10**9, "billion": 10**12, "billionen": 10**12}
MONTH = "|".join(m.lower() for m in MONTHS) + "|jänner|feber"
DAY = "|".join(d.lower() for d in DAYS) + "|sonnabend"
_ORDINALS = {"erst": 1, "zweit": 2, "dritt": 3, "viert": 4, "fünft": 5, "sechst": 6, "siebt": 7, "siebent": 7, "acht": 8,
             "neunt": 9, "zehnt": 10, "elft": 11, "zwölft": 12} | {f"{ONES[n]}t": n for n in range(13, 20)}

# A number as normal() leaves it. "ein" counts too, because "ein Kilometer" is a number and an article.
NUM = r"(?:(?:minus )?\d+(?:\.\d+)?|ein(?:e[nmrs]?)?(?: halbe[nrs]?)?|halbe[nrs]?)"
_LEADS = re.compile(
    r"^(?:(?:kannst|könntest|würdest|magst) du (?:mir |uns |bitte |mal |eben |kurz |schnell )*(?:sagen|verraten|ausrechnen)?|(?:sage?|verrate?|nenne?) (?:mir|uns)(?= (?:wie|was|wann|wer|wo|ob|welche\w*|der|auf|in)\b)|"
    r"sag mal|weißt du(?: denn)?(?= (?:wie|was|wann|wer|wo|ob|welche\w*|der|auf|in)\b)|ich (?:möchte|will|würde gerne?) (?:gern |gerne )?wissen|ich wüsste gerne?|"
    r"hey|okay|ok|also|so|ach|äh|ähm|hm|na|ja|bitte|mal|du(?= (?:jarvis|friday|sag|sage|weißt|kannst|könntest|was|wie|wann|wo|wer|rechne|wir|ich)\b)|jarvis|friday)(?: |$)(?:mal |bitte |denn )*")
_FILLERS = re.compile(r"\b(?:bitte|doch|denn|eigentlich|jetzt|gerade|nochmal|eben|momentan|aktuell|derzeit|überhaupt)\b ?")
_TAIL = re.compile(rf" (?:bitte|danke|dankeschön|mal|{WAKE_WORD})$")


# ---------------------------------------------------------------- understanding
def _compound(word: str) -> int | None:
    """ "dreihundertfünfundvierzig" -> 345, None for anything that is not one written number."""
    word = word.removeprefix("und") if word.startswith("und") else word
    for part, size in (("tausend", 1000), ("hundert", 100)):
        if part in word:
            before, _, after = word.partition(part)
            many = 1 if not before else _compound(before)
            rest = 0 if not after else _compound(after)
            if many is None or rest is None or not 0 < many < (1000 if size == 1000 else 20) or rest >= size:
                return None
            return many * size + rest
    if word in _SMALL:
        return _SMALL[word]
    if word in _TENS:
        return _TENS[word]
    match = re.fullmatch(r"(\w+?)und(\w+)", word)
    if match and match[2] in _TENS and 0 < _SMALL.get(match[1], 0) < 10:
        return _SMALL[match[1]] + _TENS[match[2]]
    return None


def number_word(word: str) -> Fraction | None:
    """One word as a number. Articles are none: "eine Lampe" is not "1 Lampe"."""
    if re.fullmatch(r"\d+(?:\.\d+)?", word):
        return Fraction(word)
    if word in _ARTICLES:
        return None
    if word in ("anderthalb", "anderthalbe"):
        return Fraction(3, 2)
    if word == "dreiviertel":
        return Fraction(3, 4)
    if (match := re.fullmatch(r"(\w+?)einhalb", word)) and (whole := _compound(match[1])) is not None:
        return whole + Fraction(1, 2)
    value = _compound(word)
    return None if value is None else Fraction(value)


def ordinal_word(word: str) -> int | None:
    """ "dritten" -> 3, "einundzwanzigster" -> 21."""
    match = re.fullmatch(r"(\w+?)(?:e|en|er|es|em)", word)
    if not match:
        return None
    if match[1] in _ORDINALS:
        return _ORDINALS[match[1]]
    if match[1].endswith("st"):
        value = _compound(match[1][:-2])
        return value if value is not None and value >= 20 else None
    return None


def _plain(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else f"{float(value):.10f}".rstrip("0").rstrip(".")


def digits(text: str) -> str:
    """Every number word as digits. "zwei komma fünf" becomes 2.5, "zwei millionen" 2000000."""
    out: list[str] = []
    words = text.split()
    index = 0
    while index < len(words):
        word = words[index]
        value = number_word(word)
        after = words[index + 1] if index + 1 < len(words) else ""
        if value is None and word in ("eine", "einer") and after in _BIG:
            value = Fraction(1)
        if value is None:
            order = ordinal_word(word)
            # "acht" ends in no ordinal ending, "dritte" does. "erste Hilfe" stays readable as "1." for the patterns.
            out.append(f"{order}." if order else word)
            index += 1
            continue
        index += 1
        whole = value.denominator == 1 and "." not in word
        if whole and index < len(words) and words[index] == "komma":
            rest = []
            while index + 1 < len(words) and (part := number_word(words[index + 1])) is not None and part.denominator == 1:
                rest.append(str(part.numerator) if not words[index + 1].isdigit() else words[index + 1])
                index += 1
                if len(rest[-1]) > 1:
                    break
            if rest:
                index += 1
                value, whole = Fraction(f"{_plain(value)}.{''.join(rest)}"), False
        if whole and value and index < len(words) and words[index] in ("hundert", "tausend") and value < 1000:
            value *= {"hundert": 100, "tausend": 1000}[words[index]]
            index += 1
            if index < len(words) and (rest_value := number_word(words[index])) is not None and rest_value < value and rest_value.denominator == 1 \
                    and rest_value < (100 if words[index - 1] == "hundert" else 1000):
                value += rest_value
                index += 1
        while index < len(words) and words[index] in _BIG:
            size = _BIG[words[index]]
            value *= size
            index += 1
            if index < len(words) and (rest_value := number_word(words[index])) is not None and rest_value.denominator == 1 and rest_value < size:
                value += rest_value
                index += 1
        out.append(_plain(value))
    return " ".join(out)


def normal(text: str) -> str:
    """A transcript in the form the patterns of this package read: lower case, digits, no filler, no punctuation.

    A day is always written "3. mai 2027", a clock "18:30", a decimal number with a dot.
    """
    text = unicodedata.normalize("NFC", text or "")
    woke, rest = split_wake(text)
    said = (rest if woke else text).lower().strip()
    said = re.sub(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+)(?!\d|\.\d)", lambda m: m[1].replace(".", ""), said)
    said = re.sub(r"(?<![\d.])(0?[1-9]|[12]\d|3[01])\. ?(0?[1-9]|1[0-2])\. ?((?:19|20|18|21)\d\d)?(?!\d)", _day_text, said)
    said = re.sub(r"\b(am|der|den|dem|vom|zum|zwischen) (0?[1-9]|[12]\d|3[01])\.(0?[1-9]|1[0-2])\b(?![.\d])(?! (?:grad|euro|prozent))",
                  lambda m: f"{m[1]} {int(m[2])}. {MONTHS[int(m[3]) - 1].lower()}", said)
    said = re.sub(r"(?<=\d),(?=\d)", ".", said)
    for sign, word in (("km/h", "kilometer pro stunde"), ("m/s", "meter pro sekunde"), ("%", " prozent"), ("€", " euro"), ("°c", " grad celsius"),
                       ("°f", " grad fahrenheit"), ("°", " grad"), ("²", " hoch 2"), ("³", " hoch 3"), ("√", " wurzel aus "), ("+", " plus "),
                       ("×", " mal "), ("*", " mal "), ("÷", " geteilt durch "), ("(", " klammer auf "), (")", " klammer zu "), ("=", " ")):
        said = said.replace(sign, word)
    said = re.sub(r"(?<=\d) ?/ ?(?=\d)|(?<=\d) : (?=\d)", " geteilt durch ", said)
    said = re.sub(r"(?<=\d) ?[-–−] ?(?=\d)|(?:^|(?<=\s))[-–−](?=\s*\d)", " minus ", said)
    said = re.sub(rf"\b(\d{{1,2}})\.? (?=(?:{MONTH})\b)", lambda m: f"{int(m[1])}. ", said)
    said = re.sub(r"\b(geht|gehts|gibt|stehts|ist|war|wird|läuft)['’]s\b", r"\1 es", said)
    said = re.sub(r"[!?;„“”\"'’,]", " ", said)
    said = re.sub(r"[.:](?=\s|$)(?<!\d\.)|(?<=\s)[.:]", " ", said).strip()
    said = re.sub(r"(?<=\d)\.$", "", said)
    said = re.sub(r"\s+", " ", said).strip()
    for _ in range(5):
        shorter = _TAIL.sub("", _LEADS.sub("", said, count=1).strip()).strip()
        if shorter == said:
            break
        said = shorter
    # Recognition often joins the factor: "siebzehnmal dreiundzwanzig".
    said = re.sub(r"\b([a-zäöüß]+|\d+)mal (?=(\S+))", lambda m: f"{m[1]} mal " if number_word(m[1]) is not None and number_word(m[2]) is not None else m[0], said)
    said = digits(_FILLERS.sub("", said + " ").strip())
    # "mal" multiplies between numbers. Everywhere else it is a filler: "zähl mal bis zehn".
    said = re.sub(r"\bmal (?!minus \d|\d|klammer|wurzel|ein\b|die wurzel)", "", said)
    said = re.sub(rf"\b(\d{{1,2}}) (?=(?:{MONTH})\b)", r"\1. ", said)
    return re.sub(r"\s+", " ", said).strip()


_N = r"\d+(?:\.\d+)?(?: (?:euro|cent)(?: \d\d?)?)?"
# Other ways to say the same: verbs of arithmetic, a turned question. Whole sentences only.
_SAME = tuple((re.compile(pattern), form) for pattern, form in (
    (r"wie ?viel (?=minus \d|\d|klammer|die |wurzel)(?P<a>.+) (?:ist|sind|ergibt|macht)", r"wie viel ist \g<a>"),
    (rf"(?:teile?|dividiere?) (?:die rechnung (?:von|über) )?(?P<a>{_N}) (?:durch|auf) (?P<b>\d+)(?: (?:personen|leute|teile))?", r"\g<a> geteilt durch \g<b>"),
    (rf"(?:multipliziere?|nimm) (?P<a>{_N}) mit (?P<b>{_N})", r"\g<a> mal \g<b>"), (rf"(?:addiere?|zähle?) (?P<a>{_N}) (?:und|zu|plus|mit) (?P<b>{_N})(?: zusammen| dazu)?", r"\g<a> plus \g<b>"),
    (rf"(?:subtrahiere?|ziehe?) (?P<a>{_N}) von (?P<b>{_N})(?: ab)?", r"\g<b> minus \g<a>"), (rf"verdopp(?:le|el|ele) (?P<a>{_N})", r"\g<a> mal 2"), (rf"halbiere? (?P<a>{_N})", r"\g<a> geteilt durch 2"),
    (rf"(?:was|wie ?viel) (?:ist|sind|kosten|kostet) (?P<a>{_N}) (?:mit|bei|abzüglich) (?P<b>\d+(?:\.\d+)?) prozent (?:rabatt|nachlass|skonto)", r"wie viel sind \g<a> minus \g<b> prozent"),
    (rf"(?:was sind |wie ?viel sind |was ist )?(?P<b>\d+(?:\.\d+)?) prozent (?:rabatt|nachlass|skonto) auf (?P<a>{_N})", r"wie viel sind \g<a> minus \g<b> prozent"),
    (r"wann (?P<v>ist|war) (?P<w>dieses|nächstes|letztes) jahr (?P<a>.+)", r"wann \g<v> \g<a> \g<w> jahr"), (r"um wie ?viel uhr (?P<a>.+)", r"wann \g<a>"), (r"an welchem tag (?P<a>(?:ist|war) .+)", r"wann \g<a>"),
))


def same(text: str) -> str:
    """The sentence in the one form the patterns know."""
    text = re.sub(r"\b(\d+) meter (\d\d)\b(?! \w)", r"\1.\2 meter", text)
    return next((match.expand(form) for pattern, form in _SAME if (match := pattern.fullmatch(text))), text)


def _day_text(match: re.Match) -> str:
    year = f" {match[3]}" if match[3] else ""
    return f"{int(match[1])}. {MONTHS[int(match[2]) - 1].lower()}{year} "


def value_of(said: str | None) -> Fraction | None:
    """The value of a NUM: "minus 2.5", "ein", "eine halbe"."""
    if said is None:
        return None
    said = said.strip()
    if said.startswith("halb") or re.fullmatch(r"eine[nrms]? halbe[nrs]?|ein halbe[sr]?", said):
        return Fraction(1, 2)
    if said in _ARTICLES:
        return Fraction(1)
    if said.startswith("minus "):
        value = value_of(said[6:])
        return None if value is None else -value
    return Fraction(said) if re.fullmatch(r"\d+(?:\.\d+)?", said) else None


# ---------------------------------------------------------------- speaking
def rounded(value: Fraction, places: int) -> Fraction:
    """Half away from zero, as taught at school."""
    size = 10**places
    scaled = abs(value) * size
    result = Fraction(math.floor(scaled + Fraction(1, 2)), size)
    return -result if value < 0 else result


def shorten(value: Fraction) -> tuple[Fraction, bool]:
    """(what can be said, whether it had to be rounded): exact up to four decimals, else three figures that matter."""
    if rounded(value, 4) == value:
        return value, False
    if abs(value) >= 1:
        return rounded(value, 2), True
    places = 2 - math.floor(math.log10(abs(value)))
    return rounded(value, places), True


def number(value: Fraction | int) -> str:
    """12345.5 -> "12.345,5", with "minus" as a word."""
    value = Fraction(value)
    if value < 0:
        return f"minus {number(-value)}"
    whole = value.numerator // value.denominator
    for size, one, more in ((10**12, "eine Billion", "Billionen"), (10**9, "eine Milliarde", "Milliarden"), (10**6, "eine Million", "Millionen")):
        if whole >= size and value == whole and not whole % size and whole < 1000 * size:
            return count(whole // size, one, more)
    text = f"{whole:,}".replace(",", ".") if whole >= 10000 else str(whole)
    part = _plain(value - whole)
    return f"{text},{part[2:]}" if "." in part else text


def in_words(value: int) -> str:
    """The number written out: 1234 -> "eintausendzweihundertvierunddreißig"."""
    if value < 0:
        return f"minus {in_words(-value)}"
    if value < 20:
        return ONES[value]
    if value < 100:
        ten, one = divmod(value, 10)
        return TENS[ten] if not one else f"{'ein' if one == 1 else ONES[one]}und{TENS[ten]}"
    if value < 1000:
        many, rest = divmod(value, 100)
        return f"{'ein' if many == 1 else ONES[many]}hundert{in_words(rest) if rest else ''}"
    if value < 10**6:
        many, rest = divmod(value, 1000)
        lead = "ein" if many == 1 else re.sub(r"eins$", "ein", in_words(many))
        return f"{lead}tausend{in_words(rest) if rest else ''}"
    for size, one, more in ((10**12, "Billion", "Billionen"), (10**9, "Milliarde", "Milliarden"), (10**6, "Million", "Millionen")):
        if value >= size:
            many, rest = divmod(value, size)
            lead = f"eine {one}" if many == 1 else f"{in_words(many)} {more}"
            return f"{lead} {in_words(rest)}" if rest else lead
    return str(value)


def ordinal(value: int, ending: str = "en") -> str:
    """3 -> "dritten", 21 with ending "er" -> "einundzwanzigster"."""
    special = {1: "erst", 3: "dritt", 7: "siebt", 8: "acht"}
    if value < 20:
        return special.get(value, f"{ONES[value]}t") + ending
    rest = value % 100
    if 0 < rest < 20:
        return in_words(value - rest) + ordinal(rest, ending) if value > 100 else in_words(value) + "st" + ending
    return in_words(value) + "st" + ending


def year_text(year: int) -> str:
    """1987 is said "neunzehnhundert...", 2027 the voice reads well on its own."""
    if 1100 <= year < 2000:
        many, rest = divmod(year, 100)
        return f"{ONES[many]}hundert{in_words(rest) if rest else ''}"
    return str(year)


def day_text(day: date, *, ending: str = "en", year: bool = True) -> str:
    """ "dritten Mai 2027": behind "am", "der" or "vom" as the ending wants it."""
    return f"{ordinal(day.day, ending)} {MONTHS[day.month - 1]}" + (f" {year_text(day.year)}" if year else "")


def clock_text(moment: datetime) -> str:
    hour = "ein" if moment.hour == 1 else str(moment.hour)
    return f"{hour} Uhr" + (f" {moment.minute}" if moment.minute else "")


def count(many: int, one: str, more: str) -> str:
    """count(1, "ein Tag", "Tage") -> "ein Tag", count(3, ...) -> "3 Tage"."""
    return one if many == 1 else f"{number(many)} {more}"


def joined(parts: list[str], word: str = "und") -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} {word} {parts[-1]}" if parts else ""


def upper(text: str) -> str:
    return text[:1].upper() + text[1:]
