"""Spelling, spelling alphabets, Roman numerals and counting letters."""

from __future__ import annotations

import re

from .words import count, number, upper

NATO = dict(zip("abcdefghijklmnopqrstuvwxyz", (
    "Alfa", "Bravo", "Charlie", "Delta", "Echo", "Foxtrott", "Golf", "Hotel", "India", "Juliett", "Kilo", "Lima", "Mike", "November", "Oscar",
    "Papa", "Quebec", "Romeo", "Sierra", "Tango", "Uniform", "Victor", "Whiskey", "X-Ray", "Yankee", "Zulu"), strict=True))
# The table everybody knows, in the wording after the war; the towns are those of DIN 5009 from 2022.
GERMAN = dict(zip("abcdefghijklmnopqrstuvwxyzäöüß", (
    "Anton", "Berta", "Cäsar", "Dora", "Emil", "Friedrich", "Gustav", "Heinrich", "Ida", "Julius", "Kaufmann", "Ludwig", "Martha", "Nordpol",
    "Otto", "Paula", "Quelle", "Richard", "Samuel", "Theodor", "Ulrich", "Viktor", "Wilhelm", "Xanthippe", "Ypsilon", "Zacharias",
    "Ärger", "Ökonom", "Übermut", "Eszett"), strict=True))
TOWNS = dict(zip("abcdefghijklmnopqrstuvwxyzäöüß", (
    "Aachen", "Berlin", "Chemnitz", "Düsseldorf", "Essen", "Frankfurt", "Goslar", "Hamburg", "Ingelheim", "Jena", "Köln", "Leipzig", "München", "Nürnberg",
    "Offenbach", "Potsdam", "Quickborn", "Rostock", "Salzwedel", "Tübingen", "Unna", "Völklingen", "Wuppertal", "Xanten", "Ypsilon", "Zwickau",
    "Umlaut Aachen", "Umlaut Offenbach", "Umlaut Unna", "Eszett"), strict=True))
_ROMAN = ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))
_TABLE = r"(?: (?:mit|nach|in|im)(?: (?:dem|der))? (?P<table>nato|internationale[nrms]?|deutsche[nrms]?|postalische[nrms]?|städte|din)(?:-| )?(?:alphabet|buchstabiertafel|tafel|buchstabieralphabet|buchstabier alphabet|namen)?)?"
_WORD = r"(?P<w>[a-zäöüßé][a-zäöüßé-]{0,39})"
_SPELL = re.compile(rf"(?:buchstabiere?|buchstabier)(?: (?:mir|uns))?(?: (?:das wort|den namen|die stadt|den ort|das))? {_WORD}{_TABLE}|wie (?:buchstabiert man|wird) (?:das wort |den namen |der name )?(?P<w2>[a-zäöüßé][a-zäöüßé-]{{0,39}})(?: buchstabiert)?(?P<rest> .+)?")
_LETTER = re.compile(r"(?:was ist|wie (?:heißt|sagt man|ist)|was heißt) (?:der buchstabe |das )?(?P<l>[a-zäöüß])(?: wie)? (?:im|in|nach)(?: der| dem)? (?P<table>nato|deutschen?|internationalen?|städte)(?:-| )?(?:alphabet|buchstabiertafel|tafel|buchstabieralphabet)")
_COUNT = re.compile(rf"wie ?viele buchstaben (?:hat|haben|sind in)(?: das wort| der name| dem wort)? {_WORD}")
_TIMES = re.compile(rf"wie (?:oft|viele) (?:kommt|ist|steht|kommen)? ?(?:der buchstabe |ein |das )?(?P<l>[a-zäöüß])(?:s)? (?:in|im)(?: dem)?(?: wort)? {_WORD}(?: vor)?|wie ?viele (?P<l2>[a-zäöüß])(?:s)? (?:sind in|hat|stecken in)(?: dem wort| das wort)? (?P<w2>[a-zäöüßé-]{{1,40}})")
_BACK = re.compile(rf"(?:(?:was ist|was heißt|wie heißt|sage?|lies|wie klingt)(?: mir)? )?(?:das wort )?{_WORD} rückwärts(?: buchstabiert| gelesen)?|(?:buchstabiere?|sage?|lies) (?:mir )?(?:das wort )?rückwärts (?P<w2>[a-zäöüßé-]{{1,40}})")
_TO_ROMAN = re.compile(r"(?:(?:was ist|wie schreibt man|wie heißt|schreibe?|sage?|wandle?|wie lautet)(?: die (?:zahl )?)? ?)?(?:die )?(?P<n>\d+) (?:in römischen zahlen|(?:auf |als )?römisch(?:e zahl)?|in römischen ziffern|mit römischen ziffern)(?: um)?")
_FROM_ROMAN = re.compile(r"(?:was (?:ist|bedeutet|heißt)|welche zahl ist|wie ?viel ist)(?: die)? (?:römische (?:zahl|ziffer) |römisch )(?P<r>[mdclxvi](?: ?[mdclxvi])*)")
_BASE = re.compile(r"(?:(?:was ist|wie schreibt man|wandle?|rechne)(?: die zahl)? )?(?P<n>\d+) (?:in|im|als) (?P<b>binär|binärsystem|binärzahl|dualsystem|hexadezimal|hexadezimalsystem|hexadezimalzahl)(?: um)?|(?:was ist |wie ?viel ist )?(?P<n2>[01]+) (?:aus dem )?binär(?:system)? in dezimal")
_NOT_SPELLED = {"mir", "uns", "das", "wort", "den", "es", "mal", "rückwärts", "etwas", "was", "richtig"}


