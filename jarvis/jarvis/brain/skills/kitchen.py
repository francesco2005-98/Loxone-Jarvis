"""Cooking and brewing times with the offer of a timer, portions, and oven settings."""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from .words import NUM, number, upper, value_of


@dataclass(frozen=True)
class Offer:
    """A timer that starts after a yes. label is said when it rings: "die Zeit für {label} ist um"."""

    seconds: int
    label: str


# name -> (spoken forms, sentence, minutes for the timer, label)
_COOK: tuple[tuple[str, str, float, str], ...] = (
    (r"(?:ein |das |die )?(?:weiche[sn]?|weichgekochte[sn]?|frühstücks)(?: |-)?(?:ei(?:er)?|frühstücksei(?:er)?)", "Ein weiches Ei braucht etwa 5 Minuten, gerechnet ab dem kochenden Wasser.", 5, "das Ei"),
    (r"(?:ein |das |die )?(?:wachsweiche[sn]?|mittelweiche[sn]?) ei(?:er)?", "Ein wachsweiches Ei braucht etwa 7 Minuten, gerechnet ab dem kochenden Wasser.", 7, "das Ei"),
    (r"(?:ein |das |die )?(?:harte[sn]?|hartgekochte[sn]?|hart gekochte[sn]?) ei(?:er)?", "Ein hartes Ei braucht etwa 10 Minuten, gerechnet ab dem kochenden Wasser.", 10, "das Ei"),
    (r"(?:ein |das |die )?(?:ei(?:er)?|frühstücksei(?:er)?)", "Weich etwa 5 Minuten, wachsweich 7 und hart 10, gerechnet ab dem kochenden Wasser.", 0, ""),
    (r"(?:den |der )?(?:schwarztee|schwarze[rn]? tee|earl grey|darjeeling)", "Schwarzer Tee zieht 3 bis 4 Minuten.", 3, "den Tee"),
    (r"(?:den |der )?(?:grüntee|grüne[rn]? tee)", "Grüner Tee zieht 2 bis 3 Minuten, bei 70 bis 80 Grad.", 2, "den Tee"),
    (r"(?:den |der )?(?:weiße[rn]? tee|weißtee)", "Weißer Tee zieht 2 bis 3 Minuten, bei etwa 80 Grad.", 2, "den Tee"),
    (r"(?:den |der )?(?:kräutertee|pfefferminztee|kamillentee|fencheltee|salbeitee|minztee)", "Kräutertee zieht 8 bis 10 Minuten, am besten zugedeckt.", 8, "den Tee"),
    (r"(?:den |der )?(?:früchtetee|hagebuttentee)", "Früchtetee zieht 8 bis 10 Minuten.", 8, "den Tee"),
    (r"(?:den |der )?(?:rooibostee|rooibos|rotbuschtee)", "Rooibos zieht 6 bis 8 Minuten.", 6, "den Tee"),
    (r"(?:den |der |ein )?tee", "Schwarzer Tee 3 bis 4 Minuten, grüner 2 bis 3, Kräuter- und Früchtetee 8 bis 10.", 0, ""),
    (r"(?:die )?(?:spaghetti|spagetti)", "Spaghetti brauchen 8 bis 10 Minuten. Am genauesten ist die Zeit auf der Packung.", 9, "die Spaghetti"),
    (r"(?:die )?(?:nudeln|pasta|penne|fusilli|makkaroni|farfalle|rigatoni|tagliatelle)", "Getrocknete Nudeln brauchen je nach Sorte 8 bis 12 Minuten, frische nur 2 bis 4. Am genauesten ist die Zeit auf der Packung.", 10, "die Nudeln"),
    (r"(?:den |der )?(?:basmatireis|basmati|jasminreis|duftreis)", "Basmatireis braucht etwa 12 Minuten und danach 5 Minuten Ruhe bei geschlossenem Deckel.", 12, "den Reis"),
    (r"(?:den |der )?(?:naturreis|vollkornreis|braune[rn]? reis)", "Naturreis braucht 35 bis 40 Minuten.", 35, "den Reis"),
    (r"(?:den |der )?(?:risotto|risottoreis)", "Risotto braucht etwa 18 bis 20 Minuten unter Rühren.", 18, "das Risotto"),
    (r"(?:den |der )?(?:reis|langkornreis|parboiled reis)", "Weißer Reis braucht 15 bis 20 Minuten, Basmati nur etwa 12.", 15, "den Reis"),
    (r"(?:die )?(?:salzkartoffeln|geschälte[n]? kartoffeln)", "Salzkartoffeln brauchen etwa 20 Minuten.", 20, "die Kartoffeln"),
    (r"(?:die )?(?:pellkartoffeln|kartoffeln)", "Kartoffeln brauchen je nach Größe 20 bis 25 Minuten. Gar sind sie, wenn die Gabel leicht hineingleitet.", 20, "die Kartoffeln"),
    (r"(?:den |der )?(?:brokkoli|broccoli)", "Brokkoliröschen brauchen 4 bis 6 Minuten.", 5, "den Brokkoli"),
    (r"(?:den |der )?blumenkohl", "Blumenkohlröschen brauchen 8 bis 10 Minuten, ein ganzer Kopf etwa 20.", 8, "den Blumenkohl"),
    (r"(?:den |der )?rosenkohl", "Rosenkohl braucht 10 bis 15 Minuten.", 10, "den Rosenkohl"),
    (r"(?:die )?(?:möhren|karotten|mohrrüben)", "Möhren in Scheiben brauchen 8 bis 10 Minuten.", 8, "die Möhren"),
    (r"(?:die )?(?:grünen? )?bohnen", "Grüne Bohnen brauchen mindestens 10 Minuten. Roh sind sie giftig.", 10, "die Bohnen"),
    (r"(?:den |der )?(?:weißen |weißer )?spargel", "Weißer Spargel braucht 12 bis 15 Minuten, grüner 6 bis 8.", 12, "den Spargel"),
    (r"(?:den |der )?grüne[rn]? spargel", "Grüner Spargel braucht 6 bis 8 Minuten.", 6, "den Spargel"),
    (r"(?:die |den )?(?:maiskolben|mais)", "Maiskolben brauchen etwa 15 Minuten, vorgekochte 5.", 15, "den Mais"),
    (r"(?:die )?rote[n]? linsen", "Rote Linsen brauchen 10 bis 12 Minuten.", 10, "die Linsen"),
    (r"(?:die )?linsen", "Rote Linsen brauchen 10 bis 12 Minuten, braune und Tellerlinsen 30 bis 45.", 0, ""),
    (r"(?:den |das |der )?(?:couscous|kuskus)", "Couscous quillt etwa 5 Minuten im heißen Wasser.", 5, "den Couscous"),
    (r"(?:das |die )?quinoa", "Quinoa braucht etwa 15 Minuten. Vorher gut waschen.", 15, "das Quinoa"),
    (r"(?:den |der |das )?bulgur", "Bulgur braucht 10 bis 15 Minuten.", 10, "den Bulgur"),
    (r"(?:die )?(?:wiener|würstchen|wiener würstchen|bockwürste|frankfurter)", "Würstchen ziehen 8 bis 10 Minuten in heißem Wasser. Es darf nicht kochen, sonst platzen sie.", 8, "die Würstchen"),
)
_TIME = (r"wie lange (?:muss|müssen|soll|sollen|sollte|sollten|darf|dürfen|braucht|brauchen|kocht|kochen|zieht|ziehen)(?: man| ich| wir)? (?P<what>.+?)(?: (?:im wasser |im topf )?(?:kochen|ziehen|garen|quellen|ziehen lassen|kochen lassen|zum kochen|bis (?:er|sie|es) gar (?:ist|sind)))?",
         r"(?:kochzeit|garzeit|ziehzeit|ziehdauer)(?: von| für)? (?P<what>.+)", r"wie ist die (?:kochzeit|garzeit|ziehzeit)(?: von| für) (?P<what>.+)")
