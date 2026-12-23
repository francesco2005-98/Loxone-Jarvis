"""Arithmetic as it is spoken. The words are read by a small parser, nothing is ever evaluated as code.

"15 Prozent von 80", "80 Euro plus 19 Prozent", "Wurzel aus 144", "3 mal Klammer auf 4 plus 5 Klammer zu", and with
a fresh result "und mal drei" or "davon die Hälfte".
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction

from .words import NUM, count, in_words, joined, normal, number, rounded, shorten, upper, value_of

ZERO = "Durch null lässt sich nicht teilen. Das war schon immer so."
TOO_BIG = "Das Ergebnis ist zu groß, um es vorzulesen."
_PARTS = {"halb": 2, "halbes": 2, "halbe": 2, "halber": 2, "hälfte": 2, "drittel": 3, "viertel": 4, "fünftel": 5, "sechstel": 6, "siebtel": 7,
          "achtel": 8, "neuntel": 9, "zehntel": 10, "zwanzigstel": 20, "hundertstel": 100, "tausendstel": 1000}
_TIMES = {"doppelte": 2, "dreifache": 3, "vierfache": 4, "fünffache": 5, "sechsfache": 6, "achtfache": 8, "zehnfache": 10, "hundertfache": 100}

# What a stretch of the sentence means and how it is said back.
_TOKENS = tuple((kind, re.compile(pattern + r"(?= |$)"), said) for kind, pattern, said in (
    ("part", rf"(?:(?P<n>\d+|ein(?:e|en)?) )?(?P<of>{'|'.join(_PARTS)})(?P<von> (?:von der|von dem|von|der|des|aus))?", None),
    ("part", r"die (?P<of>hälfte)(?P<von> (?:von der|von dem|von|aus))", None),
    ("times", rf"(?:das )?(?P<of>{'|'.join(_TIMES)}) von", None),
    ("num", r"\d+(?:\.\d+)?|ein(?= euro| cent| prozent)", None),
    ("(", r"klammer auf|offene klammer", "Klammer auf"),
    (")", r"klammer zu|geschlossene klammer", "Klammer zu"),
    ("%of", r"prozent (?:von|aus)(?: den| der)?", "Prozent von"),
    ("%", r"prozent", "Prozent"),
    ("+", r"plus|addiert mit|zuzüglich", "plus"),
    ("&", r"und", "und"),
    ("-", r"minus|abzüglich|weniger", "minus"),
    ("*", r"mal|multipliziert mit|x", "mal"),
    ("/", r"(?:geteilt|dividiert) durch|durch|geteilt", "geteilt durch"),
    ("sq", r"(?:hoch 2|zum quadrat|im quadrat|quadriert)", "zum Quadrat"),
    ("cube", r"zur 3\. potenz", "hoch 3"),
    ("^", r"hoch", "hoch"),
    ("sqrt", r"(?:die )?(?:quadrat)?wurzel (?:aus|von)", "Wurzel aus"),
    ("cbrt", r"(?:die )?(?:kubikwurzel|3\. wurzel) (?:aus|von)", "dritte Wurzel aus"),
    ("!", r"fakultät", "Fakultät"),
    ("euro", r"euro", "Euro"),
    ("cent", r"cent", "Cent"),
))
_LEAD = re.compile(r"^(?:(?P<ask>was|wie ?viel) (?:ist|sind|macht|machen|ergibt|ergeben|gibt|wird|wären|wäre)(?: das| es)?(?=$| )|rechne(?:n)?(?: (?:mir|mal|aus|du))*(?: was| wie viel)?|berechne(?: mir)?|"
                   r"was kommt (?:raus|heraus|dabei raus) (?:bei|wenn man)|ergebnis von|ich rechne) ?(?P<rest>.+)$")
_END = re.compile(r" (?:ist wie viel|sind wie viel|ist gleich|gleich|ergibt|macht|ist|sind|aus|macht wie viel|ergibt wie viel|macht das|rechnen)$")


class Impossible(Exception):
    """Understood, but there is no such number. The text is what Jarvis says."""


@dataclass
class Result:
    value: Fraction
    euro: bool = False
    exact: bool = True
    echo: str = ""


def money(value: Fraction) -> str:
    """95.2 -> "95 Euro 20", as prices are said."""
    value = rounded(value, 2)
    if value < 0:
        return f"minus {money(-value)}"
    euros, cents = divmod(int(value * 100), 100)
    if not euros and cents:
        return count(cents, "ein Cent", "Cent")
    return ("ein Euro" if euros == 1 else f"{number(euros)} Euro") + (f" und {count(cents, 'ein Cent', 'Cent')}" if 0 < cents < 10 else f" {cents}" if cents else "")


def say(result: Result) -> str:
    if result.euro:
        return money(result.value)
    if abs(result.value) >= 10**15:
        digits = str(abs(result.value.numerator // result.value.denominator))
        lead = rounded(Fraction(int(digits[:4]), 1000), 2)
        return f"rund {'minus ' if result.value < 0 else ''}{number(lead)} mal 10 hoch {len(digits) - 1}"
    value, cut = shorten(result.value)
    return f"rund {number(value)}" if cut or not result.exact else number(value)


# -------------------------------------------------------------------- parser
class _Parser:
    def __init__(self, tokens: list[tuple[str, Fraction | None]], und: bool):
        self.tokens, self.at, self.und, self.exact, self.operations = tokens, 0, und, True, 0

    def peek(self) -> str:
        return self.tokens[self.at][0] if self.at < len(self.tokens) else ""

    def take(self) -> tuple[str, Fraction | None]:
        token = self.tokens[self.at]
        self.at += 1
        return token

    def sum(self) -> tuple[Fraction, int]:
        value, unit = self.product()
        while (kind := self.peek()) in ("+", "-") or (kind == "&" and self.und):
            self.take()
            self.operations += 1
            start = self.at
            right, other = self.product(percent=True)
            if self.tokens[self.at - 1][0] == "%" and self.at - start == 2:
                right = value * right  # "80 plus 19 Prozent" adds 19 percent of 80.
            elif unit != other:
                if min(unit, other) != 0 or right.denominator != 1:
                    raise ValueError("units")
                unit = max(unit, other)  # "80 Euro plus 20" means twenty more euros.
            value = value + right if kind in "+&" else value - right
        return value, unit

    def product(self, percent: bool = False) -> tuple[Fraction, int]:
        value, unit = self.power(percent)
        while (kind := self.peek()) in ("*", "/", "%of"):
            if self.tokens[self.at - 1][0] == "%":
                raise ValueError("80 minus 19 percent times two can mean two things")
            self.take()
            self.operations += 1
            right, other = self.power()
            if kind == "/":
                if not right:
                    raise Impossible(ZERO)
                value, unit = value / right, unit - other
            else:
                value, unit = value * right / (100 if kind == "%of" else 1), unit + other
        if unit not in (0, 1):
            raise ValueError("units")
        return value, unit

    def power(self, percent: bool = False) -> tuple[Fraction, int]:
        value, unit = self.atom()
        raised = False
        while (kind := self.peek()) in ("sq", "cube", "^", "!", "%"):
            if kind == "%" and not percent and self.operations == 0 and self.at + 1 >= len(self.tokens):
                raise ValueError("a bare percentage is no calculation")
            self.take()
            if kind == "%":
                value = value / 100
                continue
            if unit or raised:
                raise ValueError("units, or a tower of powers that can be read two ways")
            self.operations += 1
            raised = True
            if kind == "!":
                if value.denominator != 1 or value < 0:
                    raise Impossible("Die Fakultät gibt es nur für ganze Zahlen ab null.")
                if value > 1000:
                    raise Impossible(TOO_BIG)
                value = Fraction(math.factorial(int(value)))
                continue
            value = self.raised(value, {"sq": Fraction(2), "cube": Fraction(3)}.get(kind) or self.atom()[0])
        return value, unit

    def raised(self, base: Fraction, exponent: Fraction) -> Fraction:
        if not base and exponent < 0:
            raise Impossible(ZERO)
        if exponent.denominator == 1:
            size = max(base.numerator.bit_length(), base.denominator.bit_length())
            if size * abs(exponent) > 20000:
                raise Impossible(TOO_BIG)
            return base ** int(exponent)
        if base < 0:
            raise Impossible("Das ergibt keine reelle Zahl.")
        self.exact = False
        try:
            return Fraction(float(base) ** float(exponent))
        except OverflowError:
            raise Impossible(TOO_BIG) from None

    def atom(self) -> tuple[Fraction, int]:
        if self.at >= len(self.tokens):
            raise ValueError("the sentence stops")
        kind, value = self.take()
        if kind == "-":
            value, unit = self.power()
            return -value, unit
        if kind == "(":
            value, unit = self.sum()
            if self.peek() == ")":
                self.take()
            elif self.peek():
                raise ValueError("a bracket stays open")
            return value, unit
        if kind in ("sqrt", "cbrt"):
            value, unit = self.atom()
            if unit:
                raise ValueError("units")
            self.operations += 1
            return self.root(value, 2 if kind == "sqrt" else 3), 0
        if kind == "of":  # "die Hälfte von", "das Doppelte von"
            right, unit = self.power()
            self.operations += 1
            return value * right, unit
        if kind != "num" or value is None:
            raise ValueError(f"{kind} is no number")
        if self.peek() == "cent":
            self.take()
            return value / 100, 1
        if self.peek() == "euro":
            self.take()
            # "3 Euro 50", "3 Euro und 50 Cent"
            nxt = [k for k, _ in self.tokens[self.at:self.at + 3]]
            if nxt[:1] == ["num"] and value.denominator == 1 and self.tokens[self.at][1] < 100:
                value += self.take()[1] / 100
                if self.peek() == "cent":
                    self.take()
            elif nxt == ["&", "num", "cent"]:
                self.take()
                value += self.take()[1] / 100
                self.take()
            return value, 1
        return value, 0

    def root(self, value: Fraction, degree: int) -> Fraction:
        if value < 0 and degree == 2:
            raise Impossible("Aus einer negativen Zahl gibt es keine reelle Wurzel.")
        sign, value = (-1 if value < 0 else 1), abs(value)
        if value >= 10**30:
            raise Impossible(TOO_BIG)
        parts = []
        for part in (value.numerator, value.denominator):
            near = round(float(part) ** (1 / degree))
            parts.append(next((n for n in (near - 1, near, near + 1) if n >= 0 and n**degree == part), None))
        if None not in parts:
            return sign * Fraction(parts[0], parts[1])
        self.exact = False
        return sign * Fraction(math.sqrt(value) if degree == 2 else float(value) ** (1 / 3))


def _tokens(text: str) -> tuple[list[tuple[str, Fraction | None]], str] | None:
    """The sentence as numbers and signs, with the words to say it back. None when any word is left over."""
    tokens: list[tuple[str, Fraction | None]] = []
    said: list[str] = []
    text = text.strip()
    while text:
        for kind, pattern, words in _TOKENS:
            if match := pattern.match(text):
                break
        else:
            return None
        if kind == "num":
            value = Fraction(1) if match[0].startswith("ein") else Fraction(match[0])
            tokens.append((kind, value))
            said.append(number(value) if len(match[0]) < 25 else "die Zahl")
        elif kind == "part":
            size = _PARTS[match["of"]]
            many = value_of(match.groupdict().get("n") or "ein")
            tokens.append(("of" if match["von"] else "num", many / size))
            said.append("die Hälfte von" if match["of"] == "hälfte" else
                        f"{match.groupdict().get('n') or 'ein'} {match['of'] if match['of'].startswith('halb') else upper(match['of'])}{' von' if match['von'] else ''}")
            if match["of"] == "hälfte" and not match["von"]:
                return None
        elif kind == "times":
            tokens.append(("of", Fraction(_TIMES[match["of"]])))
            said.append(f"das {upper(match['of'])} von")
        else:
            tokens.append((kind, None))
            said.append(words)
        text = text[match.end():].strip()
        if len(tokens) > 60:
            return None
    return tokens, " ".join(said)


def compute(text: str, *, und: bool = False) -> Result | None:
    """The value of a spoken expression. None when it is none, Impossible when it has no result."""
    found = _tokens(text)
    if found is None:
        return None
    tokens, echo = found
    parser = _Parser(tokens, und)
    try:
        value, unit = parser.sum()
    except ValueError:
        return None
    if parser.at != len(tokens) or not parser.operations:
        return None
    return Result(value, bool(unit), parser.exact, echo)


# ------------------------------------------------------------------- sentences
_COMMA = r"(?:\d+(?:\.\d+)?)"
_LISTED = rf"(?P<list>{_COMMA}(?: (?:und )?{_COMMA})+)"
_PLACES = {"eine nachkommastelle": 1, "eine stelle": 1, "eine kommastelle": 1, "ganze": 0, "ganze zahlen": 0, "eine ganze zahl": 0, "eine ganze": 0,
           "zehner": -1, "den zehner": -1, "hunderter": -2, "den hunderter": -2, "tausender": -3, "den tausender": -3}


def answer(text: str, last: Result | None = None) -> tuple[str, Result | None] | None:
    """(what to say, the result to go on with) for a sentence in normal form."""
    goes_on = bool(re.match(r"(?:und|dann|das|davon) ", text))
    text = re.sub(r"^wie ?viel trinkgeld (?=(?:sind|ist) )", "wie viel ", text)
    for part in (_special, _follow, _plain_sum) if goes_on else (_special, _plain_sum, _follow):
        try:
            found = part(text, last)
        except Impossible as exc:
            return str(exc), None
        if found is not None:
            return found
    return None


def _plain_sum(text: str, last: Result | None) -> tuple[str, Result] | None:
    text = _END.sub("", text)
    match = _LEAD.match(text)
    result = compute(_END.sub("", match["rest"]) if match else text, und=bool(match and match["ask"]))
    if result is None:
        return None
    return _spoken(result), result


def _spoken(result: Result) -> str:
    said = say(result)
    if result.echo.count(" ") > 12:
        return f"Das ergibt {said}."
    echo = re.sub(r"\b1 (?=Euro|Cent|Prozent)", "ein ", result.echo)
    if echo.startswith(("Wurzel", "dritte Wurzel")):
        echo = f"die {echo}"
    verb = "sind" if result.euro or "Prozent von" in echo else "ist" if re.match(r"(?:die|das) ", echo) else "ergibt"
    return f"{upper(echo)} {verb} {said}."


def _follow(text: str, last: Result | None) -> tuple[str, Result] | None:
    """ "Und mal drei", "davon die Hälfte", "davon 15 Prozent": it goes on with the number just said."""
    if last is None:
        return None
    text = re.sub(r"^(?:und |dann |jetzt |nun )*(?:(?:das ganze|das ergebnis|das|alles) )?(?:und )?(?:dann )?", "", _END.sub("", text))
    if not re.match(r"(?:plus|minus|mal|x|geteilt|dividiert|durch|hoch|zum quadrat|weniger|abzüglich|zuzüglich)\b", text):
        asked = _LEAD.match(text)
        if asked:
            text = asked["rest"]
        forms = ((r"(?:davon |daraus |und )*(?:die )?wurzel(?: davon| daraus)?", "wurzel aus {}"),
                 (r"(?:davon |und )*die hälfte(?: davon)?", "{} geteilt durch 2"),
                 (rf"(?:davon |und )*(?:das )?(?P<of>{'|'.join(_TIMES)})(?: davon)?", "{} mal {of}"),
                 (r"(?:davon |und )+(?P<p>\d+(?:\.\d+)?) prozent|(?P<q>\d+(?:\.\d+)?) prozent davon", "{p} prozent von {}"),
                 (rf"(?:davon |und )+(?P<part>ein (?:{'|'.join(_PARTS)}))|(?P<part2>ein (?:{'|'.join(_PARTS)})) davon", "{part} von {}"))
        for pattern, shape in forms:
            if match := re.fullmatch(pattern, text):
                got = match.groupdict()
                text = shape.replace("{}", "LAST").replace("{p}", got.get("p") or got.get("q") or "").replace(
                    "{of}", str(_TIMES.get(got.get("of") or "", ""))).replace("{part}", got.get("part") or got.get("part2") or "")
                break
        else:
            return None
    else:
        text = f"LAST {text}"
    before, _, after = text.partition("LAST")
    left, right = _tokens(before) if before.strip() else ([], ""), _tokens(after) if after.strip() else ([], "")
    if left is None or right is None:
        return None
    middle: list[tuple[str, Fraction | None]] = [("num", last.value)] + ([("euro", None)] if last.euro else [])
    parser = _Parser(left[0] + middle + right[0], False)
    try:
        value, unit = parser.sum()
    except ValueError:
        return None
    if parser.at != len(parser.tokens) or not parser.operations:
        return None
    result = Result(value, bool(unit), parser.exact and last.exact)
    return f"Das sind {say(result)}." if result.euro or "Prozent" in left[1] else f"Das ergibt {say(result)}.", result


def _special(text: str, last: Result | None) -> tuple[str, Result | None] | None:
    asked = _LEAD.match(text)
    body = asked["rest"] if asked else text
    # ------------------------------------------------- percentages
    if match := re.fullmatch(rf"wie ?viel prozent (?:sind|ist|wären) (?P<a>{NUM})(?: euro)? von (?P<b>{NUM})(?: euro)?", text) or \
            re.fullmatch(rf"(?P<a>{NUM})(?: euro)? von (?P<b>{NUM})(?: euro)? (?:sind|ist) wie ?viel prozent", text) or \
            re.fullmatch(rf"(?P<a>{NUM}) von (?P<b>{NUM}) in prozent", body):
        a, b = value_of(match["a"]), value_of(match["b"])
        if not b:
            raise Impossible(ZERO)
        result = Result(a / b * 100)
        return f"{upper(number(a))} von {number(b)} sind {say(result)} Prozent.", result
    if match := re.fullmatch(rf"(?P<b>{NUM}) (?:euro )?plus (?P<rate>7 prozent |19 prozent )?mehrwertsteuer", body):
        rate = 7 if (match["rate"] or "").startswith("7") else 19
        result = Result(value_of(match["b"]) * (100 + rate) / 100, euro=True)
        return f"Mit {rate} Prozent Mehrwertsteuer sind das {money(result.value)}.", result
    if match := re.fullmatch(rf"(?:(?P<p>{NUM}) prozent trinkgeld (?:auf|zu|bei|für) (?P<b>{NUM}) euro(?P<c> \d\d?)?|(?P<b2>{NUM}) euro(?P<c2> \d\d?)? (?:plus|mit|und) (?P<p2>{NUM}) prozent trinkgeld)", body):
        rate = value_of(match["p"] or match["p2"])
        bill = value_of(match["b"] or match["b2"]) + Fraction(int((match["c"] or match["c2"] or "0").strip()), 100)
        result = Result(bill * (100 + rate) / 100, euro=True)
        return f"{upper(number(rate))} Prozent Trinkgeld sind {money(bill * rate / 100)}, zusammen {money(result.value)}.", result
    if match := re.fullmatch(rf"(?:teile? |verteile? )?(?P<b>{NUM}) euro(?P<c> \d\d?)? (?:geteilt )?(?:durch|auf|unter|für) (?P<n>\d+) (?:personen|leute|köpfe|leuten|freunde|freunden|gäste)(?: aufteilen| aufgeteilt| teilen| auf)?", body):
        people = int(match["n"])
        if not people:
            raise Impossible(ZERO)
        bill = value_of(match["b"]) + Fraction(int((match["c"] or "0").strip()), 100)
        result = Result(bill / people, euro=True)
        exact = rounded(result.value, 2) == result.value
        return f"Das sind {'' if exact else 'gerundet '}{money(result.value)} pro Person.", result
    # --------------------------------------------------- rounding
    if match := re.fullmatch(rf"(?:runde |rund )(?P<n>{NUM}|das|es|das ergebnis)(?: (?:auf|ab|zur?) (?P<to>.+?))?(?: (?:runden|ab|auf))?", body):
        value = last.value if match["n"] in ("das", "es", "das ergebnis") and last else value_of(match["n"])
        if value is None:
            return None
        to = (match["to"] or "ganze").strip()
        places = _PLACES.get(to)
        if places is None and (many := re.fullmatch(r"(\d) (?:nachkommastellen|stellen|kommastellen)(?: (?:nach|hinter) dem komma)?", to)):
            places = int(many[1])
        if places is None:
            return None
        result = Result(rounded(value, places) if places >= 0 else rounded(value / 10**-places, 0) * 10**-places)
        return f"Gerundet sind das {number(result.value)}.", result
    # ---------------------------------------------- whole numbers
    if match := re.fullmatch(r"ist (?:die (?:zahl )?)?(?P<n>\d+) (?:eine )?primzahl|ist (?:die (?:zahl )?)?(?P<n2>\d+) prim", text):
        value = int(match["n"] or match["n2"])
        if value > 10**12:
            return None
        divisor = _divisor(value)
        if value < 2:
            return f"Nein, {number(value)} ist keine Primzahl.", None
        if divisor == value:
            return f"Ja, {number(value)} ist eine Primzahl.", None
        return f"Nein, {number(value)} ist {number(divisor)} mal {number(value // divisor)}.", None
    if match := re.fullmatch(r"ist (?:die (?:zahl )?)?(?P<a>\d+) (?:glatt |ohne rest )?durch (?P<b>\d+) (?:glatt |ohne rest )?teilbar", text):
        a, b = int(match["a"]), int(match["b"])
        if not b:
            raise Impossible(ZERO)
        rest = a % b
        return (f"Ja, {number(a)} geteilt durch {number(b)} ist genau {number(a // b)}." if not rest
                else f"Nein, es bleibt ein Rest von {number(rest)}."), None
    if match := re.fullmatch(r"(?:der )?rest (?:von|bei|aus) (?P<a>\d+) (?:geteilt )?durch (?P<b>\d+)|(?P<a2>\d+) (?:geteilt )?durch (?P<b2>\d+) mit rest|(?P<a3>\d+) modulo (?P<b3>\d+)", body):
        a, b = (int(next(match[f"{k}{i}"] for i in ("", "2", "3") if match[f"{k}{i}"])) for k in "ab")
        if not b:
            raise Impossible(ZERO)
        return f"{upper(number(a))} geteilt durch {number(b)} sind {number(a // b)}, Rest {number(a % b)}.", Result(Fraction(a % b))
    if match := re.fullmatch(r"(?:die )?quersumme (?:von|aus|der zahl) (?P<n>\d+)", body):
        total = sum(int(d) for d in match["n"])
        return f"Die Quersumme ist {number(total)}.", Result(Fraction(total))
    if match := re.fullmatch(rf"(?:der |das |den )?(?P<what>größte[rn]? gemeinsame[rn]? teiler|ggt|kleinste[sn]? gemeinsame[sn]? vielfache[sn]?|kgv) (?:von|aus) (?P<a>\d+) und (?P<b>\d+)", body):
        a, b = int(match["a"]), int(match["b"])
        if not a or not b:
            return None
        divisor = match["what"].startswith(("größt", "ggt"))
        value = math.gcd(a, b) if divisor else math.lcm(a, b)
        return f"{'Der größte gemeinsame Teiler' if divisor else 'Das kleinste gemeinsame Vielfache'} ist {number(value)}.", Result(Fraction(value))
    if match := re.fullmatch(r"(?:was sind |welche sind |nenne? (?:mir )?)?(?:die |alle )?teiler von (?P<n>\d+)|durch welche zahlen ist (?P<n2>\d+) teilbar", text):
        value = int(match["n"] or match["n2"])
        if not 0 < value <= 100000:
            return None
        found = [d for d in range(1, value + 1) if value % d == 0]
        if len(found) > 16:
            return f"{upper(number(value))} hat {len(found)} Teiler, das wären zu viele zum Vorlesen.", None
        return f"Die Teiler von {number(value)} sind {joined([number(d) for d in found])}." if len(found) > 1 else "Die Eins hat nur sich selbst als Teiler.", None
    if match := re.fullmatch(rf"(?:der |den )?(?P<what>durchschnitt|mittelwert|summe|die summe) (?:von|aus|der zahlen) {_LISTED}", body):
        values = [Fraction(n) for n in re.findall(_COMMA, match["list"])]
        mean = "summe" not in match["what"]
        result = Result(sum(values) / (len(values) if mean else 1))
        return f"{'Der Durchschnitt' if mean else 'Die Summe'} ist {say(result)}.", result
    # ------------------------------------------------ travelling
    if match := re.fullmatch(rf"wie lange (?:brauche ich|brauchen wir|braucht man|dauert es|dauern|fahre ich|fahren wir|fährt man)(?: es)? (?:für )?(?P<way>{NUM}) (?:kilometer|km) (?:bei|mit) (?:durchschnittlich |konstant |einem schnitt von )?(?P<v>{NUM}) (?:kilometern?|km)?(?: ?pro stunde| in der stunde|h|stundenkilometern?)?", text):
        speed = value_of(match["v"])
        if speed <= 0:
            raise Impossible("Ohne Bewegung kommt man leider nie an.")
        minutes = int(rounded(value_of(match["way"]) / speed * 60, 0))
        hours, rest = divmod(minutes, 60)
        parts = ([count(hours, "eine Stunde", "Stunden")] if hours else []) + ([count(rest, "eine Minute", "Minuten")] if rest or not hours else [])
        return f"Bei {number(speed)} Kilometern pro Stunde sind das {' und '.join(parts)}, ohne Pausen gerechnet.", None
    # ------------------------------------------------ written out
    if match := re.fullmatch(r"(?:schreibe? |sage? |lies |was ist |wie schreibt man |wie heißt )(?:die (?:zahl )?)?(?P<n>\d+) (?:in worten|als wort|ausgeschrieben)", text):
        value = int(match["n"])
        return (f"{upper(number(value))} heißt ausgeschrieben: {in_words(value)}.", None) if value < 10**15 else None
    return None


def _divisor(value: int) -> int:
    """The smallest divisor above one."""
    if value % 2 == 0:
        return 2
    step = 3
    while step * step <= value:
        if value % step == 0:
            return step
        step += 2
    return value


__all__ = ["Result", "answer", "compute", "money", "normal"]
