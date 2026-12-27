"""What today or tomorrow brings, from what the house itself knows: "Was steht heute an?", "Tagesüberblick".

Reminders, alarm clocks and planned switching with their time, standing orders due on that day, notes that name the day
and the to-do list. Nothing is asked of Gemini, and nothing private leaves the house. A calendar is not connected.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .. import overview
from ..agenda import DAYS, MONTHS
from ..lists import TODO
from . import when
from .orders import _GET_UP
from .tools import Turn

if TYPE_CHECKING:
    from ..house import House

_DAY = r"(?P<day>heute|morgen)"
_MORE = r"(?: (?:noch|so|alles|denn|bei uns|bei mir|im haus|zu hause))*"
_ASKED = re.compile(
    rf"^(?:und )?(?:was steht{_MORE}(?: {_DAY})?{_MORE} an"
    rf"|was (?:habe ich|haben wir){_MORE} (?P<day2>heute|morgen){_MORE} (?:vor|geplant)"
    rf"|was (?:passiert|läuft|geschieht){_MORE} (?P<day3>heute|morgen){_MORE} (?:im haus|automatisch|von (?:selbst|allein))"
    r"|(?:(?:gib|gebe|mach|sag)(?: mir| uns)?(?: bitte| mal)* )?(?:einen |den |meinen |unseren )?(?:kurzen )?"
    r"(?:tagesüberblick|tagesübersicht|tagesbericht|morgenbericht|überblick über den tag)(?: (?:für )?(?P<day4>heute|morgen))?)$")
_GREETING = re.compile(r"^(?:einen )?(?:schönen )?guten morgen (?=\w)")
SPOKEN = 5


class Daily:
    def __init__(self, house: "House"):
        self.house = house

    def reply(self, text: str, turn: Turn) -> str | None:
        greeted = _GREETING.match(text)
        match = _ASKED.match(_GREETING.sub("", text))
        if match is None:
            return None
        now = datetime.now(self.house.settings.tz)
        tomorrow = any(match[key] == "morgen" for key in ("day", "day2", "day3", "day4"))
        day = now.date() + timedelta(days=tomorrow)
        name = "Morgen" if tomorrow else "Heute"
        parts = [f"{name} ist {DAYS[day.weekday()]}, der {day.day}. {MONTHS[day.month - 1]}."]
        if greeted:
            parts.insert(0, "Guten Morgen.")
        if not tomorrow and (outside := self.house.household.outside()):
            parts.append(outside)
        events = self._events(day, now, turn)
        parts += [f"Um {when.human_clock(at)}: {what}." for at, what in events[:SPOKEN]]
        if len(events) > SPOKEN:
            more = len(events) - SPOKEN
            parts.append(f"Dazu {more} {'weiterer Punkt' if more == 1 else 'weitere Punkte'}, alle stehen auf der Seite Abläufe.")
        notes = [line.rstrip(". ") for line in self.house.household.note_lines(turn) if _names(line, day)][:3]
        if notes:
            parts.append(f"Notiert ist: {'. '.join(notes)}.")
        tasks = [row["text"] for row in self.house.lists.items(TODO)]
        if tasks:
            parts.append(f"Auf der {TODO} {'steht' if len(tasks) == 1 else 'stehen'} {overview.joined(tasks, 4)}.")
        if not (events or notes or tasks):
            parts.append(f"Für {name.lower()} ist {'' if tomorrow else 'sonst '}nichts vorgemerkt.")
        return " ".join(parts)

    def _events(self, day, now: datetime, turn: Turn) -> list[tuple[datetime, str]]:
        """What still happens on this day, in order: what was set in this area, and every standing order of the house."""
        house, tz, found = self.house, now.tzinfo, []
        for timer in house.timers.list(turn.area.id):
            at = datetime.fromtimestamp(timer["due_at"], tz)
            if at.date() == day and (timer["kind"] != "timer" or timer["label"] == "Wecker"):
                found.append((at, timer["label"]))
        begin = max(now, datetime(day.year, day.month, day.day, tzinfo=tz)).timestamp()
        for rule in house.agenda.list():
            due = house.agenda.on_day(rule, day, begin)
            if due is None:
                continue
            what = "Wecker" if rule.say == _GET_UP else rule.say if rule.say and not rule.actions else house.agenda.what_text(rule)
            found.append((datetime.fromtimestamp(due, tz), re.sub(r"^(?:Erinnerung|Hinweis): ", "", what).rstrip(". ")))
        return sorted(found, key=lambda item: item[0])


def _names(note: str, day) -> bool:
    """The note names this day: "donnerstags", "jeden Donnerstag", "am 3. Mai", "3.5."."""
    text = note.casefold()
    return bool(re.search(rf"\b{DAYS[day.weekday()].casefold()}s?\b|\b0?{day.day}\. ?(?:{MONTHS[day.month - 1].casefold()}\b|0?{day.month}\.)", text))