_TEMP = re.compile(r"(?:wie heiß|wie warm|bei wie ?viel grad|bei welcher temperatur) (?:muss|soll|sollte|darf)?(?: das)? ?(?:wasser )?(?:für |zieht |brüht man |kocht man )?(?:den |einen )?(?P<tea>grün(?:er|en)? ?tee|schwarz(?:er|en)? ?tee|weiß(?:er|en)? ?tee|kräutertee|früchtetee)(?: (?:sein|aufgießen|ziehen|aufbrühen))?")
_PORTION = {
    "nudeln": ("Nudeln", 100, 125, "getrocknet, als Hauptgericht"), "pasta": ("Pasta", 100, 125, "getrocknet, als Hauptgericht"),
    "spaghetti": ("Spaghetti", 100, 125, "getrocknet, als Hauptgericht"), "reis": ("Reis", 60, 80, "ungekocht, als Beilage"),
    "kartoffeln": ("Kartoffeln", 200, 250, "als Beilage"), "gemüse": ("Gemüse", 200, 250, "als Beilage"), "fleisch": ("Fleisch", 150, 200, "ohne Knochen"),
    "fisch": ("Fisch", 150, 200, "als Filet"), "couscous": ("Couscous", 60, 80, "ungekocht, als Beilage"), "spargel": ("Spargel", 400, 500, "ungeschält, als Hauptgericht"),
    "linsen": ("Linsen", 60, 80, "ungekocht, als Beilage"), "hackfleisch": ("Hackfleisch", 125, 150, "roh gewogen"),
}
_PER_HEAD = re.compile(rf"wie ?viel(?:e)?(?: gramm)? (?P<what>{'|'.join(_PORTION)}) (?:braucht man |brauche ich |brauchen wir |rechnet man |koche ich |nehme ich |muss ich kochen |muss ich )?(?:(?:pro|je) (?:person|kopf|portion)|für (?P<n>\d+|ein(?:e|en)?) (?:personen|person|leute|portionen|portion|erwachsene))(?: (?:kochen|nehmen|rechnen|einplanen))?")
_COFFEE = re.compile(r"wie ?viel(?:e)? (?:gramm )?(?:kaffee|kaffeepulver|gramm kaffee)(?: brauche ich| braucht man| nehme ich| nimmt man)? (?:für|auf) (?:(?P<cups>\d+|eine) tassen?|(?P<l>\d+(?:\.\d+)?|einen(?: halben)?|ein(?: halber)?) liter)(?: (?:wasser|kaffee))?")
_UNIT = r"(?P<unit>gramm|g|kilogramm|kilo|kg|milliliter|ml|liter|l|deziliter|zentiliter|eier|ei|esslöffel|teelöffel|tassen|tasse|becher|stück|scheiben|päckchen|prisen|dosen|dose|zehen|knollen|zwiebeln)"
_SCALE = (
    re.compile(rf"(?:rechne?|wandle?)(?: mir)? (?P<n>{NUM}) {_UNIT}(?: (?P<what>[a-zäöüß]+))? (?:von|für) (?P<a>\d+|eine[r]?) (?:personen |person |portionen |leuten |leute )?(?:auf|zu|für) (?P<b>\d+|eine) (?:personen|person|portionen|leute|portion)(?: um)?"),
    re.compile(rf"(?:(?:wenn )?(?:das |ein )?rezept (?:ist )?für (?P<a>\d+) (?:personen|portionen|leute)(?: ist)?|(?:für|bei) (?P<a2>\d+) (?:personen|portionen|leute|leuten)) (?:braucht man |nimmt man |sind es |sind |brauche ich |steht da )?(?P<n>{NUM}) {_UNIT}(?: (?P<what>[a-zäöüß]+))? (?:und )?(?:(?:wie viel|wie viele)(?: \w+){{0,4}} )?(?:für|bei) (?P<b>\d+)(?: (?:personen|portionen|leute|leuten))?(?: (?:brauche ich|braucht man|sind das|ist das))?"),
    re.compile(rf"(?P<n>{NUM}) {_UNIT}(?: (?P<what>[a-zäöüß]+))? (?:sind |reichen |reicht |ist )?für (?P<a>\d+) (?:personen|portionen|leute) (?:und )?(?:wie viel(?:e)?|was) (?:sind es |sind das |ist das |brauche ich |braucht man |brauchen wir )?für (?P<b>\d+)(?: (?:personen|portionen|leute))?(?: (?:brauche ich|braucht man))?"),
)
_UNITS_SAID = {"g": "Gramm", "gramm": "Gramm", "kilogramm": "Kilogramm", "kilo": "Kilo", "kg": "Kilogramm", "ml": "Milliliter", "milliliter": "Milliliter", "l": "Liter", "liter": "Liter",
               "deziliter": "Deziliter", "zentiliter": "Zentiliter", "ei": "Eier", "esslöffel": "Esslöffel", "teelöffel": "Teelöffel", "tasse": "Tassen", "becher": "Becher", "stück": "Stück",
               "päckchen": "Päckchen", "dose": "Dosen"}
