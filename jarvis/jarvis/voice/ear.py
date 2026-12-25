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
from typing import TYPE_CHECKING

import numpy as np

from .. import persona
from ..brain import quick, slots
from . import grammar, wording
from .correct import correct, other_thing
from .kroko import BOLD, CAREFUL
from .stt import foreground, polish, step
from .vad import talks
from .timing import mark
from .wake import split_wake

if TYPE_CHECKING:
    from ..areas import Area
    from ..house import House
    from .judge import Verdict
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
# What speaks for a reading of the recording, learned on spoken test sentences (benchmarks/ear_weights.py).
_WEIGHTS = {"sounds": 0.043, "tokens": 0.28, "wording": 0.029, "known_sentence": 0.73, "knows": 3.49, "orders": 1.12, "apart": -0.14, "off": -1.4}
# A sentence that switches something and is not what was plainly heard has to be close to it, by sound and by score.
_NEAR, _GAP, _CLEAR = 0.45, 25.0, 0.0
_NEAR_QUESTION = 0.3
_READINGS = 18


_ASKS = re.compile(r"(?:wie|was|wer|wen|wem|wann|wo|woher|wohin|warum|wieso|weshalb|welche[rsmn]?|ist|sind|hat|hast|habe?|haben|brennt|läuft|gibt|war|wird|darf|soll|muss)\b")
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
    verdict: "Verdict"
    plainly: bool = False  # what the recogniser wrote without any help

    def worth(self, weights: dict[str, float] = _WEIGHTS) -> float:
        return sum(weights[name] * value for name, value in self.clues.items())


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
    if len(grammar.as_sounds(other)) < _MOSTLY * len(grammar.as_sounds(first)):
        return False  # "Man mag zwei Grad wärmer" had a room in front. Leaving it out would warm this one.
    return set(_KEEPS.findall(first)) <= set(_KEEPS.findall(other))


def readings(house: "House", area: "Area", transcript: "Transcript", session=None) -> list[Reading]:
    """Everything this recording could have been, each with what speaks for it. In a thread."""
    engine = house.stt.kroko
    words = wording.of(house)
    heard: dict[str, tuple[str, float, int]] = {}
    plainly = split_wake(transcript.text)[1] if split_wake(transcript.text)[0] else transcript.text
    for reading in (*transcript.readings, *engine.listen(transcript.sound, words, lean=CAREFUL), *engine.listen(transcript.sound, words, lean=BOLD)):
        woke, rest = split_wake(polish(reading.text))
        text = _tidy(rest if woke else polish(reading.text))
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
    verdicts = house.judge.ask([text for _, (text, _, _) in ranked], area, session)
    out = []
    for (key, (text, score, tokens)), verdict in zip(ranked, verdicts):
        apart = grammar.distance(first, key)
        clues = {
            "sounds": score - top, "tokens": float(tokens), "wording": words.of(key), "known_sentence": float(key in words.sentences),
            "knows": float(verdict.knows), "orders": float(bool(verdict.orders) or verdict.critical), "apart": apart,
            "off": apart / max(len(grammar.as_sounds(key)), 1),
        }
        out.append(Reading(plainly if key == first else text, clues, verdict, key == first))
    return out


def choose(found: list[Reading], weights: dict[str, float] = _WEIGHTS, near: float = _NEAR, gap: float = _GAP, clear: float = _CLEAR) -> Reading | None:
    """The best reading. None when it is what was heard in the first place, or when nothing is sure enough."""
    best = _likeliest(found, weights, near, gap, clear)
    taken = best or next((r for r in found if r.plainly), None)
    return (_swallowed(found, taken, weights) if taken else None) or best


