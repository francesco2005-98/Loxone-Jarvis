"""A second try for a sentence the house does not understand.

An order that is understood goes its way untouched and costs nothing extra. Only when no local rule knows what to
do with the words, Jarvis looks whether they sound nearly like an order of this house (grammar.py). If that is not
clear enough, he listens to the same recording once more, now leaning on the words of orders, and needs both
versions to point to the same sentence. Whatever stays unclear is passed on as it was heard.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from ..brain import quick, slots
from . import grammar
from .correct import correct
from .timing import mark
from .wake import split_wake

if TYPE_CHECKING:
    from ..areas import Area
    from ..house import House
    from .stt import Transcript

log = logging.getLogger(__name__)

# Words orders are made of. In the first try they would pull questions towards orders, so only the second try has them.
_ORDER_WORDS = (
    "Licht Lichter Lampe Rollos Rollo Rollladen Rollläden Jalousie Jalousien Raffstore Heizung Fenster Stimmung Szene Timer Prozent "
    "Grad Musik Lautstärke runter hoch heller dunkler wärmer kälter Dimm Mach Schalte Fahr Stell Schließ Öffne Stopp Garagentor "
    "Alarmanlage Einkaufsliste Erinnere Weck Bescheid einschalten ausschalten rückgängig"
).split()
_AGAIN_SCORE = 1.0
_NETWORK_AGE_S = 600  # Moods arrive after the start and are renamed without a new revision.
# Two versions of one sentence differ in a few sounds. More than that, and the second one is another sentence.
_SAME_SENTENCE = 0.4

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


def words(house: "House", area_id: str | None) -> list[str]:
    """Single words for the second try: those of the names in this house, then those of orders."""
    names = re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", house.coordinator._stt_prompt(area_id))
    return list(dict.fromkeys([*names, *_ORDER_WORDS]))[:120]


def _first_part(text: str) -> str:
    return _PARTS.split(text)[0]


async def _by_sound(house: "House", area: "Area", net: grammar.Network, text: str, other: str = "") -> str | None:
    """The order of this house these words sound like. Of several orders in one sentence each must be clear."""
    pieces = _PARTS.split(text.strip(" .!?"))
    if 1 < len(pieces) < 4:
        found = [p if understood(house, area, p) else await _one(house, area, net, p, "") for p in pieces]
        if all(found):
            return " und ".join(found)
    return await _one(house, area, net, text, other)


async def _one(house: "House", area: "Area", net: grammar.Network, text: str, other: str) -> str | None:
    fixed = correct(text, house)
    if fixed != text and understood(house, area, fixed) and _apart(text, fixed) <= grammar.ONE[0]:
        return fixed
    found = await asyncio.to_thread(grammar.guess, net, [text, other])
    return found.text if found and found.safe(grammar.TWO if other else grammar.ONE) else None


def _apart(first: str, second: str) -> float:
    return grammar.distance(first, second) / max(len(grammar.as_sounds(second)), 1)


async def settle(house: "House", area_id: str | None, pcm: bytes, transcript: "Transcript", addressed: bool = True) -> "Transcript":
    """The transcript, with better words if the first ones made no sense in this house. Never raises.

    addressed: the sentence is surely meant for Jarvis. Without that it needs his name in front.
    """
    try:
        return await _settle(house, area_id, pcm, transcript, addressed)
    except Exception:  # noqa: BLE001 - The sentence as it was heard is always good enough to go on.
        log.warning("Zweiter Blick auf den Satz übersprungen", exc_info=True)
        return transcript


async def _settle(house, area_id, pcm, transcript, addressed):
    area = house.areas.get(area_id) if area_id else None
    if area is None or transcript.lang != "de" or not transcript.usable or not house.settings.get("brain.quick"):
        return transcript
    woke, text = split_wake(transcript.text)
    if not woke:
        text = transcript.text
        if not addressed:
            return transcript
    session = house.coordinator.sessions.get(area_id)
    if session is not None and (session.pending is not None or session.affair is not None):
        return transcript  # The answer to a question of Jarvis is no order.
    if len(text) < 4 or len(text) > 90 or understood(house, area, text):
        return transcript
    net = network(house)
    better, how = await _by_sound(house, area, net, text), "sound"
    if better is None and (grammar.may_be_order(text) or grammar.may_be_order(_first_part(text))):
        again = await asyncio.to_thread(house.stt.again, pcm, words(house, area_id), _AGAIN_SCORE)
        heard = split_wake(again)
        again, how = heard[1] if heard[0] else again, "again"
        if again and again != text and _apart(text, again) <= _SAME_SENTENCE and not grammar.invented(text, again):
            better = again if understood(house, area, again) else await _by_sound(house, area, net, again, text)
    if not better or re.findall(r"\w+", better.casefold()) == re.findall(r"\w+", text.casefold()):
        return transcript
    mark("misheard", how)
    return replace(transcript, text=f"Jarvis, {better}" if woke else better)