_FAN = re.compile(r"(?:(?:wie ?viel(?: grad)?|was) (?:sind|ist|wären) )?(?P<t>\d{2,3}) grad (?:bei )?(?:ober ?-? ?(?:und )?/? ?unterhitze|oberhitze|ober- und unterhitze) (?:in|bei|als|sind wie viel(?: grad)?(?: bei| in)?|auf) (?:umluft|heißluft)|"
                  r"(?:(?:wie ?viel(?: grad)?|was) (?:sind|ist|wären) )?(?P<t2>\d{2,3}) grad (?:bei )?(?:umluft|heißluft) (?:in|bei|als|sind wie viel(?: grad)?(?: bei| in)?|auf) (?:ober ?-? ?(?:und )?/? ?unterhitze|oberhitze|ober- und unterhitze)")
_GAS = re.compile(r"(?:(?:wie ?viel|was|welche temperatur) (?:ist|sind|entspricht|bedeutet) )?(?:gasherd |gas |gasofen )?(?:stufe |gasherdstufe |gasstufe )(?P<s>[1-8])(?: (?:beim|am|im|bei einem) (?:gasherd|gasofen|gas))?(?: in(?: grad)?(?: celsius)?| grad)?(?: grad)?|"
                  r"(?:welche|was für eine) (?:gasherdstufe|gasstufe|stufe (?:beim|am) gasherd) (?:ist|sind|entspricht)(?: bei)? (?P<t>\d{3}) grad|(?P<t2>\d{3}) grad (?:in|als) (?:gasherdstufe|gasstufe|stufe (?:beim|am) gasherd)")
