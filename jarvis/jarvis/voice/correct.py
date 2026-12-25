"""Fix words speech recognition heard slightly wrong, using the names of this house.

"Mach das Licht im Cafzimmer an" becomes "Mach das Licht im Schlafzimmer an"
when the house has a room called Schlafzimmer and nothing else is close.
"Wohn Zimmer" becomes "Wohnzimmer". A word that already is a known name keeps
its ending, so "Rollos" stays plural. Everyday words such as "nicht" are
never rewritten, even when a device is called "Licht".
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

MIN_LENGTH = 4
MAX_DISTANCE = 2
MAX_DISTANCE_LONG = 3
MIN_SHARE = 0.6
_PLURAL = {"s", "es", "en", "er", "e", "n"}
# Always worth hearing correctly, even when no device carries the name.
_LEXICON = ("Jarvis", "Spotify")
# Heard words that must stay, however close a room or device name is.
_KEEP = {
    "nicht", "nichts", "keine", "keiner", "keinem", "keinen", "kein",
    "doch", "schon", "bitte", "danke", "gerne", "klar", "jetzt", "heute",
    "morgen", "abend", "immer", "wieder", "noch", "auch", "einfach",
    "vielleicht", "etwas", "alles", "diese", "dieser", "dieses",
    "oder", "aber", "denn", "weil", "dass", "wenn", "dann", "hier", "dort",
    "oben", "unten", "links", "rechts", "mach", "mache", "schalt", "schalte",
    "fahr", "fahre", "stell", "stelle", "dimm", "dimme", "nach", "ach",
    "lass", "lasse", "warte", "moment",
    # Order words close to a room or a name: "heller" and Keller, "alle" and Halle, "ganz" and Gang.
    "heller", "dunkler", "alle", "allen", "aller", "ganz", "ganze", "ganzen", "halb", "gerade", "weiter", "warten",
    # "außer" is no "Außen", "Räume" are no room of that name.
    "offen", "offene", "offenen", "offener",  # not "Fenster"
    "ausser", "raum", "raume", "raumen", "zimmer", "zimmerlicht",
    "warmer", "kalter", "lauter", "leiser", "wetter", "bescheid", "sobald", "taglich",
}
# Last parts many names share (as _sound writes them). They must not make two names look alike.
_TAILS = ("licht", "lampe", "zimer")
# The same for things that open, lock or guard the house. Here the first part must be right but for one letter:
# "Gartentor" is not the "Garagentor", "Klimaanlage" not the "Alarmanlage", even where only the latter exists.
# As _sound writes them: "fenser" is "fenster", "slos" is "schloss".
_HEAVY = ("anlage", "fenser", "slos", "luke", "klape", "tur", "tor")
# Of a lamp beside the bed. "reicht an", "Lichts an" and "Recht an" are a badly heard light, not the one on the right.
_SIDES = {"links", "rechts"}
_GUARDED = {"gate", "window", "alarm", "lock"}
_WORD = re.compile(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß\-]*")


def _fold(text: str) -> str:
    text = text.lower().replace("ä", "a").replace("ö", "o").replace("ü", "u").replace("ß", "ss")
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def _sound(text: str) -> str:
    """Soften the consonants and vowels Whisper most often swaps."""
    text = _fold(text)
    for source, target in (
        ("sch", "s"), ("sp", "s"), ("st", "s"),
        ("ck", "k"), ("ph", "f"), ("th", "t"), ("tz", "z"),
        ("ie", "i"), ("ai", "ei"), ("ay", "ei"), ("eu", "oi"),
    ):
        text = text.replace(source, target)
    return re.sub(r"(.)\1+", r"\1", text)


def _distance(a: str, b: str, limit: int) -> int:
    """Edit distance, cut off once it passes the limit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        smallest = i
        for j, cb in enumerate(b, start=1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            smallest = min(smallest, cur[-1])
        if smallest > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def _room_light(room: str) -> str:
    """ "Küchenlicht": said, but not in Loxone. Without it "Kuchenlicht" became the next known name, "Außenlicht"."""
    return "" if " " in room else f"{room}{'n' if room.endswith('e') else ''}licht"


def _head(sound: str) -> str:
    """What tells two compounds with the same last word apart: "kuchen" in "kuchenlicht"."""
    return next((sound[: -len(tail)] for tail in _TAILS if sound.endswith(tail) and len(sound) > len(tail) + 1), sound)


def _parts(sound: str, target: str) -> tuple[str, str] | None:
    """The first parts of both when the target is a compound such as "garagen|tor". The last part may be misheard: "garagendor"."""
    tail = next((t for t in _HEAVY if target.endswith(t) and len(target) > len(t) + 1), None)
    if tail is None:
        return None
    other, size = target[: -len(tail)], len(sound) - len(tail)
    cuts = (size,) if sound.endswith(tail) else (size - 1, size, size + 1)
    return min((sound[: max(cut, 0)] for cut in cuts), key=lambda head: _distance(head, other, 9)), other


def _same_thing(sound: str, target: str) -> bool:
    heads = _parts(sound, target)
    return _distance(*(heads or (sound, target)), 1) <= 1


def _guarded(house) -> frozenset[str]:
    """Words in the names of gates, doors, windows, locks and the alarm."""
    return frozenset(_fold(word) for entry in house.catalog.entries(only_allowed=False) if entry.critical or entry.group in _GUARDED
                     for name in (entry.name, *entry.aliases) for word in _WORD.findall(unicodedata.normalize("NFC", name or "")))


def other_thing(heard: str, meant: str) -> bool:
    """Whether a gate, door, window or plant was named that the second sentence does not have: "Rolltor auf" is not "Rollo auf"."""
    there = [_sound(w) for w in _WORD.findall(meant)]
    return any(_parts(sound, sound) and not any(_parts(t, t) and _same_thing(sound, t) for t in there)
               for sound in map(_sound, _WORD.findall(heard)))


def _names(house) -> list[str]:
    raw = []
    rooms = {room for area in house.areas.list() for room in area.rooms}
    for area in house.areas.list():
        raw.append(area.name)
        raw.extend(area.rooms)
    for entry in house.catalog.entries(only_allowed=False):
        raw.append(entry.name)
        raw.extend(entry.aliases)
        if entry.room:
            raw.append(entry.room)
            rooms.add(entry.room)
    for zone in house.miniserver.structure.zones():
        raw.append(zone.name)
        if zone.room:
            raw.append(zone.room)
    for person in house.people.list():
        raw.append(person["name"])
    raw.extend(_room_light(room) for room in sorted(rooms))
    raw.extend(_LEXICON)
    return raw


@lru_cache(maxsize=1)
def _index(names: tuple[str, ...]):
    """Index the current catalogue once; a rename changes the cache key."""
    by_length: dict[int, list[tuple[str, str]]] = {}
    spellings: dict[str, str] = {}
    for name in names:
        for word in _WORD.findall(unicodedata.normalize("NFC", name or "")):
            folded = _fold(word)
            if len(folded) >= MIN_LENGTH and folded not in spellings:
                spellings[folded] = word
                sound = _sound(word)
                by_length.setdefault(len(sound), []).append((sound, word))
    return spellings, by_length


def _fix_token(word: str, spellings: dict, by_length: dict, guarded: frozenset = frozenset()) -> str:
    fold = _fold(word)
    if len(fold) < MIN_LENGTH or fold in _KEEP:
        return word
    if fold in spellings:
        return spellings[fold]
    sound = _sound(word)
    limit = MAX_DISTANCE_LONG if len(sound) >= 9 else MAX_DISTANCE
    ranked = sorted(
        (_distance(sound, sounded, limit), original)
        for size in range(len(sound) - limit, len(sound) + limit + 1)
        for sounded, original in by_length.get(size, ())
    )
    if not ranked:
        return word
    best, second = ranked[0], ranked[1] if len(ranked) > 1 else None
    if best[0] > limit or best[0] / len(sound) >= 1 - MIN_SHARE:
        return word
    if second is not None and second[0] <= best[0]:
        return word
    meant = _sound(best[1])
    if sound.endswith(meant) and len(sound) > len(meant) + 1:
        return word  # "Rollfenster" is more than a "Fenster".
    if _fold(best[1]) in guarded and not _same_thing(sound, meant):
        return word
    heads = _parts(sound, meant)
    if heads and _distance(*heads, limit) > max(map(len, heads)) / 2:
        return word
    head, other = _head(sound), _head(meant)
    if (head, other) != (sound, meant) and _distance(head, other, limit) > max(len(head), len(other)) / 2:
        return word  # "Kuchenlicht" is not "Außenlicht".
    target = _fold(best[1])
    if target in _SIDES and (fold[0] != target[0] or not re.search(r"(?:s|z|st)$", fold) or re.findall(r"[aeiou]", fold) != re.findall(r"[aeiou]", target)):
        return word
    if fold.startswith(target) and fold[len(target):] in _PLURAL:
        return word
    return best[1]


def _join(first: str, second: str, spellings: dict, by_length: dict, guarded: frozenset) -> str | None:
    """'Wohn Zimmer' -> 'Wohnzimmer' when that room exists and neither half is a name of its own."""
    if _fold(first) in spellings or _fold(second) in spellings or _fold(second) in _KEEP - {"zimmer"}:
        return None  # "im Bad nicht aus" is no "Badlicht".
    joined = first + second
    if len(_fold(joined)) < MIN_LENGTH:
        return None
    fixed = _fix_token(joined, spellings, by_length, guarded)
    if _fold(fixed) not in spellings:
        return None
    # Only glue the two words when together they really are that name.
    if _distance(_sound(joined), _sound(fixed), 1) > 1:
        return None
    return fixed


def _spelled(word: str) -> str:
    """The same for "Hofftor" and "Hoftor", "Rolladen" and "Rollladen"."""
    word = _fold(word)
    for one, other in (("ck", "k"), ("th", "t"), ("dt", "t"), ("tz", "z"), ("ph", "f")):
        word = word.replace(one, other)
    return re.sub(r"(.)\1+", r"\1", word)


@lru_cache(maxsize=1)
def _spellings(names: tuple[str, ...]) -> dict[str, str]:
    found: dict[str, set[str]] = {}
    for name in names:
        for word in _WORD.findall(unicodedata.normalize("NFC", name or "")):
            if len(word) > 5:
                found.setdefault(_spelled(word), set()).add(word)
    return {key: next(iter(words)) for key, words in found.items() if len({_fold(w) for w in words}) == 1}


def respell(text: str, house) -> str:
    """Names that are only written differently from the house get its spelling. Nothing else changes."""
    names = _spellings(tuple(_names(house)))

    def one(match: re.Match[str]) -> str:
        word, name = match[0], names.get(_spelled(match[0]))
        return word if name is None or _fold(word) in _KEEP or _fold(word) == _fold(name) else name

    return _WORD.sub(one, text)


def closest(word: str, candidates: tuple[str, ...], limit: int = 2) -> str | None:
    """The one candidate a short command word clearly sounds like ("Bimm" -> "dimm"), else None."""
    fold = _fold(word)
    if len(fold) < 3 or fold in _KEEP or fold in candidates:
        return None
    sound = _sound(word)
    ranked = sorted((_distance(sound, _sound(c), limit), c) for c in candidates)
    best = ranked[0]
    if best[0] > limit or best[0] / len(sound) >= 0.5:
        return None
    if len(ranked) > 1 and ranked[1][0] == best[0]:
        return None
    return best[1]


def correct(text: str, house) -> str:
    from .stt import polish

    text = polish(unicodedata.normalize("NFC", text))
    spellings, by_length = _index(tuple(_names(house)))
    if not spellings:
        return text
    guarded = _guarded(house)
    pieces = re.split(r"([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß\-]*)", text)
    index = 0
    out: list[str] = []
    while index < len(pieces):
        piece = pieces[index]
        if not _WORD.fullmatch(piece or ""):
            out.append(piece)
            index += 1
            continue
        if (
            index + 2 < len(pieces)
            and _WORD.fullmatch(pieces[index + 2] or "")
            and pieces[index + 1].isspace()
            and (joined := _join(piece, pieces[index + 2], spellings, by_length, guarded))
        ):
            out.append(joined)
            index += 3
            continue
        out.append(_fix_token(piece, spellings, by_length, guarded))
        index += 1
    return "".join(out)
