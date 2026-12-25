"""What Jarvis is going to say, worked out while the speaker still pauses.

The sentence heard so far is rehearsed in a copy of the house of its own (judge.py), with the dice thrown the same way as
for the real answer afterwards. So the wording is known before the sentence is over and its voice can be made meanwhile.
A guess that turns out wrong costs nothing but the head start. Nothing is switched and nothing is said from here.
"""

from __future__ import annotations

import asyncio
import random
import re
import shutil
import threading
import weakref
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .judge import Judge, Verdict

if TYPE_CHECKING:
    from ..areas import Area
    from ..house import House
    from .arbitration import AreaSession

# Questions back that say: something is missing in this sentence. A joke asks as well, but it goes on.
_GAPS = {"gap", "choose"}
_ASKS_BACK = re.compile(r"\?\s*$|\?.*\bnichts \w+\.$", re.S)


@dataclass(frozen=True)
class Rehearsed:
    text: str
    reply: str = ""
    verdict: Verdict = field(default_factory=lambda: Verdict(False))
    lacks: bool = False  # Jarvis would have to ask what was meant


class Ahead(Judge):
    """A copy apart from the one that weighs the readings: that one is needed at the same moment."""

    def __init__(self, house: "House"):
        super().__init__(house)
        self._turn = threading.Lock()
        # Several rooms waiting for each other in the shared threads held up the recognition. They wait outside.
        self._door = asyncio.Lock()
        self._dice, self._reply, self._pending, self._anrede = 0, "", None, None

    async def aside(self, work):
        async with self._door:
            return await asyncio.to_thread(work)

    def _fresh(self) -> None:
        before = self._shadow
        super()._fresh()
        if self._shadow is before:
            return
        weakref.finalize(self, shutil.rmtree, self._folder, True)
        coordinator = self._shadow.coordinator
        answer = coordinator.handle_text

        async def noted(talk, *args, **kwargs):
            reply, done = await answer(talk, *args, **kwargs)
            self._reply, self._pending = reply, talk.pending
            return reply, done

        coordinator.handle_text = noted
        coordinator._anrede = lambda turn: self._anrede

    async def _all(self, sentences, area, session):
        live, copy = self.house, self._shadow
        copy.phrases._recent = {key: list(said) for key, said in live.phrases._recent.items()}
        copy.skills.rng.setstate(live.skills.rng.getstate())
        random.seed(self._dice)
        return await super()._all(sentences, area, session)

    def rehearse(self, text: str, area: "Area", session: "AreaSession | None", dice: int, anrede: str | None) -> Rehearsed:
        """In a thread, never on the event loop. `dice`: the real answer starts from the same number."""
        with self._turn:
            self._dice, self._anrede, self._reply, self._pending = dice, anrede, "", None
            verdict = self.ask([text], area, session)[0]
            lacks = getattr(self._pending, "kind", None) in _GAPS or (
                self._pending is None and _ASKS_BACK.search(self._reply) is not None and not verdict.orders)
            return Rehearsed(text, self._reply, verdict, lacks)
