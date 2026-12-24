"""How people talk to this house: a small language model of orders and questions, one character at a time.

sentences.txt holds the shapes ("mach das licht {in} an"); rooms, devices and moods come from the house itself. From
that the search of kroko.py learns that "Küchenlicht aus" is likely here and "Köchenlicht aus" is not. It counts
characters, not whole sentences, so new combinations and compounds are welcome too, and it only ever tilts the
scales: what was clearly said differently stays as it was said.
"""

from __future__ import annotations

import math
import random
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .. import persona
from . import grammar

if TYPE_CHECKING:
    from ..house import House

SHAPES = Path(__file__).with_name("sentences.txt")
_ORDER = 10  # characters looked back
_AGE_S = 600  # moods arrive after the start and are renamed without a new revision
_SLOT = re.compile(r"\{(\w+)\}")


def plain(text: str) -> str:
    """Lower case, no punctuation, numbers as words."""
    text = text.lower().replace("%", " prozent ").replace("°", " grad ")
    text = re.sub(r"(\d+)[.,](\d+)", r"\1 komma \2", text)
    text = re.sub(r"(\d+):(\d+)", r"\1 uhr \2", text)
    text = re.sub(r"\d+", lambda m: f" {number(int(m[0]))} ", text)
    return " ".join(re.findall(r"[a-zäöüß]+", text.replace("-", "")))


def number(n: int) -> str:
    if n <= 100:
        return "ein" if n == 1 else grammar.spoken_number(n)
    if n < 1000:
        return ("" if n < 200 else number(n // 100)) + "hundert" + (number(n % 100) if n % 100 else "")
    if n < 100_000:
        return ("" if n < 2000 else number(n // 1000)) + "tausend" + (number(n % 1000) if n % 1000 else "")
    return " ".join(number(int(c)) for c in str(n))


class Wording:
    """Counts of what follows what, longer matches first (Witten-Bell)."""

    def __init__(self, sentences: list[str]):
        self.sentences = frozenset(sentences)
        counts: dict[str, dict[str, int]] = {}
        for sentence in sentences:
            line = f"^{sentence}$"
            for i in range(1, len(line)):
                for k in range(min(_ORDER, i) + 1):
                    row = counts.setdefault(line[i - k : i], {})
                    row[line[i]] = row.get(line[i], 0) + 1
        self._counts = {context: (sum(row.values()), len(row), row) for context, row in counts.items()}
        self._chances: dict[tuple[str, str], float] = {}
        self._follow: dict[tuple[str, str], tuple[float, str]] = {}

    def chance(self, context: str, sign: str) -> float:
        context = context[-_ORDER:]
        key = (context, sign)
        found = self._chances.get(key)
        if found is None:
            shorter = self.chance(context[1:], sign) if context else 1 / 40
            row = self._counts.get(context)
            found = shorter if row is None else (row[2].get(sign, 0) + row[1] * shorter) / (row[0] + row[1])
            if len(self._chances) > 1_000_000:
                self._chances.clear()
            self._chances[key] = found
        return found

    def follow(self, context: str, signs: str) -> tuple[float, str]:
        """(logarithm of the chance of these characters, the new context)"""
        key = (context, signs)
        found = self._follow.get(key)
        if found is None:
            total, at = 0.0, context
            for sign in signs:
                total += math.log(self.chance(at, sign))
                at = (at + sign)[-_ORDER:]
            if len(self._follow) > 300_000:
                self._follow.clear()
            found = self._follow[key] = (total, at)
        return found

    def of(self, sentence: str) -> float:
        return self.follow("^", plain(sentence) + "$")[0]


# ------------------------------------------------------------------------------ this house
def _stem(room: str) -> str:
    return room + "n" if room.endswith("e") else room


def slots(house: "House") -> dict[str, list[str]]:
    from ..brain.saying import room_phrase

    rooms = [name for name in house.coordinator.room_names() if len(name) > 2]
    devices, openings, _spots, covers = grammar._device_names(house, {r.lower() for r in rooms} | {r for r in rooms})
    moods = [str(m.get("name") or "").lower() for e in house.catalog.entries(only_allowed=True) if e.type == "LightControllerV2"
             for m in house.catalog.moods(e.uuid, house.miniserver.state) if m.get("id") != 778]
    found = {
        "in": [room_phrase(r).lower() for r in rooms],
        "room": [r.lower() for r in rooms],
        "stem": [_stem(r.lower()) for r in rooms if " " not in r],
        "device": devices,
        "opening": openings,
        "cover": list(covers),
        "mood": [m for m in dict.fromkeys(moods) if len(m) > 2],
        "percent": [grammar.spoken_number(n) for n in (*range(10, 101, 10), *range(5, 100, 5), 1, 2, 3, 33, 66)],
        "degrees": [grammar.spoken_number(n) for n in range(15, 28)],
        "count": [grammar.spoken_number(n) for n in (*range(2, 21), 25, 30, 40, 45, 50, 60, 90)],
        "hour": [grammar.spoken_number(n) for n in range(1, 25)],
    }
    return {name: [w for v in values if (w := plain(v))] for name, values in found.items()}


def _shapes() -> list[str]:
    return [line for raw in SHAPES.read_text(encoding="utf-8").splitlines() if (line := raw.strip()) and not line.startswith("#")]


def _from_grammar(house: "House", dice: random.Random, each: int = 40) -> list[str]:
    """Random walks through the orders of grammar.py, which know every room and device."""
    network = grammar.build(house)

    def parse(tokens: list[str]):
        ways: list[list] = [[]]
        while tokens:
            token = tokens.pop(0)
            if token in ")]":
                break
            if token == "|":
                ways.append([])
            elif token in "([":
                ways[-1].append((token == "[", parse(tokens)))
            else:
                ways[-1].append(token)
        return ways

    def walk(ways) -> list[str]:
        said = []
        for part in dice.choice(ways):
            if isinstance(part, tuple):
                if not part[0] or dice.random() < 0.3:
                    said += walk(part[1])
            elif part.startswith("@"):
                choices = network.classes.get(part[1:], [])
                said.append(dice.choice(choices) if choices else "\0")
            else:
                said.append(persona.active() if part == persona.JARVIS else part)
        return said

    out = set()
    for templates in grammar._TEMPLATES.values():
        for template in templates:
            ways = parse(re.findall(r"[\[\]()|]|[^\s\[\]()|]+", template))
            for _ in range(each):
                said = " ".join(walk(ways))
                if said and "\0" not in said:
                    out.add(plain(said))
    return sorted(out)


def build(house: "House") -> Wording:
    dice = random.Random(1)  # The same house always gets the same model.
    fill = slots(house)
    out = []
    for shape in _shapes():
        names = _SLOT.findall(shape)
        if any(not fill.get(name) for name in names):
            continue  # Nothing in this house it could be said about.
        for _ in range(min(6 * len(set(names)), 14) if names else 2):
            said = _SLOT.sub(lambda m: dice.choice(fill[m[1]]), shape)
            out.append(f"{persona.active()} {said}" if dice.random() < 0.12 else said)
    out += _from_grammar(house, dice)
    return Wording([s for s in out if s])


_current: tuple[tuple, float, Wording] | None = None


def of(house: "House") -> Wording:
    global _current
    key = (id(house), house.catalog.revision, house.areas.revision, persona.active())
    if _current is None or _current[0] != key or time.monotonic() - _current[1] > _AGE_S:
        _current = (key, time.monotonic(), build(house))
    return _current[2]
