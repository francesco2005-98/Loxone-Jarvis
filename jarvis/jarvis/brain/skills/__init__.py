"""General skills that need neither Gemini nor the internet: arithmetic, calendar, world clock, kitchen, small talk.

Asked after routines, rules, lists and notes and before everything that switches. A sentence that is not understood
completely returns None and takes its usual way, because half an answer is worse than the one of Gemini.
Nothing in this package switches anything. The one thing it may start is a timer, after a yes.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ... import __version__, persona, undo
from .. import quick, when
from ..confirm import Answer, classify
from ..phrases import fill
from ..tools import Pending, Turn
from . import calc, chance, clock, days, kitchen, letters, memory, sky, talk, tally, units
from .words import clock_text, count, joined, normal, same

if TYPE_CHECKING:
    from ...house import House

log = logging.getLogger(__name__)

FRESH_S = 120.0
# "Gute Nacht" is a scene in some houses, and then it is an order and no greeting.
_MAYBE_SCENE = {"morgen", "abend", "nacht", "tschüss", "wochenende", "appetit"}
_YES_BUT = re.compile(r"(?:(?:ja|nein|gerne?|lieber|okay|klar|mach|stell ihn|stell) )*(?:auf |für )?(\d{1,3}) minuten?")
_TROUBLE = re.compile(r"fehl|getrennt|abgelehnt|antwortet nicht|nicht erreichbar|nicht bereit|keinen ton|nicht bestätigt|verpasst", re.I)


@dataclass
class Last:
    """The previous answer of an area, for "und mal drei", "noch einen" or "und in Tokio"."""

    kind: str
    reply: str
    at: float
    undo: Any
    result: calc.Result | None = None


class Skills:
    def __init__(self, house: "House", rng: random.Random | None = None):
        self.house = house
        self.rng = rng or random.Random()
        self.talk = talk.Talk(self.rng)
        self._last: dict[str, Last] = {}
        self._tally: dict[str, tally.Tally] = {}

    def now(self) -> datetime:
        return datetime.now(self.house.settings.tz)

    async def handle(self, turn: Turn) -> str | None:
        """The reply, or None when this sentence is for somebody else."""
        if turn.lang != "de" or len(turn.text) > 300:
            return None
        text = same(normal(turn.text)) or ("hallo" if re.match(r"\W*(?:hallo|hi)\b", turn.text, re.I) else "")
        if not text:
            return None
        last = self._fresh(turn)
        for kind, part in (("talk", self._talk), ("system", self._system), ("tally", self._count), ("memory", self._memory), ("kitchen", self._kitchen),
                           ("calc", self._calc), ("units", self._units), ("days", self._days), ("clock", self._clock), ("sky", self._sky),
                           ("chance", self._chance), ("letters", self._letters)):
            try:
                found = part(text, turn, last)
            except Exception:  # noqa: BLE001  every order passes through here, and none may fail over a sum
                log.exception("skill %s failed", kind)
                continue
            if found is None:
                continue
            reply, extra = found if isinstance(found, tuple) else (found, None)
            result = extra if isinstance(extra, calc.Result) else None
            kind = extra if isinstance(extra, str) else kind
            self._last[turn.area.id] = Last(kind, reply, time.monotonic(), getattr(turn.session, "undo", None), result)
            return reply
        return None

    def _fresh(self, turn: Turn) -> Last | None:
        """Only while nothing else was said or switched since: "plus 10 Prozent" after a lamp means the lamp."""
        last = self._last.get(turn.area.id)
        if last is None or time.monotonic() - last.at > FRESH_S or turn.session is None:
            return None
        if turn.session.last_spoken not in ("", last.reply) or turn.session.undo is not last.undo:
            return None
        return last

    # ------------------------------------------------------------ the parts
    def _talk(self, text: str, turn: Turn, last: Last | None):
        found = self.talk.answer(text, last.kind if last else "")
        if found is None:
            return None
        template, key = found
        if key in _MAYBE_SCENE and self._scene(turn, text):
            return None
        reply = fill(persona.hers(template) if persona.is_friday() else template, anrede=self.house.coordinator._anrede(turn))
        if key == "morgen" and (extra := memory.birthday_today(self.house.household.note_lines(turn), self.now().date())):
            reply += f" {extra}"
        return reply, key

    def _scene(self, turn: Turn, text: str) -> bool:
        command = quick.parse(text)
        if command is not None and command.kind != "mood":
            return True
        if command is not None and quick.targets(self.house, turn.area, command)[0]:
            return True
        return any(name.casefold() == text for entry in self.house.catalog.entries(only_allowed=True) for name in (entry.name, *entry.aliases))

    def _system(self, text: str, turn: Turn, last: Last | None) -> str | None:
        what = talk.about(text)
        house = self.house
        if what is None:
            return None
        if what == "version":
            return f"Hier läuft Version {__version__.replace('.', ' Punkt ')}."
        if what == "uptime":
            began = datetime.fromtimestamp(house.started_at, house.settings.tz)
            seconds = max(0, int(self.now().timestamp() - house.started_at))
            if seconds >= 86400:
                span = count(seconds // 86400, "einem Tag", "Tagen")
            elif seconds >= 60:
                span = when.human_duration(seconds // 60 * 60).replace("eine ", "einer ", 1)
            else:
                return "Ich bin gerade erst gestartet."
            return f"Seit {span}, genau seit {days.on_day(began.date(), self.now().date()).removeprefix('am ')} um {clock_text(began)}."
        if what == "mics":
            mics = list(house.mics.mics.values())
            if not mics:
                return "Es ist noch kein Mikrofon eingerichtet."
            off = [m.label for m in mics if not m.connected]
            if not off:
                return f"{'Das Mikrofon ist' if len(mics) == 1 else f'Alle {len(mics)} Mikrofone sind'} verbunden: {joined([m.label for m in mics])}."
            on = len(mics) - len(off)
            return f"{on or 'Keines'} von {len(mics)} {'ist' if on < 2 else 'sind'} verbunden. Es {'fehlt' if len(off) == 1 else 'fehlen'} {joined(off)}."
        if what.startswith("link:"):
            server = house.miniserver if what.endswith("miniserver") else house.audioserver
            name = "Miniserver" if server is house.miniserver else "Audioserver"
            return f"Ja, die Verbindung zum {name} steht." if server.connected else f"Nein, der {name} ist gerade nicht verbunden."
        found = next((e for e in house.events.recent(200) if e["kind"] not in ("voice", "security") and _TROUBLE.search(e["title"])), None)
        if found is None:
            return "In letzter Zeit ist mir kein Fehler aufgefallen."
        at = datetime.fromtimestamp(found["ts"], house.settings.tz)
        ago = (self.now().date() - at.date()).days
        day = {0: "heute", 1: "gestern"}.get(ago) or days.on_day(at.date(), self.now().date())
        return f"Zuletzt {day} um {clock_text(at)}: {found['title']}. Näheres steht im Protokoll."

    def _count(self, text: str, turn: Turn, last: Last | None) -> str | None:
        return tally.answer(text, self._tally.setdefault(turn.area.id, tally.Tally()), self.now().timestamp(), _capitals(turn.text))

    def _memory(self, text: str, turn: Turn, last: Last | None) -> str | None:
        return memory.answer(text, self.house.household.note_lines(turn), self.now().date())

    def _kitchen(self, text: str, turn: Turn, last: Last | None) -> str | None:
        found = kitchen.answer(text)
        if found is None:
            return None
        reply, offer = found
        if offer is None:
            return reply
        question = f"Soll ich einen Timer auf {when.human_duration(offer.seconds)} stellen?"
        turn.pending = Pending("skill_timer", question, state={"seconds": offer.seconds, "label": offer.label}, person_id=turn.person_id)
        return f"{reply} {question}"

    @staticmethod
    def yes_or_no(text: str) -> Answer:
        """The answer to an offered timer, which may be more casual than one about a gate: "Ja, auf 6 Minuten", "Gern"."""
        said = normal(text)
        if _YES_BUT.fullmatch(said):
            return Answer.YES
        answer = classify(text)
        if answer != Answer.UNCLEAR:
            return answer
        if re.fullmatch(r"(?:gern|gerne|klar|sicher|unbedingt|bitte|jo|jep|sehr gern|sehr gerne|mach das|tu das|stell ihn|ja mach(?:e)?|ja gerne?|aber gerne?)(?: bitte| mal| danke)?", said or text.strip(" .!").lower()):
            return Answer.YES
        return Answer.NO if re.fullmatch(r"(?:nö|nee|lass|lass mal|lieber nicht|nicht nötig|passt schon|schon gut)(?: danke)?", said) else Answer.UNCLEAR

    def confirm(self, state: dict, turn: Turn) -> str:
        """The yes to the offered timer, also "Ja, auf 6 Minuten"."""
        if (said := _YES_BUT.fullmatch(normal(turn.text))) and int(said[1]):
            state = state | {"seconds": int(said[1]) * 60}
        timer = self.house.timers.add(kind="timer", due_at=time.time() + state["seconds"], label=state["label"], text="",
                                      bereich_id=turn.area.id, lang=turn.lang, origin=turn.origin)
        if (last := undo.record(turn)) is not None:
            last.timers.append(timer["id"])
        turn.done.append(f"timer {state['label']}")
        return self.house.phrases.pick("timer_set", turn.lang, anrede=self.house.coordinator._anrede(turn), wert=when.human_duration(state["seconds"]))

    def _calc(self, text: str, turn: Turn, last: Last | None):
        return calc.answer(text, last.result if last else None)

    def _units(self, text: str, turn: Turn, last: Last | None) -> str | None:
        return units.answer(text)

    def _days(self, text: str, turn: Turn, last: Last | None) -> str | None:
        if "heute" in text and quick.parse(turn.text) is not None:
            return None  # Today's date has its own phrases.
        return days.answer(text, self.now().date(), self.house.settings.get("house.location") or "")

    def _clock(self, text: str, turn: Turn, last: Last | None) -> str | None:
        return clock.answer(text, self.now(), goes_on=bool(last and last.kind == "clock"))

    def _sky(self, text: str, turn: Turn, last: Last | None) -> str | None:
        return sky.answer(text, self.now(), (self.house.settings.get("house.lat"), self.house.settings.get("house.lon")))

    def _chance(self, text: str, turn: Turn, last: Last | None) -> str | None:
        said = re.sub(r"^(?:hey |okay )?(?:jarvis|friday)[,.! ]+|^(?:bitte|mal)[, ]+", "", turn.text.strip(), flags=re.I)
        return chance.answer(text, said, self.rng)

    def _letters(self, text: str, turn: Turn, last: Last | None) -> str | None:
        return letters.answer(text, _capitals(turn.text))


def _capitals(text: str) -> dict[str, str]:
    """How each word was written, to say a name back the way the transcript has it."""
    return {word.lower(): word for word in re.findall(r"[\wäöüßÄÖÜé-]+", text) if word[:1].isupper()}
