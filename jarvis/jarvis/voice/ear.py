"""Which sentence was it? The step between the recogniser and the routing.

Kroko (kroko.py) writes down what it heard, and then looks at the same recording twice more, leaning on what is said
in this house (wording.py). Every reading is rehearsed in a copy of the house (judge.py): does Jarvis know what to do
with it, and would it switch something? The reading that fits best by sound, wording and sense is taken. Whatever
would switch something without having been plainly heard must be close to what was heard and clearly ahead of any
other order; otherwise the sentence is passed on as it was heard.

With Whisper there is only the text. It is compared by sound with the orders of the house (grammar.py).
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

from .. import persona
from ..brain import quick, slots
from . import grammar, wording
from .correct import correct, other_thing, respell
from .judge import Verdict
from .kroko import BOLD, CAREFUL
from .stt import foreground, polish, step
from .vad import talks
from .timing import mark
from .wake import split_wake

if TYPE_CHECKING:
    from ..areas import Area
    from ..house import House
    from .stt import Transcript

log = logging.getLogger(__name__)

_NETWORK_AGE_S = 600  # Moods arrive after the start and are renamed without a new revision.

_PARTS = re.compile(r",? und (?:dann |auch )?|, ")

_network: tuple[tuple, float, grammar.Network] | None = None


def network(house: "House") -> grammar.Network:
    global _network
    key = (id(house), house.catalog.revision, house.areas.revision)
    if _network is None or _network[0] != key or time.monotonic() - _network[1] > _NETWORK_AGE_S:
        _network = (key, time.monotonic(), grammar.build(house))
    return _network[2]


def understood(house: "House", area: "Area", text: str) -> bool:
    """Whether the local rules can do something with this sentence. Reads only, nothing is switched."""
    coordinator = house.coordinator
    norm = coordinator.normalized(text)
    parts = _PARTS.split(norm)
    if 1 < len(parts) < 4:
        if all(understood(house, area, part) for part in parts):
            return True
    if coordinator.routines.get(area.id, text) or (area.id, text.strip(" .!?").casefold()) in coordinator.scene_names.names:
        return True  # A sentence this household taught.
    for said in dict.fromkeys((norm, text)):
        command = quick.parse(said) if said else None
        if command is None or (command.room and not coordinator._known_room(command.room)):
            continue
        if command.kind in quick._DEVICE_KINDS:
            if quick.targets(house, area, command)[0]:
                return True
        elif command.kind != "music" or command.action not in ("search", "favorite"):
            return True
    found = slots.understand(norm, house, area, coordinator.room_names())
    return found is not None and found.command is not None and not found.question


# ------------------------------------------------------------------------------ the readings of a recording
# What speaks for a reading of the recording, learned on spoken test sentences (split dev of benchmarks/stt_eval.py, both sets of voices).
_WEIGHTS = {"sounds": 0.037, "tokens": 0.233, "wording": 0.048, "known_sentence": 0.97, "knows": 4.54, "orders": 1.1, "apart": -0.25, "off": -2.45}
# A sentence that switches something and is not what was plainly heard has to be close to it, by sound and by score.
_NEAR, _GAP = 0.45, 25.0
_NEAR_QUESTION = 0.3
_READINGS = 18
# When one recogniser is enough: how far the reading leads, how much of it was mended, how clearly it was heard.
_AHEAD, _MENDED, _FAINT, _NUMBERS_CLEAR = 0.77, 0.32, -0.7, -0.18
_PLAIN = -0.15  # Heard this clearly, a sentence of the house needs no second look.
_AT_ONCE = 5
_AHEAD_ALONE = 1.13  # without a second one
_LONG = 10  # words
_LATE = 0.45  # seconds of speech before the first word: a word is missing
# What the second recogniser adds: how far a reading may be from its words, in all and for each sound.
_FAR, _ECHOES, _SAID = 0.46, 14.0, {"second": 0.46, "guess": 1.0}
_AHEAD_SECOND, _NEAR_SECOND, _ECHO, _ECHO_LATE, _ECHO_FAINT, _AGREED = 1.26, 0.21, 0.36, 0.2, 0.36, 0.02
_SAME = 0.1  # The second one heard just this, but for a sound.
_NAME = 2.0  # how far what stands in front may be from his name
_WAY = {"an": 1, "ein": 1, "anmachen": 1, "einschalten": 1, "anschalten": 1, "aus": -1, "ausmachen": -1, "ausschalten": -1,
        "hoch": 2, "rauf": 2, "runter": -2, "heller": 3, "dunkler": -3, "wärmer": 4, "kälter": -4}
_DIGITS = (r"(?:null|eins?|zwei|zwo|drei|vier|fünf|sechs?|sieb(?:en)?|acht|neun|zehn|elf|zwölf|"
           r"zwanzig|dreißig|vierzig|fünfzig|sechzig|siebzig|achtzig|neunzig|hundert)")
_NUMBERS = re.compile(rf"\b{_DIGITS}(?:(?: ?und ?| )?{_DIGITS})*\b")


_ASKS = re.compile(r"(?:wie|was|wer|wen|wem|wann|wo|woher|wohin|warum|wieso|weshalb|welche[rsmn]?|ist|sind|hat|hast|habe?|haben|brennt|läuft|gibt|war|wird|darf|soll|muss)\b")
_QUESTION = re.compile(_ASKS.pattern + r"|(?:kannst|spielt|geht|kommt|steht)\b")
_TAIL_WORDS = {"ist", "is", "bis", "es", "dies"}
_AFTER_IS = {"das", "die", "der", "den", "es", "im", "in", "noch", "jemand", "alles", "irgendwo", "hier", "heute", "am", "beim", "dein", "mein"}
_NO = re.compile(r"\b(?:kein\w*|nie|niemals|ohne)\b|\w*[ln]icht\w*")
_LIMITS = re.compile(r"\b(?:nur|bloß|außer|ausser|statt|bis auf|ohne|alle|alles|überall)\b")
_MOSTLY = 0.82
_SWALLOWED = 4.0  # how much worse a longer reading may fit and still say that a word was lost
_ARTICLES = {"das", "die", "den", "der", "alles"}
_ASKING = {"ist", "sind", "war", "waren", "warum", "wann", "wieso", "ob", "wenn", "nicht", "kein", "keine"}
_WHOLE = re.compile(r"(?:mach|schalt|fahr|stell|dimm|lass|setz|dreh|spiel|öffne|schließ|kannst|könntest|würdest|bitte|im$|in$)")
_LEADS = {"und", "so", "ja", "ach", "ähm", "also", "dann", "okay", "bitte", "hey", "jarvis", "friday", "das", "die", "den", "der", "ein", "mach", "schalte", "schalt", "in", "machen"}
_KEEPS = re.compile(r"\b(?:morgens?|abends?|nachts?|heute|später|gleich|wenn|falls|sobald|täglich|werktags|\w+tags|uhr|minuten?|stunden?|sekunden?|"
                    r"bescheid|erinnere?|timer|wecker|nur|außer|statt|oder|gestern)\b")


@dataclass(frozen=True)
class Reading:
    text: str
    clues: dict[str, float]
    verdict: Verdict
    plainly: bool = False  # what the recogniser wrote without any help
    voice: str = ""  # "second": the second recogniser wrote exactly this, "guess": it only sounds like that
    other: str = ""  # what the second recogniser heard,
    far: float = 0.0  # how far this reading is from it by sound,
    echo: float = 0.0  # and the same for each sound of it

    def worth(self) -> float:
        own = sum(_WEIGHTS[name] * value for name, value in self.clues.items())
        return own - _FAR * self.far - _ECHOES * self.echo + _SAID.get(self.voice, 0.0)


def _clues(words: "wording.Wording", key: str, sounds: float, tokens: int, apart: float, verdict: Verdict) -> dict[str, float]:
    return {
        "sounds": sounds, "tokens": float(tokens), "wording": words.of(key), "known_sentence": float(key in words.sentences),
        "knows": float(verdict.knows), "orders": float(bool(verdict.orders) or verdict.critical), "apart": apart,
        "off": apart / max(len(grammar.as_sounds(key)), 1),
    }


def _tidy(text: str) -> str:
    """The search spells the same word in many ways: "im EsSzimmer" is "im Esszimmer"."""
    return re.sub(r"(?<=\w)[A-ZÄÖÜ]+", lambda m: m[0].lower(), text)


def _faithful(first: str, other: str) -> bool:
    """Whether an order may stand for what was plainly heard. A question, a refusal and a time stay what they are."""
    if _ASKS.match(first) and not _ASKS.match(other):
        return False
    if len(_NO.findall(first)) > len(_NO.findall(other)):
        return False  # "Wohnzimmer nicht an" may be the "Wohnzimmerlicht", "Mach das Licht nicht an" stays a refusal.
    limits = sorted(_LIMITS.findall(first))
    if limits != sorted(_LIMITS.findall(other)) or limits and first.count("nicht") != other.count("nicht"):
        return False  # "Mach mir die Lampe an" is not "Mach nur die Lampe an", and "nur im Flur nicht" keeps every word.
    if _beheaded(first, other) or grammar.elsewhere(first, other):
        return False
    if len(grammar.as_sounds(other)) < _MOSTLY * len(grammar.as_sounds(first)):
        return False  # "Man mag zwei Grad wärmer" had a room in front. Leaving it out would warm this one.
    return set(_KEEPS.findall(first)) <= set(_KEEPS.findall(other))


def _beheaded(first: str, other: str) -> bool:
    """ "Anna machte das Licht aus" is not "na machte das Licht aus", "Lass das Licht an" not "das Licht an"."""
    said, left = first.replace(" ", ""), other.replace(" ", "")
    if not said.endswith(left) or said == left:
        return False
    lost, words = len(said) - len(left), first.split()
    while words and lost >= len(words[0]):
        if words[0] not in _LEADS | _TAIL_WORDS:
            return True
        lost -= len(words.pop(0))
    return lost > 0


def _may_stand(first: str, key: str) -> bool:
    """Whether an order the second one heard may replace words of the first that forbid it: "Ja, nur sie runter" for "Jalousie runter"."""
    if grammar.elsewhere(first, key) or _ASKS.match(first) and not _WHOLE.match(key):
        return False
    said, left = first.replace(" ", ""), key.replace(" ", "")
    if said.endswith(left) and said != left:
        return grammar.distance(said[: -len(left)], persona.name()) <= _NAME  # "Ja, wie es, könntest du ..."
    return not _beheaded(first, key) and "nicht" not in first.split() and "kein" not in first


def _more_in_front(other: str, key: str) -> bool:
    """The second one heard somebody in front of the order: "Anna macht das Licht aus"."""
    lead, _, rest = other.partition(" ")
    return (len(lead) > 2 and lead not in _LEADS | _TAIL_WORDS and bool(rest)
            and grammar.distance(rest, key) + 0.5 * len(grammar.as_sounds(lead)) < grammar.distance(other, key))


def readings(house: "House", area: "Area", transcript: "Transcript", session=None) -> list[Reading]:
    """Everything this recording could have been, each with what speaks for it. In a thread."""
    return _judged(house, area, _drafts(house, area, transcript), session)


_UNASKED = Verdict(False)


def _drafts(house: "House", area: "Area", transcript: "Transcript") -> list[Reading]:
    """The same, but nobody has asked yet what Jarvis would do with them."""
    engine = house.stt.kroko
    words = wording.of(house)
    heard: dict[str, tuple[str, float, int]] = {}
    plainly = split_wake(transcript.text)[1] if split_wake(transcript.text)[0] else transcript.text
    for reading in (*transcript.readings, *engine.listen(transcript.sound, words, lean=CAREFUL), *engine.listen(transcript.sound, words, lean=BOLD)):
        woke, rest = split_wake(polish(reading.text))
        text = respell(_tidy(rest if woke else polish(reading.text)), house)
        key = wording.plain(text)
        if key and (key not in heard or heard[key][1] < reading.score):
            heard[key] = (heard[key][0] if key in heard else text, reading.score, reading.tokens)
    first = wording.plain(plainly)
    if not heard or not first:
        return []
    top = max(score for _, score, _ in heard.values())
    if (like := _by_sound(house, area, network(house), plainly)) and wording.plain(like) not in heard:
        heard[wording.plain(like)] = (like, top - 3 * grammar.distance(first, like), len(like) // 3)
    ranked = sorted(heard.items(), key=lambda item: -(item[1][1] + 0.3 * words.of(item[0])))[:_READINGS]
    if first in heard and first not in (key for key, _ in ranked):
        ranked.append((first, heard[first]))
    out = []
    for key, (text, score, tokens) in ranked:
        apart = grammar.distance(first, key)
        out.append(Reading(plainly if key == first else text, _clues(words, key, score - top, tokens, apart, _UNASKED), _UNASKED, key == first))
    return out


def _judged(house: "House", area: "Area", drafts: list[Reading], session=None, again: bool = False) -> list[Reading]:
    verdicts = house.judge.ask([r.text for r in drafts], area, session, again=again) if drafts else []
    return [_with(r, verdict) for r, verdict in zip(drafts, verdicts)]


def _with(r: Reading, verdict: Verdict) -> Reading:
    return replace(r, verdict=verdict, clues={**r.clues, "knows": float(verdict.knows), "orders": float(bool(verdict.orders) or verdict.critical)})


def _at_first(house: "House", area: "Area", drafts: list[Reading], transcript: "Transcript", session) -> tuple[list[Reading], Choice | None]:
    """The first choice without rehearsing what can no longer change it. (readings, None if there is no sure choice)

    The likeliest ones are asked first. A reading so far behind that even an order would not bring it near the best one
    is left out. That gives the same choice as asking all of them, in half the time.
    """
    waiting = sorted(drafts, key=lambda r: (not r.plainly, -r.worth()))
    found: list[Reading] = []
    while waiting:
        some, waiting = waiting[:_AT_ONCE], waiting[_AT_ONCE:]
        found += _judged(house, area, some, session, again=bool(found))
        best, _ = _best(found, False)
        if best is None:
            continue
        waiting = sorted(waiting, key=Reading.worth, reverse=True)
        if waiting and waiting[0].worth() + _WEIGHTS["knows"] + _WEIGHTS["orders"] < best.worth() - _AHEAD:
            choice = choose(found, transcript)
            # Without its verb or its room a longer reading may be the right one, however unlikely (_swallowed).
            if choice.sure and (not choice.reading.verdict.orders or _WHOLE.match(wording.plain(choice.reading.text))):
                return found, choice
            found += _judged(house, area, waiting, session, again=True)
            break
    order = {r.text: n for n, r in enumerate(drafts)}
    found.sort(key=lambda r: order[r.text])
    choice = choose(found, transcript)
    return found, choice if choice.sure else None


def _clear(house: "House", transcript: "Transcript", text: str) -> bool:
    """Heard well, from its first word on, and word for word a sentence of this house: no other reading would win."""
    key = wording.plain(text)
    return (transcript.confidence >= _PLAIN and bool(transcript.readings) and transcript.readings[0].starts <= _LATE
            and key in wording.of(house).sentences and not _tail_of_wake(key, transcript)
            and bool(_WHOLE.match(key) or _LAMP.match(key) or _ASKS.match(key)))


@dataclass(frozen=True)
class Choice:
    """What to go on with. Without a reading the sentence stays as it was heard; an order that is not sure is not carried out."""

    reading: Reading | None
    sure: bool


def _best(found: list[Reading], second: bool, tail: bool = False) -> tuple[Reading | None, float]:
    """The likeliest reading, and how far it is ahead of anything that would do something else."""
    plain = next((r for r in found if r.plainly), None)
    first = wording.plain(plain.text) if plain else ""
    allowed = []
    for r in found:
        key = wording.plain(r.text)
        if not r.plainly:
            if (r.verdict.orders or r.verdict.critical) and not (
                    r.clues["off"] <= _NEAR and -r.clues["sounds"] <= _GAP and _faithful(first, key)
                    or second and r.echo <= _NEAR_SECOND and _faithful(wording.plain(r.other), key)
                    and (_faithful(first, key) or tail and len(_NO.findall(first)) <= len(_NO.findall(key)) or r.echo <= _SAME and _may_stand(first, key))):
                continue
            if r.voice != "second" and other_thing(first, key) and (not second or other_thing(wording.plain(r.other), key)):
                continue
            # An open question only becomes one for the house when it nearly was one.
            if plain and plain.verdict.open and not (r.verdict.orders or r.verdict.critical) and r.clues["off"] > _NEAR_QUESTION and r.voice != "second":
                continue
        allowed.append(r)
    if not allowed:
        return None, 0.0
    best = max(allowed, key=Reading.worth)
    rival = max((r.worth() for r in found if r.verdict.knows and r.verdict.does != best.verdict.does), default=-math.inf)
    return best, best.worth() - rival


def choose(found: list[Reading], transcript: "Transcript", second: bool = False) -> Choice:
    """The best reading. `second`: the other recogniser has been asked, this is the last word."""
    plain = next((r for r in found if r.plainly), None)
    first = wording.plain(plain.text) if plain else ""
    late = bool(transcript.readings) and transcript.readings[0].starts > _LATE  # Something was said before its first word.
    tail = _tail_of_wake(first, transcript)
    best, ahead = _best(found, second, tail)
    if best is None:
        return Choice(None, False)
    acts = bool(best.verdict.orders or best.verdict.critical)
    key = wording.plain(best.text)
    if not second:
        sure = not late and not tail and best.verdict.knows and transcript.confidence >= _FAINT
        if acts:
            sure = sure and ahead >= _AHEAD and (best.plainly or best.clues["off"] <= _MENDED)
            sure = sure and (not _numbers(key) or _numbers(key) == _numbers(first) and transcript.confidence >= _NUMBERS_CLEAR)
            sure = sure and _swallowed(found, best) is None and not grammar.invented(first, key)
            sure = sure and (best.plainly or not _aimless(key))
            sure = sure and len(key.split()) < _LONG  # A "wenn" that was cut off, or an order in the middle of a story.
        if best.plainly and best.verdict.open and transcript.confidence >= _SURE:
            sure = True
        if not best.plainly and (plain and plain.verdict.open and not acts or _QUESTION.match(first) and not _QUESTION.match(key)):
            sure = False
        return Choice(best, sure)
    if plain and plain.verdict.open and not acts and _QUESTION.match(first) and plain.echo <= _AGREED and plain.echo < best.echo:
        return Choice(plain, True)  # Both heard the same question. It is not for this house then.
    if not acts and best.voice != "second":
        # Nothing gets switched here, so the words of this house count for more than what the second one made of them.
        mended, _ = _best([replace(r, far=0.0, echo=0.0, voice="") for r in found if not r.voice], False)
        if mended is not None and mended.verdict.knows and not (mended.verdict.orders or mended.verdict.critical) and (
                mended.plainly or not _QUESTION.match(first) or _QUESTION.match(wording.plain(mended.text))):
            return Choice(mended, True)
    if best.verdict.open or not best.verdict.knows:
        if plain is None or not (plain.verdict.orders or plain.verdict.critical):
            return Choice(plain, True)
        best, acts, key, ahead = plain, True, first, _AHEAD_SECOND  # Heard as an order all the same: only if both did.
    if acts and (late and _HEADLESS.match(key) or not best.plainly and _aimless(key) or _more_in_front(wording.plain(best.other), key)):
        return Choice(best, False)
    return Choice(best, not acts or (
        ahead >= _AHEAD_SECOND and _clear_numbers(first, key) and _numbers(key) == _numbers(wording.plain(best.other)) and not _against(key, wording.plain(best.other))
        and not (grammar.invented(first, key) and grammar.invented(wording.plain(best.other), key))
        and set(_KEEPS.findall(wording.plain(best.other))) <= set(_KEEPS.findall(key))
        and best.echo <= (_ECHO_LATE if late else _ECHO_FAINT if transcript.confidence < _FAINT else _ECHO)))


def _alone(found: list[Reading], transcript: "Transcript") -> Choice:
    """The last word on a server without a second recogniser: an order that was mended needs a clear lead."""
    choice = choose(found, transcript)
    best = choice.reading
    if choice.sure or best is None:
        return choice
    if best.verdict.open or not best.verdict.knows:
        return Choice(next((r for r in found if r.plainly), None), True)
    if not (best.verdict.orders or best.verdict.critical):
        return Choice(best, True)
    if longer := _swallowed(found, best):
        return Choice(longer, True)
    first = next((wording.plain(r.text) for r in found if r.plainly), "")
    late = bool(transcript.readings) and transcript.readings[0].starts > _LATE
    return Choice(best, not late and transcript.confidence >= _FAINT and _best(found, False)[1] >= _AHEAD_ALONE and _clear_numbers(first, wording.plain(best.text)))


def _tail_of_wake(first: str, transcript: "Transcript") -> bool:
    """ "ist Gartenstrahler an": no question starts like that. It is the end of "Jarvis", heard as a word of its own."""
    said = first.split()
    return (len(said) > 2 and said[0] in _TAIL_WORDS and said[1] not in _AFTER_IS
            and bool(transcript.readings) and transcript.readings[0].starts < 0.1)


def _numbers(key: str) -> list[str]:
    """The numbers of a sentence. "neun zehn" and "neunzehn" are the same one."""
    return ["".join(run.split()).replace("undzehn", "zehn") for run in _NUMBERS.findall(key) if run != "ein"]


def _clear_numbers(first: str, key: str) -> bool:
    """A number that was mended must be the one it sounds like most: "nundzwanzig" is 21 sooner than 25."""
    missing = [w for w in _numbers(key) if w not in _numbers(first)]
    words = first.split()
    runs = ["".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, min(i + 4, len(words) + 1))]  # "neun in zehn"
    for word in missing:
        said = min(runs, key=lambda w: grammar.distance(w, word) / (len(w) + len(word)))
        near = grammar.distance(said, word)
        if any(n != word and grammar.distance(said, n) < near + 0.3 for n in _spoken_numbers()):
            return False
    return True


@lru_cache(maxsize=1)
def _spoken_numbers() -> tuple[str, ...]:
    return tuple(wording.number(n) for n in range(101))


def _against(key: str, other: str) -> bool:
    """Whether the two recognisers heard opposite directions."""
    mine, theirs = ({_WAY[w] for w in text.split() if w in _WAY} for text in (key, other))
    return len(mine) == 1 and theirs == {-next(iter(mine))}


def _asked_twice(house: "House", area: "Area", session, found: list[Reading], other: str) -> list[Reading]:
    """The same readings and those of the second recogniser, each with how far it is from what that one heard."""
    first = next((wording.plain(r.text) for r in found if r.plainly), "")
    heard = wording.plain(other)
    if not heard:
        return found
    words, there = wording.of(house), {wording.plain(r.text) for r in found}
    more = {}
    for text, voice in ((other, "second"), (_by_sound(house, area, network(house), other), "guess")):
        if text and (key := wording.plain(text)) not in there and key not in more:
            more[key] = (text, voice)
    out = list(found)
    for (key, (text, voice)), verdict in zip(more.items(), house.judge.ask([t for t, _ in more.values()], area, session) if more else []):
        if verdict.critical and voice == "guess":
            continue  # A gate or a door only moves for words that were heard.
        apart = grammar.distance(first, key)
        out.append(Reading(text, _clues(words, key, -3 * apart, len(text) // 3, apart, verdict), verdict, voice=voice))
    size = max(len(grammar.as_sounds(heard)), 1)
    return [replace(r, other=other, far=(far := grammar.distance(heard, wording.plain(r.text))), echo=far / size,
                    voice="second" if wording.plain(r.text) == heard else r.voice) for r in out]


def _swallowed(found: list[Reading], taken: Reading) -> Reading | None:
    """A reading that fits almost as well and has one more word in front: "Außenlicht an" for "Licht an".

    The start of a sentence is what gets lost, and without it another light goes on. The longer one is only asked
    about or understood, so a wrong guess here switches nothing that was not named.
    """
    if not taken.verdict.orders:
        return None
    words = wording.plain(taken.text).split()
    if not words or _WHOLE.match(words[0]):
        return None  # It starts with its verb or its room, so nothing is missing.
    after_article = words[0] in _ARTICLES  # Only a verb can stand before it: "[Mach] das Licht aus", but also "[Ist] das Fenster zu".
    longer = []
    for r in found:
        other = wording.plain(r.text).split()
        same = next((n for n, (a, b) in enumerate(zip(reversed(words), reversed(other))) if a != b), min(len(words), len(other)))
        head, more = "".join(words[: len(words) - same]), "".join(other[: len(other) - same])
        if after_article and not _ASKING & set(other[: len(other) - same]):
            continue
        if (same and len(more) - len(head) >= 2 and more.endswith(head) and set(other[: len(other) - same]) - _LEADS
                and r.clues["sounds"] >= taken.clues["sounds"] - _SWALLOWED and r.verdict.orders != taken.verdict.orders):
            longer.append(r)
    return max(longer, key=Reading.worth, default=None)


# ------------------------------------------------------------------------------ when all that led to nothing
# The end of "Jarvis" in front of the sentence, and the light that lost its first letter.
_WAKE_TAIL = {
    persona.JARVIS: re.compile(r"(?:ist|bis|is|es|wis|vis|sa|wies|dies|des)\s+(?=\w+\s+\w)", re.I),
    persona.FRIDAY: re.compile(r"(?:(?:frei|fei|weil|beide?|eide|heidi|i)\s*)?(?:day|dei|dai|die|dir|di|de|tag|tei|ey|ei|the|sei)\s+(?=\w+\s+\w)|"
                               r"(?:beide|feinde|heidi|feudi|fahrdi)\s+(?=\w+\s+\w)", re.I),
}
_BARE_LIGHT = re.compile(r"nicht (?P<how>an|aus)")
# "Auf 21 Grad" without what it is for, "Zimmer Licht aus" for the Esszimmer. Something in front was lost, and it
# would go to whatever is in this room.
_HEADLESS = re.compile(r"(?:auf|um|zimmer|zimmerlicht)\b", re.I)
_AN_ORDER = re.compile(r"^(?:mach|schalt|stell|fahr|dreh|dimm|setz|öffne|schließ)\w*\b|\b(?:an|aus|ein|hoch|runter|zu|prozent|grad)$")
_FOREIGN = re.compile(r"[^\W\da-zäöüßé]", re.I)
_RELATED = 0.5  # how far two versions of the same question may be apart, for each sound
_PATIENCE_S = 1.8  # after this long nothing new is tried any more: a late light is no better than a question back
_LAMP = re.compile(r"\w{3,}(?:licht|lichte|lichter|lampe|lampen|leuchte|leuchten|strahler)")
_LIGHTS = {"licht", "lichter", "lampe", "lampen", "leuchte"}
_ANY_LIGHT = {"große", "großes", "kleine", "kleines", "ganze", "danach", "nur", "auch", "noch", "jetzt", "gleich", "doch", "wieder", "dein", "mein"}
_LAMP_END = re.compile(r"(?:licht|lampe|leuchte|strahler)(?:e|er|n|en)?$")
_ALIKE = 0.25  # how far the name of a lamp may be from a real one, for each sound
_TALKED_OVER = -0.25  # so unsure that another voice may lie over the sentence
_BEGUN = 0.5
_OPEN = -0.2  # with this and no word of the house in it, a question goes to Gemini as it is
_SMALL = {"ist", "sind", "war", "hat", "haben", "gibt", "wird", "soll", "wie", "was", "wer", "wann", "wo", "warum", "welche", "welcher", "welches", "viel", "viele", "lange",
          "der", "die", "das", "den", "dem", "ein", "eine", "einen", "es", "und", "in", "im", "am", "an", "auf", "von", "zu", "bei", "beim", "mit", "für", "nach",
          "ich", "du", "wir", "mir", "man", "heute", "morgen", "denn"}
_SURE = -0.1  # a question heard this clearly needs no second opinion


def rescue(house: "House", area: "Area", transcript: "Transcript", session=None, other: str | None = None) -> str | None:
    """Listen again, differently, to a sentence nobody here can make sense of. In a thread.

    Kroko once more without the television that went on talking after the order, then a second recogniser (second.py),
    and when somebody else is talking, both once more with the speaker's voice alone (isolate.py).
    What they hear only counts when Jarvis knows what to do with it. A question for Gemini takes the better ears.
    `other`: what the second recogniser made of the whole recording, if it was asked already.
    """
    first = split_wake(transcript.text)[1] if split_wake(transcript.text)[0] else transcript.text
    plain = wording.plain(first)
    if (bare := _BARE_LIGHT.fullmatch(plain)) and any(wording.plain(r.text) == f"licht {bare['how']}" for r in transcript.readings):
        return f"Licht {bare['how']}"
    if found := _sense(house, area, session, [first], cut=True):
        return found
    if not transcript.audio:
        return None
    started = time.monotonic()
    clear = bool(_ASKS.match(plain)) and transcript.confidence >= _SURE
    whole = transcript.audio
    # What gets quieter is only the end of the speaker when another voice goes on behind it.
    end, softer = (at if at is not None and talks(whole[-1][at:]) else None
                   for at in (foreground(whole[0]), None if clear else step(whole[-1])))
    for cut in dict.fromkeys(c for c in (end, softer) if c is not None):
        if found := _once_more(house, area, session, transcript, tuple(np.ascontiguousarray(v[:cut]) for v in whole)):
            return found
    if clear:
        return None
    second, isolator = house.stt.second, house.stt.isolator
    heard = whole if end is None else tuple(np.ascontiguousarray(v[:end]) for v in whole)
    asked = other is not None and end is None  # Then _listen() has weighed its words already.
    if not asked:
        other = _second_opinion(second, heard[0])
    if other and not asked and (found := _sense(house, area, session, [other], cut=False)):
        return found
    # What comes long after the speaker only costs time.
    mixed = whole[-1] if end is None and softer is None else whole[-1][: max(end or 0, softer or 0) + 5000]
    if (isolator is not None and time.monotonic() - started < _PATIENCE_S
            and (end is not None or softer is not None or transcript.confidence < _TALKED_OVER)
            and isolator.quick_enough(mixed.size / 16000)):
        voice = isolator.only(np.ascontiguousarray(mixed))
        if found := _once_more(house, area, session, transcript, (voice,)):
            return found
        alone = _second_opinion(second, voice) if time.monotonic() - started < _PATIENCE_S else ""
        if alone and (found := _sense(house, area, session, [alone], cut=False)):
            return found
    # Nobody here knows it: a question for Gemini. In a noisy room the larger model gets it right more often.
    if end is not None or transcript.confidence >= _SURE or not other or len(wording.plain(other).split()) < 3:
        return None
    # It knows 25 languages and sometimes slips into another one. And out of noise it makes sentences of its own.
    # An order stays as it was heard: the first recogniser knows the words of this house, the second does not.
    if _FOREIGN.search(other) or not plain or _AN_ORDER.search(plain) or grammar.distance(plain, other) > _RELATED * len(grammar.as_sounds(plain)):
        return None
    return None if house.judge.ask([other], area, session)[0].knows else other  # Known, but refused above.


def _once_more(house: "House", area: "Area", session, transcript: "Transcript", versions: tuple) -> str | None:
    """Kroko on another version of the recording, with everything that is done for the first one."""
    engine = house.stt.kroko
    sound = engine.encode(list(versions))
    heard = engine.listen(sound)
    if not heard or not (text := polish(heard[0].text)):
        return None
    found = readings(house, area, replace(transcript, text=text, sound=sound, readings=heard, audio=versions), session)
    # The start is the same in all versions. If a word was missing there, it still is.
    late = replace(heard[0], starts=max(heard[0].starts, transcript.readings[0].starts if transcript.readings else 0.0))
    taken, sure = (choice := _alone(found, replace(transcript, readings=[late, *heard[1:]]))).reading, choice.sure
    return taken.text if sure and taken is not None and taken.verdict.knows and _sound(house, taken.text, not taken.plainly) else None


def _sound(house: "House", text: str, mended: bool = False) -> bool:
    """Whether an order is whole: with its start, and without a lamp nobody has. That one would switch the room.

    mended: words the recogniser did not plainly hear have to be the ones of this house: "Unzimmerlicht" may be any room.
    """
    if _HEADLESS.match(text):
        return False
    said, words = wording.plain(text).split(), _words(wording.of(house))
    if any(b in _LIGHTS and a not in words and a not in _LEADS | _ANY_LIGHT for a, b in zip(said, said[1:])):
        return False  # "öche Licht aus" has a room in front, whichever that is.
    lamps = [w for w in said if _LAMP.fullmatch(w)]
    known = {w for w in words if _LAMP.fullmatch(w)}
    if mended:
        return {_LAMP_END.sub("", w) for w in lamps} <= {_LAMP_END.sub("", w) for w in known}
    return all(any(grammar.distance(word, name) <= _ALIKE * len(grammar.as_sounds(name)) for name in known) for word in lamps)


@lru_cache(maxsize=1)
def _words(words: "wording.Wording") -> frozenset[str]:
    return frozenset(word for sentence in words.sentences for word in sentence.split())


def _second_opinion(second, audio: np.ndarray) -> str:
    if second is None or not second.quick_enough(audio.size / 16000):
        return ""
    # It likes to write "Garagen-Tor". Only between letters: "18-20" stays.
    text = _tidy(re.sub(r"(?<=[a-zäöüß])-(?=[A-ZÄÖÜ])", "", polish(second.listen(audio))))
    woke, rest = split_wake(text)
    return rest if woke else text


def _sense(house: "House", area: "Area", session, heard: list[str], cut: bool) -> str | None:
    """The first version of these words that Jarvis knows what to do with. `cut`: the words as such are known to lead nowhere."""
    tries = [] if cut else list(heard)
    for text in heard:
        stripped = tail.sub("", text, count=1) if (tail := _WAKE_TAIL[persona.active()]).match(text) else ""
        tries += [t for t in (stripped, *(() if cut and not stripped else (_by_sound(house, area, network(house), stripped or text),))) if t]
    tries = list(dict.fromkeys(tries))
    verdicts = house.judge.ask(tries, area, session) if tries else []
    # A gate or a door only moves for words that were heard, never for some that merely sound like it.
    return next((text for text, verdict in zip(tries, verdicts)
                 if verdict.knows and _sound(house, text) and not (verdict.critical and text not in heard)), None)


# ------------------------------------------------------------------------------ by sound alone
def _by_sound(house: "House", area: "Area", net: grammar.Network, text: str) -> str | None:
    """The order of this house these words sound like. Of several orders in one sentence each must be clear."""
    pieces = _PARTS.split(text.strip(" .!?"))
    if 1 < len(pieces) < 4:
        found = [p if understood(house, area, p) else _one(house, area, net, p) for p in pieces]
        if all(found):
            return " und ".join(found)
    return _one(house, area, net, text)


def _one(house: "House", area: "Area", net: grammar.Network, text: str) -> str | None:
    found = _nearest(house, area, net, text)
    return None if found is None or other_thing(text, found) else found


def _nearest(house: "House", area: "Area", net: grammar.Network, text: str) -> str | None:
    fixed = correct(text, house)
    if fixed != text and understood(house, area, fixed) and grammar.distance(text, fixed) <= grammar.ONE[0] * max(len(grammar.as_sounds(fixed)), 1):
        return fixed
    found = grammar.guess(net, [text], grammar.ONE)
    return found.text if found else None


# ------------------------------------------------------------------------------ the step itself
def _fits(first: str, other: str, key: str) -> bool:
    """Whether a rescued order began the way the recording did, says what to do, and keeps every "um 19 Uhr" that was heard."""
    size, starts = len(grammar.as_sounds(key)), []
    for text in filter(None, (first, other)):  # What came long after the order was the television.
        words = text.split()
        while len(words) > 1 and len(grammar.as_sounds(" ".join(words[:-1]))) >= size:
            words.pop()
        starts.append(" ".join(words))
    begun = min((grammar.distance(grammar.as_sounds(text)[: size + 2], key) for text in starts), default=0.0)
    return begun <= _BEGUN * size and not _aimless(key) and all(set(_KEEPS.findall(text)) <= set(_KEEPS.findall(key)) for text in starts)


def _aimless(key: str) -> bool:
    """ "Licht im Büro" would switch it on. When it was not plainly heard, the end is missing and it may have been "aus"."""
    return bool(re.fullmatch(r"(?:das )?(?:licht|lichter|lampe|lampen) (?:im|am|in der|auf der) [\w-]+(?: bitte)?", key))


def _for_gemini(house: "House", found: list[Reading], transcript: "Transcript", plainly: str) -> bool:
    """A question of the world, heard well enough: no reading of it means anything in this house, so nobody else is asked."""
    said = wording.plain(plainly)
    return (bool(_ASKS.match(said)) and transcript.confidence >= _OPEN and not any(r.verdict.knows for r in found)
            and not (set(said.split()) - _SMALL) & _words(wording.of(house))
            and bool(transcript.readings) and transcript.readings[0].starts <= _LATE)


def _listen(house: "House", area: "Area", transcript: "Transcript", session) -> tuple[str | None, str]:
    """(better words or None, how they were found). "doubt": this may be an order, but nobody can say which. In a thread."""
    woke, plainly = split_wake(transcript.text)
    plainly = plainly if woke else transcript.text
    if _clear(house, transcript, plainly) and house.judge.ask([plainly], area, session)[0].knows:
        return plainly, "clear"
    drafts, other = _drafts(house, area, transcript), None
    found, choice = _at_first(house, area, drafts, transcript, session)
    if choice is None and _for_gemini(house, found, transcript, plainly):
        return None, "open"
    if choice is None:
        other = respell(_second_opinion(house.stt.second, transcript.audio[0]), house) if transcript.audio else None
        choice = choose(_asked_twice(house, area, session, found, other), transcript, second=True) if other else _alone(found, transcript)
    taken = choice.reading
    whole = taken is None or taken.plainly or not (taken.verdict.orders or taken.verdict.critical) or _sound(house, taken.text, True)
    if not whole:  # "Schnehlampe": the same order in the words of this house.
        same = [r for r in found if r.verdict.does == taken.verdict.does and r.clues["off"] <= _MENDED and _sound(house, r.text, True)]
        taken, whole = (max(same, key=Reading.worth), True) if same else (taken, False)
    if taken is not None and choice.sure and whole and (taken.verdict.knows or not taken.plainly):
        return taken.text, "second" if other else "search"
    if any(r.plainly and (r.verdict.orders or r.verdict.critical) for r in found):
        return None, "doubt"
    again = rescue(house, area, transcript, session, other)
    if again and (verdict := house.judge.ask([again], area, session)[0]) and (verdict.orders or verdict.critical):
        first = next((wording.plain(r.text) for r in found if r.plainly), "")
        # What was too doubtful a moment ago is no better for being heard twice.
        if (taken is not None and taken.verdict.does == verdict.does or not _clear_numbers(first, wording.plain(again))
                or not _fits(first, wording.plain(other or ""), wording.plain(again))):
            again = None
    return again, "rescue"


def prepare(house: "House") -> None:
    """Build everything the first sentence would otherwise wait for. In a thread."""
    network(house)
    wording.of(house)
    house.judge.prepare()


async def settle(house: "House", area_id: str | None, transcript: "Transcript", addressed: bool = True, session=None) -> "Transcript":
    """The transcript, with better words if there are any. Never raises.

    addressed: the sentence is surely meant for Jarvis. Without that it needs his name in front.
    """
    try:
        return await _settle(house, area_id, transcript, addressed, session)
    except Exception:  # noqa: BLE001 - The sentence as it was heard is always good enough to go on.
        log.warning("Zweiter Blick auf den Satz übersprungen", exc_info=True)
        return transcript


async def _settle(house, area_id, transcript, addressed, session=None):
    area = house.areas.get(area_id) if area_id else None
    if area is None or transcript.lang != "de" or not house.settings.get("brain.quick"):
        return transcript
    session = session or house.coordinator.sessions.get(area_id)
    if session is not None and (session.pending is not None or session.affair is not None):
        return transcript  # The answer to a question of Jarvis is no order.
    woke, text = split_wake(transcript.text)
    if not woke:
        text = transcript.text
        if not addressed:
            return transcript
    if len(text) > 160:
        return transcript
    if (spelled := respell(text, house)) != text:  # "Hofftor"
        text, transcript = spelled, replace(transcript, text=f"{persona.name()}, {spelled}" if woke else spelled)
    if transcript.sound is not None and (transcript.readings or transcript.audio) and house.stt.kroko is not None:
        better, how = await asyncio.to_thread(_listen, house, area, transcript, session)
        if how == "doubt":
            mark("misheard", how)
            # Not understood is better than the wrong light: the person hears that and says it again.
            return replace(transcript, text=text, confidence=-9.0)
        if how == "second" and better:
            # Both heard it and it makes sense here, however unsure the first one was.
            transcript = replace(transcript, confidence=max(transcript.confidence, -1.0), no_speech=0.0)
    elif not transcript.usable or len(text) < 4 or understood(house, area, text):
        return transcript
    else:
        better, how = await asyncio.to_thread(_by_sound, house, area, network(house), text), "sound"
    if not better or wording.plain(better) == wording.plain(text):
        return transcript
    mark("misheard", how)
    return replace(transcript, text=f"{persona.name()}, {better}" if woke else better, confidence=max(transcript.confidence, -1.0), no_speech=0.0)
