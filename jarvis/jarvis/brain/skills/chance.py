"""Dice, coins, random numbers and picking one of several, only where a decision is clearly asked for."""

from __future__ import annotations

import random
import re

from .words import NUM, in_words, joined, number, upper, value_of

_COIN = re.compile(r"(?:wirf|werfe?|schnipp|schnipse?)(?: mir| uns)? (?:eine |die |ne )?münze(?: für (?:mich|uns))?|münze werfen|münzwurf|kopf oder zahl|(?:mach|mache) einen münzwurf")
_DICE = re.compile(r"(?:würfele?|würfle)(?: (?:mir|uns|für mich|für uns))?(?: mit)?(?: (?P<n>\d+|ein(?:em|en)?)(?: (?P<sides>\d+)(?:-| )?(?:er|seitigen|seitigem)?)? ?(?:würfeln?|mal))?(?: einmal)?|"
                   r"(?:wirf|werfe?) (?:mir |uns )?(?P<n2>\d+|einen|den|die)? ?(?:würfel|w(?P<sides2>\d+))|würfele? (?:mir )?(?:einen |mit einem )?w ?(?P<sides3>\d+)")
_NUMBER = re.compile(rf"(?:(?:sage?|nenne?|gib|gebe|wähle?|denk dir|zieh|ziehe|such|suche)(?: (?:mir|uns|dir))? )?(?:eine |irgendeine |ne )?(?:zufällige |beliebige )?(?:zahl|zufallszahl|nummer) (?:zwischen|von) (?P<a>{NUM}) (?:und|bis) (?P<b>{NUM})(?: aus)?|"
                     rf"(?:sage?|nenne?|gib)(?: mir| uns)? eine (?P<any>zufallszahl|zufällige zahl)")
_DECIDE = (
    re.compile(r"^(?:entscheide?|entscheid)(?: dich)?(?: du)?(?: (?:für (?:mich|uns)|mal|zwischen))*[,: ]+(?P<list>.+)$", re.I),
    re.compile(r"^(?P<list>.+?)[,?.!: ]+(?:entscheide?|entscheid|bestimme?|wähl|such dir (?:etwas|was|eins) aus)(?: du)?(?: (?:für (?:mich|uns)|mal|bitte|das))*$", re.I),
    re.compile(r"^(?:wähle?|such|suche|nimm)(?: (?:mir|uns|dir|bitte|mal))*(?: (?:eins|einen|eine|eines|etwas))? (?:aus|zwischen|von)[,: ]+(?P<list>.+?)(?: aus)?$", re.I),
    re.compile(r"^(?:wer (?:fängt an|beginnt|ist dran|muss|darf (?:anfangen|zuerst))|losen? (?:mal )?(?:aus)?|(?:zieh|ziehe|lose|wähle?)(?: (?:mir|uns|bitte|mal))* (?:einen|ein) (?:namen|gewinner|los)(?: aus)?(?: von| zwischen| unter)?)[,: ]+(?P<list>.+?)(?: aus)?$", re.I),
)
_ORDER = re.compile(r"^(?:(?:lose|wähle?|bestimme?|würfele?)(?: (?:mir|uns|bitte|mal))* (?:die|eine) (?:zufällige )?reihenfolge(?: aus)?(?: (?:für|von|zwischen))?|mische?(?: (?:mir|uns|bitte|mal))*(?: (?:die )?namen)?)[,: ]+(?P<list>.+?)(?: aus)?$", re.I)
_TEAMS = re.compile(r"^(?:bilde?|mache?|lose|teile?)(?: (?:mir|uns|bitte|mal))* (?P<n>zwei|drei|vier|2|3|4) (?:teams|mannschaften|gruppen)(?: (?:aus|mit|von|für))?[,: ]+(?P<list>.+)$", re.I)
_HOUSE = re.compile(r"\b(?:licht\w*|lampen?|rollos?|rollläden|jalousien?|heizung|tor|garage|fenster|tür|alarm\w*|musik|timer|wecker|schalt\w*|einschalten|ausschalten|anmachen|ausmachen)\b", re.I)
_SPLIT = re.compile(r"\s*,\s*(?:(?:und|oder)\s+)?|\s+(?:und|oder)\s+", re.I)


def choices(text: str) -> list[str]:
    """ "Anna, Ben oder Clara" with the capitals of the sentence."""
    parts = [re.sub(r"^(?:zwischen|entweder|von|aus)\s+", "", p.strip(" .!?:"), flags=re.I) for p in _SPLIT.split(text)]
    return list(dict.fromkeys(p for p in parts if p))


def answer(text: str, said: str, rng: random.Random) -> str | None:
    """text is the normal form, said the sentence with its commas and capitals."""
    if _COIN.fullmatch(text):
        return f"{rng.choice(('Kopf', 'Zahl'))}."
    if match := _DICE.fullmatch(text):
        many = match["n"] or match["n2"] or "1"
        many = int(many) if many.isdigit() else 1
        sides = int(match["sides"] or match["sides2"] or match["sides3"] or 6)
        if not 1 <= many <= 10 or not 2 <= sides <= 1000:
            return "Bis zu zehn Würfel auf einmal kann ich werfen." if many > 10 else None
        rolls = [rng.randint(1, sides) for _ in range(many)]
        if many == 1:
            return f"Eine {upper(in_words(rolls[0]))}."
        return f"{joined([number(r) for r in rolls])}, zusammen {number(sum(rolls))}."
    if match := _NUMBER.fullmatch(text):
        low, high = (value_of(match["a"]), value_of(match["b"])) if match["a"] else (1, 100)
        if low is None or high is None or int(low) != low or int(high) != high:
            return None
        low, high = sorted((int(low), int(high)))
        pick = rng.randint(low, high)
        return f"{upper(in_words(pick) if abs(pick) <= 1000 else number(pick))}."
    if _HOUSE.search(said):
        return None  # "Entscheide: Licht an oder aus" is about the house, and never a matter of chance.
    if match := _TEAMS.match(said):
        names = choices(match["list"])
        teams = {"zwei": 2, "drei": 3, "vier": 4}.get(match["n"].lower()) or int(match["n"])
        if len(names) < teams or len(names) > 24:
            return None
        rng.shuffle(names)
        return " ".join(f"Team {('eins', 'zwei', 'drei', 'vier')[i]}: {joined(names[i::teams])}." for i in range(teams))
    if match := _ORDER.match(said):
        names = choices(match["list"])
        if not 2 <= len(names) <= 20:
            return None
        rng.shuffle(names)
        return f"Die Reihenfolge ist: {joined(names)}."
    for pattern in _DECIDE:
        if match := pattern.match(said):
            options = choices(match["list"])
            if not 2 <= len(options) <= 20 or any(len(o.split()) > 6 for o in options) or not re.search(r"\b(?:oder|und)\b|,", match["list"], re.I):
                return None
            if re.search(r"\b(?:ob|ich|wir|du|sie|er|soll|sollen)\b", match["list"], re.I):
                return None  # A real question deserves a thought, not a dice roll.
            pick = rng.choice(options)
            return f"{rng.choice(('Ich sage: {}.', 'Das Los fällt auf {}.', 'Meine Wahl: {}.', 'Dann nehmen wir {}.'))}".format(re.sub(r"^(?:der|die|das|den|dem)\s+(?=[A-ZÄÖÜ])", "", pick))
    return None


