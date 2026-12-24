"""Announcements in other rooms, a thank-you, and a "Stopp" that has nothing to stop.

"Sag im ganzen Haus: Das Essen ist fertig", "Sag in der Küche, dass ich gleich komme", "Durchsage: Wir fahren los".
Only spoken, through the loudspeakers that already carry the answers. Nothing is ever switched here.
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING

from .. import overview, persona
from . import dialog, quick, saying
from .tools import Turn

if TYPE_CHECKING:
    from ..house import House

_LEAD = r"(?:(?:hey |ok )?(?:jarvis|friday)[, ]+)?(?:bitte )?(?:kannst du |könntest du )?(?:bitte )?"
_ALL = r"(?:im ganzen haus|im haus|überall|in allen räumen|in jedem raum|in allen zimmern|allen(?: im haus)?|alle)"
# With a colon or "dass" it is clear where the message starts, otherwise only for the whole house.
_SAY = re.compile(rf"^{_LEAD}(?:sag|sage|richte|ruf|rufe|melde)(?: (?:bitte|mal|doch))* (?P<where>{_ALL}|(?:im|in der|in dem|auf der|auf dem) [\w-]+(?: [\w-]+)?)"
                  r"(?: bescheid| durch| aus)?(?:\s*:\s*|,?\s+(?=dass\b))(?P<what>.+)$", re.I)
_SAY_ALL = re.compile(rf"^{_LEAD}(?:sag|sage|ruf|rufe|melde)(?: (?:bitte|mal|doch))* (?P<where>(?!alle\b){_ALL})(?: bescheid| durch)?,? (?!(?:bescheid|durch|wenn|sobald|falls|ob|wie|was|wer|wann)\b)(?P<what>\S+ .+)$", re.I)
_DINNER = re.compile(rf"^{_LEAD}(?:ruf|rufe|hol|hole) (?:(?:bitte|mal) )*(?:alle|die familie|die kinder|alle leute) zum (?P<meal>essen|frühstück|mittagessen|abendessen)$", re.I)
_CALL = re.compile(rf"^{_LEAD}(?:(?:mach|mache)(?: (?:bitte|mal))? (?:eine )?)?durchsage(?: (?P<where>{_ALL}|(?:im|in der) [\w-]+))?\s*[:,]?\s+(?P<what>\S.*)$", re.I)
_THANKS = re.compile(r"(?:(?:ok|okay|super|gut|prima|perfekt|toll|sehr gut) )?(?:vielen |herzlichen |besten |lieben |tausend )?(?:dank|danke(?:schön| schön| sehr| dir| ihnen| vielmals)?)(?: (?:jarvis|friday|dir|dafür|schön))*(?: das (?:wars|war s|war es|war alles|wäre alles|ist alles)(?: (?:schon|für heute|erstmal|dann))*)?|"
                     r"das (?:wars|war es|war alles)(?: (?:schon|für heute|erstmal|dann|danke))*")
_WELCOME = ("Gern geschehen", "Jederzeit", "Stets zu Diensten")
MAX_TEXT = 300


class Messages:
    def __init__(self, house: "House"):
        self.house = house

    async def handle(self, turn: Turn) -> str | None:
        if turn.lang != "de" or len(turn.text) > MAX_TEXT + 60:
            return None
        said = dialog.plain(turn.text)
        if _THANKS.fullmatch(said):
            name = self.house.coordinator._anrede(turn)
            return f"{persona.voiced(random.choice(_WELCOME))}{f', {name}' if name else ''}."
        if re.fullmatch(r"stopp?|halt|halt an|anhalten", said):
            return "Gerade läuft nichts, was ich so stoppen könnte. Sagen Sie zum Beispiel „Musik aus“ oder „Stopp den Timer“."
        return self._announce(turn)

    def _announce(self, turn: Turn) -> str | None:
        text = re.sub(r"\s+", " ", turn.text).strip()
        if dinner := _DINNER.match(text.strip(" .!?")):
            text = f"Durchsage: Das {dinner['meal'].capitalize()} ist fertig"
        match = _SAY.match(text) or _CALL.match(text) or _SAY_ALL.match(text)
        if match is None:
            return None
        where, message = (match["where"] or "überall").lower(), match["what"].strip(" .\"„“")
        if not message:
            return None
        house = self.house
        if re.fullmatch(_ALL, where):
            areas = [a for a in house.areas.list() if a.zone_uuid]
        else:
            rooms = dialog.places(where, house.coordinator.room_names(), None)
            areas = [a for a in house.areas.list() if a.zone_uuid and (set(a.rooms) & set(rooms or []) or quick._room_key(a.name) in {quick._room_key(r) for r in rooms or []})]
            if not areas:
                place = saying.room_phrase(rooms[0]) if rooms and rooms[0] in house.coordinator.room_names().values() else ""
                return f"{place[:1].upper()}{place[1:]} habe ich keinen Lautsprecher." if place else None
        if not areas:
            return "Es ist kein Lautsprecher zugeordnet. Das lässt sich auf der Mikrofonseite einstellen."
        # A clause cannot stand alone: "dass das Essen fertig ist" is passed on as one.
        spoken = f"Ich soll ausrichten, {message[:1].lower()}{message[1:]}." if message.lower().startswith("dass ") else f"{message[:1].upper()}{message[1:]}"
        spoken = spoken if spoken[-1] in ".!?" else spoken + "."
        here = turn.area.zone_uuid
        elsewhere = [a for a in areas if a.zone_uuid != here]
        if elsewhere:
            house.background(house.speech.say(spoken, "de", elsewhere), "announce")
        turn.done.append("Durchsage: " + ", ".join(a.name for a in areas))
        # The room that is listening hears it as the answer.
        if len(elsewhere) < len(areas):
            return spoken
        return f"Ich sage es {overview.joined([saying.room_phrase(a.name) for a in elsewhere])}."