def roman(value: int) -> str:
    out = ""
    for size, sign in _ROMAN:
        while value >= size:
            out, value = out + sign, value - size
    return out


def from_roman(text: str) -> int | None:
    text = text.upper().replace(" ", "")
    value, rest = 0, text
    for size, sign in _ROMAN:
        while rest.startswith(sign):
            value, rest = value + size, rest[len(sign):]
    return value if not rest and value and roman(value) == text else None


def _spelled(word: str, table: dict[str, str] | None = None) -> str:
    names = []
    for letter in word:
        if letter == "-":
            names.append("Bindestrich")
        elif table:
            plain = {"é": "e"} | ({} if "ä" in table else {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
            names += [table[c] for c in plain.get(letter, letter)]
        else:
            names.append("Eszett" if letter == "ß" else "E mit Akzent" if letter == "é" else letter.upper())
    return ", ".join(names)


def _table(said: str | None) -> dict[str, str] | None:
    if not said:
        return None
    return NATO if said.startswith(("nato", "internat")) else TOWNS if said.startswith(("städte", "din")) else GERMAN


def answer(text: str, capitals: dict[str, str]) -> str | None:
    """capitals: how the words of the sentence were written, to say a name back with its capital."""
    shown = lambda word: capitals.get(word, upper(word))  # noqa: E731
    if match := _LETTER.fullmatch(text):
        letter, table = match["l"], _table(match["table"])
        name = table.get(letter)
        return f"{letter.upper()} wie {name}." if name else None
    if match := _BACK.fullmatch(text):
        word = match["w"] or match["w2"]
        if word in _NOT_SPELLED or len(word) < 2:
            return None
        back = word[::-1]
        if back == word:
            return f"{shown(word)} bleibt rückwärts {shown(word)}. Ein Palindrom."
        return f"Rückwärts sind das die Buchstaben {_spelled(back)}."
    if match := _SPELL.fullmatch(text):
        word, tail = match["w"] or match["w2"], match["rest"] or ""
        found = re.fullmatch(_TABLE, tail) if tail else None
        if word in _NOT_SPELLED or (tail and not found):
            return None
        return f"{shown(word)}: {_spelled(word, _table(match['table'] or (found and found['table'])))}."
    if match := _COUNT.fullmatch(text):
        word = match["w"]
        if word == "alphabet" and re.search(r"hat das alphabet", text):
            return None
        many = sum(c.isalpha() for c in word)
        return f"{shown(word)} hat {count(many, 'einen Buchstaben', 'Buchstaben')}."
    if text in ("wie viele buchstaben hat das alphabet", "wie viele buchstaben hat das deutsche alphabet"):
        return "26, dazu im Deutschen die drei Umlaute und das Eszett."
    if match := _TIMES.fullmatch(text):
        letter, word = match["l"] or match["l2"], match["w"] or match["w2"]
        many = word.count(letter)
        times = "gar nicht" if not many else "einmal" if many == 1 else f"{number(many)} Mal"
        return f"Das {'Eszett' if letter == 'ß' else letter.upper()} kommt in {shown(word)} {times} vor."
    if match := _TO_ROMAN.fullmatch(text):
        value = int(match["n"])
        if not 1 <= value <= 3999:
            return "Römische Zahlen reichen von 1 bis 3999."
        return f"{number(value)} schreibt man römisch {', '.join(roman(value))}."
    if match := _FROM_ROMAN.fullmatch(text):
        value = from_roman(match["r"])
        return f"Das ist {number(value)}." if value else "So wird keine römische Zahl geschrieben."
    if match := _BASE.fullmatch(text):
        if match["n2"]:
            return f"Das ist {number(int(match['n2'], 2))}." if len(match["n2"]) <= 40 else None
        value = int(match["n"])
        if value > 65535:
            return None
        if match["b"].startswith("hexa"):
            return f"{number(value)} ist hexadezimal {', '.join(f'{value:X}')}."
        return f"{number(value)} ist binär {', '.join(f'{value:b}')}."
    return None