_GAS_STEPS = ((1, 160), (2, 180), (3, 200), (4, 220), (5, 240), (6, 260))


def _head(said: str | None) -> int:
    return int(said) if said and said.isdigit() else 1


def answer(text: str) -> tuple[str, Offer | None] | None:
    for pattern in _TIME:
        if match := re.fullmatch(pattern, text):
            what = match["what"].strip()
            for names, sentence, minutes, label in _COOK:
                if re.fullmatch(names, what):
                    return sentence, Offer(int(minutes * 60), label) if minutes else None
            return None
    if match := _TEMP.fullmatch(text):
        tea = match["tea"]
        return ("Grüner Tee mag 70 bis 80 Grad, sonst wird er bitter. Also das kochende Wasser erst einige Minuten abkühlen lassen." if tea.startswith("grün")
                else "Weißer Tee mag etwa 80 Grad." if tea.startswith("weiß") else "Dafür darf das Wasser sprudelnd kochen."), None
    if match := _PER_HEAD.fullmatch(text):
        name, low, high, how = _PORTION[match["what"]]
        heads = _head(match["n"]) if match["n"] else 1
        if not 1 <= heads <= 200:
            return None
        lead = f"Rund {_weights(low * heads, high * heads)}" if match["n"] else f"Rund {low} bis {high} Gramm pro Person"
        return f"{lead}, {how}.", None
    if match := _COFFEE.fullmatch(text):
        if match["cups"]:
            cups = _head(match["cups"])
            return (f"Rund {number(Fraction(15, 2) * cups)} Gramm für {'eine Tasse' if cups == 1 else f'{cups} Tassen'} zu 125 Millilitern. Die Faustregel sind 60 Gramm je Liter.", None) if 1 <= cups <= 100 else None
        litres = Fraction(1, 2) if "halb" in match["l"] else Fraction(match["l"]) if match["l"][0].isdigit() else Fraction(1)
        return f"Rund {number(60 * litres)} Gramm. Die Faustregel sind 60 Gramm je Liter.", None
    for pattern in _SCALE:
        if match := pattern.fullmatch(text):
            return _scaled(match)
    if match := _FAN.fullmatch(text):
        given = int(match["t"] or match["t2"])
        if not 80 <= given <= 300:
            return None
        if match["t"]:
            return f"{given} Grad Ober- und Unterhitze sind etwa {given - 20} Grad Umluft.", None
        return f"{given} Grad Umluft sind etwa {given + 20} Grad Ober- und Unterhitze.", None
    if match := _GAS.fullmatch(text):
        if match["s"]:
            if "gas" not in text:
                return None  # "Stufe 2" alone may be a fan of the house.
            degrees = dict(_GAS_STEPS).get(int(match["s"]))
            return (f"Gasherd Stufe {match['s']} sind ungefähr {degrees} Grad. Genau steht es in der Anleitung des Herds.", None) if degrees else None
        given = int(match["t"] or match["t2"])
        if not 150 <= given <= 270:
            return None
        step = min(_GAS_STEPS, key=lambda s: abs(s[1] - given))[0]
        return f"{given} Grad sind beim Gasherd ungefähr Stufe {step}. Genau steht es in der Anleitung des Herds.", None
    return None


