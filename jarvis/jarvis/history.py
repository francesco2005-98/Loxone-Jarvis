"""What happened in the house: a small, bounded log of state changes, for "Wann wurde das Garagentor geöffnet?".

Only enabled devices are recorded. Openings, switches and presence are kept as changes, readings at most every ten
minutes, what a meter has counted once an hour. After fourteen days an entry is deleted. Nothing of this leaves the house unless Gemini is asked about it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from .agenda import _VALUE_KEY, _float, conditions, holds

if TYPE_CHECKING:
    from .house import House
    from .loxone.catalog import Entry

log = logging.getLogger(__name__)

KEEP_S = 14 * 86400.0
READING_EVERY_S = 600.0
COUNTER_EVERY_S = 3600.0
# A count this close to the start of a day still speaks for the start of the day.
COUNTER_SLACK_S = 5400.0
FLUSH_S = 5.0
MAX_ROWS = 300_000


@dataclass(frozen=True)
class Change:
    ts: float
    value: str  # open, closed, on, off, or "" for a reading
    number: float | None
    # Seen when the connection came back: it happened some time before.
    late: bool = False


class History:
    def __init__(self, house: "House"):
        self.house = house
        self._db = house.db
        self._index: dict[str, list["Entry"]] = {}
        self._indexed: tuple | None = None
        self._last: dict[str, str] = {}
        self._read_at: dict[str, float] = {}
        self._counted: dict[str, tuple[float, date]] = {}
        self._buffer: list[tuple[str, float, str, float | None]] = []
        self._flushing: asyncio.TimerHandle | None = None
        self._synced: float | None = None
        self._settling: set[str] = set()
        self._pruned = 0.0
        for row in self._db.all("SELECT uuid, value, MAX(ts) AS ts FROM state_log WHERE number IS NULL GROUP BY uuid"):
            self._last[row["uuid"]] = row["value"].lstrip("~")
        house.miniserver.on_states(self.changed)

    # -------------------------------------------------------------- writing
    def changed(self, state_ids: set[str]) -> None:
        """Called for every state packet, so it has to be quick."""
        miniserver, catalog = self.house.miniserver, self.house.catalog
        if self._synced != miniserver.last_sync or self._indexed != (catalog.revision, id(miniserver.structure)):
            if self._synced != miniserver.last_sync:
                self._settling = set(self._last) | {e.uuid for e in catalog.entries(only_allowed=True)}
            self._synced = miniserver.last_sync
            self._reindex()
        now = time.time()
        for entry in {e.uuid: e for state_id in state_ids for e in self._index.get(state_id, ())}.values():
            self._note(entry, now)

    def _reindex(self) -> None:
        self._indexed = (self.house.catalog.revision, id(self.house.miniserver.structure))
        self._index = {}
        for entry in self.house.catalog.entries(only_allowed=True):
            control = self.house.miniserver.structure.controls.get(entry.uuid)
            if control is None or not conditions(entry) or entry.type == "WindowMonitor":
                continue
            for state_id in control.states.values():
                if isinstance(state_id, str):
                    self._index.setdefault(state_id, []).append(entry)

    def _note(self, entry: "Entry", now: float) -> None:
        kinds = conditions(entry)
        if entry.type == "Meter":
            self._count(entry, now)
        what = "open" if "open" in kinds else "on" if "on" in kinds and "above" not in kinds else None
        if what:
            truth = holds(self.house, entry, what)
            if truth is None:
                return
            value = (what if truth else {"open": "closed", "on": "off"}[what])
            if entry.type == "Jalousie" and not truth and holds(self.house, entry, "closed") is False:
                value = "partly"  # Halfway is neither open nor closed.
            late = entry.uuid in self._settling
            self._settling.discard(entry.uuid)
            if self._last.get(entry.uuid) != value:
                self._last[entry.uuid] = value
                self._add(entry.uuid, now, ("~" if late else "") + value, None)
        elif "above" in kinds and now - self._read_at.get(entry.uuid, 0.0) >= READING_EVERY_S:
            number = _float(self.house.miniserver.state(entry.uuid, _VALUE_KEY.get(entry.type, "value")))
            if number is not None:
                self._read_at[entry.uuid] = now
                self._add(entry.uuid, now, "", number)

    def _count(self, entry: "Entry", now: float) -> None:
        """The total of a meter, once an hour and with the first message of a new day."""
        at, day = self._counted.get(entry.uuid, (0.0, None))
        today = datetime.fromtimestamp(now, self.house.settings.tz).date()
        if now - at < COUNTER_EVERY_S and day == today:
            return
        if (total := _float(self.house.miniserver.state(entry.uuid, "total"))) is not None:
            self._counted[entry.uuid] = (now, today)
            self._add(f"{entry.uuid}|total", now, "", total)

    def _add(self, uuid: str, ts: float, value: str, number: float | None) -> None:
        self._buffer.append((uuid, ts, value, number))
        if self._flushing is None:
            try:
                self._flushing = asyncio.get_running_loop().call_later(FLUSH_S, self.flush)
            except RuntimeError:
                self.flush()

    def flush(self) -> None:
        if self._flushing is not None:
            self._flushing.cancel()
            self._flushing = None
        rows, self._buffer = self._buffer, []
        try:
            if rows:
                self._db.executemany("INSERT INTO state_log(uuid, ts, value, number) VALUES(?,?,?,?)", rows)
            if time.time() - self._pruned > 6 * 3600:
                self._pruned = time.time()
                self._db.execute("DELETE FROM state_log WHERE ts < ?", (time.time() - KEEP_S,))
                self._db.execute("DELETE FROM state_log WHERE ts < (SELECT ts FROM state_log ORDER BY ts DESC LIMIT 1 OFFSET ?)", (MAX_ROWS,))
        except Exception:  # noqa: BLE001
            log.exception("state history could not be written")

    # -------------------------------------------------------------- reading
    @staticmethod
    def follows(entry: "Entry", what: str) -> bool:
        """Whether this kind of change is written down for this device at all."""
        kinds = conditions(entry)
        if entry.type == "WindowMonitor" or what not in kinds:
            return False
        return what in ("open", "closed") if "open" in kinds else "above" not in kinds

    def changes(self, uuid: str, since: float = 0.0) -> list[Change]:
        """Oldest first."""
        if self._buffer:
            self.flush()
        rows = self._db.all("SELECT ts, value, number FROM state_log WHERE uuid = ? AND ts >= ? ORDER BY ts", (uuid, since))
        return [Change(r["ts"], r["value"].lstrip("~"), r["number"], r["value"].startswith("~")) for r in rows]

    def last(self, uuid: str, value: str) -> Change | None:
        return next((c for c in reversed(self.changes(uuid)) if c.value == value), None)

    def readings(self, uuid: str, since: float, until: float) -> tuple[float, float] | None:
        """(lowest, highest) reading in this span."""
        numbers = [c.number for c in self.changes(uuid, since) if c.number is not None and c.ts <= until]
        return (min(numbers), max(numbers)) if numbers else None

    def first(self, uuid: str) -> float | None:
        """Since when anything is recorded under this name."""
        return next((c.ts for c in self.changes(uuid)), None)

    def used(self, entry: "Entry", since: float, until: float) -> tuple[float, float | None] | None:
        """(what the meter counted in this span, when the record begins if that is later). None without two counts."""
        counts = [(c.ts, c.number) for c in self.changes(f"{entry.uuid}|total", since - COUNTER_SLACK_S)
                  if c.number is not None and c.ts <= until + COUNTER_SLACK_S]
        if until >= time.time() - 60 and (total := _float(self.house.miniserver.state(entry.uuid, "total"))) is not None:
            counts.append((time.time(), total))
        # The count nearest to each end of the span: the first one of a day comes just after midnight.
        begin = min((c for c in counts if abs(c[0] - since) <= COUNTER_SLACK_S), key=lambda c: abs(c[0] - since), default=None)
        begin = begin or next((c for c in counts if c[0] >= since), None)
        end = min(counts, key=lambda c: abs(c[0] - until), default=None)
        if begin is None or end is None or end[0] <= begin[0]:
            return None
        steps = [number for ts, number in counts if begin[0] <= ts <= end[0]]
        # A meter that was exchanged starts again at zero: only what it went up counts.
        amount = sum(max(0.0, after - before) for before, after in zip(steps, steps[1:]))
        return amount, begin[0] if begin[0] > since + COUNTER_SLACK_S else None
