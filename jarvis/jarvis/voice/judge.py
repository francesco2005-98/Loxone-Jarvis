"""Would Jarvis know what to do with this sentence? Asked for every reading of a recording, before anything happens.

The answer comes from the real routing in a copy of the house without any connection (tryout.py). The copy is made
ahead of time and thrown away after a sentence that changed something in it.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import persona, tryout, undo
from .arbitration import AreaSession
from .timing import active_switch, voice_trace

if TYPE_CHECKING:
    from ..areas import Area
    from ..house import House

log = logging.getLogger(__name__)

_AGE_S = 900  # lists, timers and rules change without a revision
# A local answer that only says that nothing was understood.
_LOST = re.compile(r"finde ich (?:hier )?(?:nicht|kein)|nicht verstanden|Was genau|Welches Gerät|meinen Sie|kenne ich nicht|habe ich nicht|nichts geändert|"
                   r"Sagen Sie|nichts geschaltet|Welche Geräte", re.I)


@dataclass(frozen=True)
class Verdict:
    knows: bool  # there is a local rule for it
    orders: tuple[tuple[str, str], ...] = ()  # what would be sent
    critical: bool = False  # a gate, a door or the alarm
    open: bool = False  # it would go to Gemini


def _undo(real: undo.Undo | None) -> undo.Undo | None:
    """What could be taken back, for the copy: known, but without the calls that would really do it."""
    return None if real is None else undo.Undo(None, real.at, dict(real.devices), list(real.rules), list(real.timers), [lambda: True for _ in real.others])


class Judge:
    def __init__(self, house: "House"):
        self.house = house
        self._lock = threading.Lock()
        self._shadow: Any = None
        self._folder: Path | None = None
        self._key: tuple | None = None
        self._made = 0.0
        self._sent: list = []
        self._gemini: list = []

    def _revision(self) -> tuple:
        return self.house.catalog.revision, self.house.areas.revision, persona.active()

    def prepare(self) -> None:
        """Make the copy if there is none or the old one is stale. Runs in a thread; about a tenth of a second."""
        with self._lock:
            self._fresh()

    def _fresh(self) -> None:
        if self._shadow is not None and self._key == self._revision() and time.monotonic() - self._made < _AGE_S:
            tryout.refresh(self.house, self._shadow)
            return
        self._drop()
        folder = Path(tempfile.mkdtemp(prefix="jarvis-judge-"))
        self._folder, key = folder, self._revision()
        self._shadow = tryout._copy(self.house, folder)
        self._sent, self._gemini = tryout.rehearse(self.house, self._shadow)
        self._key, self._made = key, time.monotonic()

    def _drop(self) -> None:
        shadow, folder, self._shadow, self._folder = self._shadow, self._folder, None, None
        if shadow is not None:
            try:
                shadow.feedback.close()
                shadow.db.close()
            except Exception:  # noqa: BLE001
                log.debug("copy of the house not closed", exc_info=True)
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)

    def close(self) -> None:
        with self._lock:
            self._drop()

    def ask(self, sentences: list[str], area: "Area", session: AreaSession | None = None) -> list[Verdict]:
        """In a thread, never on the event loop."""
        with self._lock:
            active_switch.set(None)  # The record of the real sentence is not touched.
            voice_trace.set(None)
            self._fresh()
            return asyncio.run(self._all(sentences, area, session))

    async def _all(self, sentences: list[str], area: "Area", session: AreaSession | None) -> list[Verdict]:
        out = []
        changed = False
        for sentence in sentences:
            try:
                verdict, did = await self._one(sentence, area, session)
            except Exception:  # noqa: BLE001 - A sentence the copy stumbles over is just not known.
                log.debug("sentence not judged", exc_info=True)
                verdict, did = Verdict(False), True
            changed = changed or did
            out.append(verdict)
        if changed:
            self._made = -_AGE_S  # Timers and lists of the copy are no longer those of the house.
        return out

    async def _one(self, sentence: str, area: "Area", session: AreaSession | None) -> tuple[Verdict, bool]:
        self._sent.clear()
        self._gemini.clear()
        if session is None:
            talk = AreaSession(area.id)
        else:  # "Mach sie wieder aus" needs to know what was talked about.
            talk = replace(session, candidates={}, history=list(session.history), last_targets=list(session.last_targets), route={},
                           pending=None, affair=None, suggestion=None, undo=_undo(session.undo),
                           topic=replace(session.topic, person_id=None) if session.topic else None, last_order=copy.copy(session.last_order))
        reply, done = await self._shadow.coordinator.handle_text(talk, area, sentence, "de", tryout.PERSON)
        orders = tuple((str(uuid), str(command)) for uuid, command in self._sent)
        knows = not self._gemini and bool(reply or orders) and (bool(orders) or not _LOST.search(reply))
        entries = [self._shadow.catalog.get(uuid) or self._shadow.catalog.get(uuid.split("/")[0]) for uuid, _ in orders]
        critical = any(e is not None and e.critical for e in entries) or (talk.pending is not None and getattr(talk.pending, "kind", "") not in ("gap", "choose", "suggest"))
        return Verdict(knows, orders, critical, bool(self._gemini)), bool(done or orders)