def _likeliest(found: list[Reading], weights: dict[str, float], near: float, gap: float, clear: float) -> Reading | None:
    first = next((wording.plain(r.text) for r in found if r.plainly), "")
    asks_gemini = any(r.plainly and r.verdict.open for r in found)
    allowed = [r for r in found if r.plainly or not (r.verdict.orders or r.verdict.critical) or (
        r.clues["off"] <= near and -r.clues["sounds"] <= gap and _faithful(first, wording.plain(r.text)))]
    allowed = [r for r in allowed if r.plainly or not other_thing(first, wording.plain(r.text))]
    if asks_gemini:  # An open question only becomes one for the house when it nearly was one.
        allowed = [r for r in allowed if r.plainly or r.verdict.orders or r.verdict.critical or r.clues["off"] <= _NEAR_QUESTION]
    if not allowed:
        return None
    best = max(allowed, key=lambda r: r.worth(weights))
    if best.plainly or best.verdict.open:
        return None  # What Gemini answers stays as it was said: "Halogen" is not "hallo", however common that is here.
    if best.verdict.orders or best.verdict.critical:
        # Another order that is nearly as likely: "Küche" or "Kirche" may stay open, the room of a light may not.
        rival = max((r.worth(weights) for r in found if r.verdict.knows and r.verdict.orders != best.verdict.orders), default=-math.inf)
        if best.worth(weights) - rival < clear:
            return None
    return best


def _swallowed(found: list[Reading], taken: Reading, weights: dict[str, float]) -> Reading | None:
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
    return max(longer, key=lambda r: r.worth(weights), default=None)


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
_ALIKE = 0.25  # how far the name of a lamp may be from a real one, for each sound
_TALKED_OVER = -0.25  # so unsure that another voice may lie over the sentence
_SURE = -0.1  # a question heard this clearly needs no second opinion


def rescue(house: "House", area: "Area", transcript: "Transcript", session=None) -> str | None:
    """Listen again, differently, to a sentence nobody here can make sense of. In a thread.

    Kroko once more without the television that went on talking after the order, then a second recogniser (second.py),
    and when somebody else is talking, both once more with the speaker's voice alone (isolate.py).
    What they hear only counts when Jarvis knows what to do with it. A question for Gemini takes the better ears.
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
    other = _second_opinion(second, heard[0])
    if other and (found := _sense(house, area, session, [other], cut=False)):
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
    taken = choose(found) or next((r for r in found if r.plainly), None)
    return taken.text if taken is not None and taken.verdict.knows and _sound(house, taken.text) else None


def _sound(house: "House", text: str) -> bool:
    """Whether a rescued order is whole: with its start, and without a lamp nobody has. That one would switch the room."""
    if _HEADLESS.match(text):
        return False
    known = {word for sentence in wording.of(house).sentences for word in sentence.split() if _LAMP.fullmatch(word)}
    return all(any(grammar.distance(word, name) <= _ALIKE * len(grammar.as_sounds(name)) for name in known)
               for word in wording.plain(text).split() if _LAMP.fullmatch(word))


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
    found = grammar.guess(net, [text])
    return found.text if found and found.safe(grammar.ONE) else None


# ------------------------------------------------------------------------------ the step itself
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
    if transcript.sound is not None and (transcript.readings or transcript.audio) and house.stt.kroko is not None:
        found = await asyncio.to_thread(readings, house, area, transcript, session)
        best = choose(found)
        better, how = (best.text, "search") if best else (None, "")
        taken = best or next((r for r in found if r.plainly), None)
        if (taken is None or not taken.verdict.knows) and (again := await asyncio.to_thread(rescue, house, area, transcript, session)):
            better, how = again, "rescue"
    elif not transcript.usable or len(text) < 4 or understood(house, area, text):
        return transcript
    else:
        better, how = await asyncio.to_thread(_by_sound, house, area, network(house), text), "sound"
    if not better or wording.plain(better) == wording.plain(text):
        return transcript
    mark("misheard", how)
    return replace(transcript, text=f"{persona.name()}, {better}" if woke else better, confidence=max(transcript.confidence, -1.0), no_speech=0.0)