def _weights(low: int, high: int) -> str:
    if low >= 1000:
        return f"{number(Fraction(low, 1000))} bis {number(Fraction(high, 1000))} Kilo"
    return f"{low} bis {high} Gramm" if high < 1000 else f"{low} Gramm bis {number(Fraction(high, 1000))} Kilo"


def _scaled(match: re.Match) -> tuple[str, None] | None:
    groups = match.groupdict()
    before, after = _head(groups.get("a") or groups.get("a2")), _head(groups["b"])
    amount = value_of(groups["n"])
    if not amount or amount <= 0 or not before or not after or before > 500 or after > 500:
        return None
    result = amount * after / before
    near = Fraction(round(result * 4), 4) if result < 20 else Fraction(round(result))
    unit = _UNITS_SAID.get(groups["unit"], upper(groups["unit"]))
    what = f" {upper(groups['what'])}" if groups.get("what") and groups["what"] not in ("und", "wie") else ""
    if not near:
        return None
    if near == 1:
        unit = {"Eier": "Ei", "Tassen": "Tasse", "Dosen": "Dose", "Scheiben": "Scheibe", "Prisen": "Prise", "Zehen": "Zehe", "Knollen": "Knolle", "Zwiebeln": "Zwiebel"}.get(unit, unit)
    said = {Fraction(1): "Eine" if unit in ("Tasse", "Dose", "Scheibe", "Prise", "Zehe", "Knolle", "Zwiebel") else "Ein"}.get(near, number(near))
    return f"{'' if near == result else 'Rund '}{said if near == result or near != 1 else said.lower()} {unit}{what} für {'eine Person' if after == 1 else f'{after} Personen'}.", None
