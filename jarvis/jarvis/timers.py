"""Timers and reminders in the house time zone, spoken in the Bereich that set them."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
import uuid
from datetime import datetime
from typing import Awaitable, Callable

from .db import Database
from .settings import Settings

log = logging.getLogger(__name__)

FireCallback = Callable[[dict], Awaitable[None]]
MissedCallback = Callable[[dict], None]

# What was due while the server was off is only made up for this long. Blinds that were meant for seven in the
# morning must not move at three in the afternoon, and an egg timer from hours ago helps nobody. A reminder in
# the person's own words is always spoken, however late.
GRACE_S = {"action": 300.0, "timer": 900.0}


class TimerService:
    # After a storage error the loop pauses this long and carries on.
    RETRY_S = 5.0

    def __init__(self, db: Database, settings: Settings):
        self._db = db
        self._settings = settings
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._fire: FireCallback | None = None
        self._missed: MissedCallback | None = None
        self._ringing: set[asyncio.Task] = set()
        self._rung: set[str] = set()
        # The one that rang last, for "noch fünf Minuten".
        self.last_rung: dict | None = None

    def start(self, fire: FireCallback, missed: MissedCallback | None = None) -> None:
        self._fire = fire
        self._missed = missed
        self._task = asyncio.create_task(self._run(), name="timers")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        ringing = list(self._ringing)
        for task in ringing:
            task.cancel()
        if ringing:
            await asyncio.wait(ringing, timeout=1.0)

    def parse_at(self, text: str) -> float:
        """ISO local time like 2026-11-12T18:30 in the house time zone."""
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=self._settings.tz)
        return moment.timestamp()

    def add(
        self,
        *,
        kind: str,
        due_at: float,
        label: str,
        text: str,
        bereich_id: str | None,
        lang: str,
        origin: str = "",
    ) -> dict:
        if due_at <= time.time():
            raise ValueError("Zeitpunkt liegt in der Vergangenheit")
        if due_at - time.time() > 366 * 86400:
            raise ValueError("höchstens ein Jahr im Voraus")
        timer_id = uuid.uuid4().hex[:12]
        self._db.execute(
            "INSERT INTO timers(id, kind, label, text, due_at, bereich_id, lang, origin, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (timer_id, kind, label[:80], text[:300], due_at, bereich_id, lang, origin, time.time()),
        )
        self._wake.set()
        return self.get(timer_id) or {}

    def put_back(self, timer: dict) -> None:
        """A timer that was taken out to ring, but Jarvis ended first."""
        columns = ("id", "kind", "label", "text", "due_at", "bereich_id", "lang", "origin", "created_at")
        self._db.execute(f"INSERT OR IGNORE INTO timers({', '.join(columns)}) VALUES({', '.join('?' * len(columns))})",
                         [timer.get(column) for column in columns])

    def get(self, timer_id: str) -> dict | None:
        return self._db.one("SELECT * FROM timers WHERE id = ?", (timer_id,))

    def list(self, bereich_id: str | None = None) -> list[dict]:
        if bereich_id:
            return self._db.all(
                "SELECT * FROM timers WHERE bereich_id = ? ORDER BY due_at", (bereich_id,)
            )
        return self._db.all("SELECT * FROM timers ORDER BY due_at")

    def cancel(self, *, bereich_id: str | None, label: str | None = None, timer_id: str | None = None,
               planned: bool = True) -> int:
        """planned=False leaves planned switching alone: "Stopp den Timer" does not mean the blinds at seven."""
        if timer_id:
            cur = self._db.execute("DELETE FROM timers WHERE id = ?", (timer_id,))
        elif label:
            cur = self._db.execute(
                "DELETE FROM timers WHERE lower(label) = lower(?) AND (bereich_id = ? OR ? IS NULL)",
                (label, bereich_id, bereich_id),
            )
        else:
            cur = self._db.execute(
                "DELETE FROM timers WHERE (bereich_id = ? OR ? IS NULL) AND (kind != 'action' OR ?)",
                (bereich_id, bereich_id, int(planned)),
            )
        self._wake.set()
        return cur.rowcount

    def extend(self, timer_id: str, seconds: int) -> dict | None:
        self._db.execute("UPDATE timers SET due_at = due_at + ? WHERE id = ?", (int(seconds), timer_id))
        self._wake.set()
        return self.get(timer_id)

    def describe(self, timer: dict) -> str:
        local = datetime.fromtimestamp(timer["due_at"], self._settings.tz)
        return local.strftime("%d.%m. %H:%M")

    async def _run(self) -> None:
        while True:
            try:
                delay = self._ring_due()
            except Exception:  # noqa: BLE001
                # A full disk or a locked file must not end every timer of the house.
                log.exception("timers could not be read")
                delay = self.RETRY_S
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def _ring_due(self) -> float:
        """Start everything that is due. Returns the seconds until the next look."""
        self._wake.clear()
        now = time.time()
        for timer in self._db.all("SELECT * FROM timers WHERE due_at <= ? ORDER BY due_at", (now,)):
            if timer["id"] in self._rung:
                continue
            try:
                self._db.execute("DELETE FROM timers WHERE id = ?", (timer["id"],))
            except sqlite3.Error as exc:
                # A full disk cannot delete either. It still has to ring, and only once.
                log.error("Timer %s nicht gelöscht: %s", timer["id"], exc)
                self._rung.add(timer["id"])
            timer["late_s"] = now - timer["due_at"]
            if timer["late_s"] > GRACE_S.get(timer["kind"], float("inf")):
                if self._missed:
                    self._missed(timer)
                continue
            # Each on its own: a long announcement in one room must not hold up the timer in the next.
            task = asyncio.create_task(self._ring(timer), name=f"timer-{timer['id']}")
            self._ringing.add(task)
            task.add_done_callback(self._ringing.discard)
        nxt = self._db.one("SELECT MIN(due_at) AS due FROM timers")
        if self._rung:
            self._clear_rung()
            return self.RETRY_S
        if nxt and nxt["due"] is not None:
            return max(0.05, min(30.0, nxt["due"] - time.time()))
        return 30.0

    def _clear_rung(self) -> None:
        """Delete what rang while nothing could be stored."""
        try:
            self._db.executemany("DELETE FROM timers WHERE id = ?", [(timer_id,) for timer_id in self._rung])
        except sqlite3.Error:
            return
        self._rung.clear()

    async def _ring(self, timer: dict) -> None:
        if self._fire is None:
            return
        if timer["kind"] != "action":
            self.last_rung = {**timer, "rang_at": time.time()}
        try:
            await self._fire(timer)
        except Exception:  # noqa: BLE001
            log.exception("timer %s failed", timer["id"])
