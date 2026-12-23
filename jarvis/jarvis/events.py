"""Live events for the interface and the short activity log."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from typing import Any

from .db import Database

log = logging.getLogger(__name__)

# The last message for a browser that did not keep up.
OVERFLOW: dict[str, Any] = {"type": "overflow"}


class EventBus:
    def __init__(self, db: Database):
        self._db = db
        self._subscribers: set[asyncio.Queue] = set()
        self._quiet_until = 0.0

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def publish(self, message: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                # This browser has stopped reading. A gap would leave its page wrong for good, so it starts over.
                self._subscribers.discard(queue)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(OVERFLOW)

    def log(self, kind: str, title: str, detail: str = "") -> None:
        """Never raises: with a full disk the light still has to go on, only without a line in the log."""
        ts = time.time()
        title, detail = title[:200], detail[:500]
        try:
            self._db.execute("INSERT INTO events(ts, kind, title, detail) VALUES(?,?,?,?)", (ts, kind, title, detail))
        except (sqlite3.Error, UnicodeEncodeError) as exc:
            if time.monotonic() >= self._quiet_until:
                self._quiet_until = time.monotonic() + 300
                log.error("Aktivität nicht gespeichert: %s", exc)
        self.publish({"type": "event", "event": {"ts": ts, "kind": kind, "title": title, "detail": detail}})

    def recent(self, limit: int = 30) -> list[dict]:
        return self._db.all("SELECT ts, kind, title, detail FROM events ORDER BY ts DESC LIMIT ?", (limit,))

    def prune(self, retention_days: int) -> None:
        cutoff = time.time() - retention_days * 86400
        self._db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
        self._db.execute("DELETE FROM voice_traces WHERE ts < ?", (cutoff,))
        self._db.execute("DELETE FROM voice_log WHERE ts < ?", (cutoff,))
