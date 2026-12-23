"""Sentences Jarvis got wrong, kept as sound on this server so that recognition can be measured on real voices.

Off by default. While it is on, the last sentences spoken to Jarvis stay in memory only. One reaches the disk when
Jarvis did not understand it, when it was taken back right after, or when somebody marks it on the Logs page. What
was not said to Jarvis, and voices a household excluded with "only known voices", are never held at all.

Files instead of the database: its daily copy would otherwise bring back what was deleted. Nothing is sent anywhere.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import secrets
import time
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from .audio.wav import Pcm, decode, encode
from .voice.wake import split_wake

if TYPE_CHECKING:
    from .house import House

log = logging.getLogger(__name__)

SETTING = "voice.keep_recordings"
RATE = 16000
MAX_SECONDS = 15
MAX_SAVED = 200
KEEP_DAYS = 30
MAX_RECENT = 30
RECENT_S = 86400.0
# "Rückgängig" within this time means the sentence before it.
TAKEN_BACK_S = 45.0
# The check only computes while nobody has talked to Jarvis for this long.
QUIET_S = 3.0
_ID = re.compile(r"[0-9a-f]{16}")
_TAKES_BACK = re.compile(
    r"\s*(?:nein[\s,]+(?:falsch|nicht|das|mach|ich)\b|falsch\b|rückgängig\b|doch nicht\b|das (?:war|ist) falsch\b"
    r"|(?:mach|nimm) (?:das|es)(?: bitte)?(?: wieder)? (?:rückgängig|zurück)\b)", re.IGNORECASE)


class Recordings:
    def __init__(self, house: "House"):
        self.house = house
        self.folder: Path = house.config.data_dir / "aufnahmen"
        self._recent: OrderedDict[str, tuple[dict, bytes]] = OrderedDict()
        self._saved: dict[str, dict] = {}
        self.check: dict = {"running": False, "done": 0, "total": 0}
        self._load()
        house.settings.on_change(self._changed)

    # ------------------------------------------------------------ taking in
    @property
    def on(self) -> bool:
        return bool(self.house.settings.get(SETTING))

    def _changed(self, keys: set[str]) -> None:
        if SETTING in keys and not self.on:
            self._recent.clear()

    def hold(self, *, source: str, area_id: str, area: str, pcm: bytes, heard: str, done: bool = False) -> str | None:
        """Remember a sentence in memory. Its number, or None while recording is off."""
        try:
            if not self.on or not pcm:
                return None
            # The end of a long one: a board that waited hears the sentence last.
            pcm = bytes(pcm[-MAX_SECONDS * RATE * 2:]) if len(pcm) % 2 == 0 else bytes(pcm[:-1][-MAX_SECONDS * RATE * 2:])
            key = secrets.token_hex(8)
            self._recent[key] = ({
                "id": key, "ts": time.time(), "source": source, "area_id": area_id, "area": area, "heard": heard[:200],
                "done": bool(done), "seconds": round(len(pcm) / 2 / RATE, 1), "reason": "", "expected": "",
            }, pcm)
            self._trim_recent()
            return key
        except Exception:  # noqa: BLE001  a recording must never cost the sentence
            log.warning("sentence not held", exc_info=True)
            return None

    def keep(self, key: str | None, reason: str, expected: str = "") -> bool:
        """Move one from memory to the disk."""
        if key is None or key in self._saved:
            return key is not None
        held = self._recent.get(key)
        if held is None:
            return False
        item, pcm = held
        item = {**item, "reason": reason[:120], "expected": expected[:200]}
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._write(f"{key}.wav", encode(Pcm(np.frombuffer(pcm, dtype="<i2"), RATE)))
            self._note(item)
        except OSError:
            log.warning("recording not stored", exc_info=True)
            self._unlink(key)
            return False
        self._saved[key] = item
        self._recent.pop(key, None)
        self._trim_saved()
        self.house.events.publish({"type": "recordings"})
        return True

    def taken_back(self, area_id: str, text: str, corrected: bool = False) -> None:
        """The sentence just spoken corrects the one before it: that one was probably misheard."""
        if not self._recent or not (corrected or _TAKES_BACK.match(text or "")):
            return
        for key, (item, _) in reversed(self._recent.items()):
            if item["area_id"] == area_id:
                if item["done"] and time.time() - item["ts"] <= TAKEN_BACK_S:
                    self.keep(key, "Gleich danach zurückgenommen")
                return

    # ------------------------------------------------------------ files
    def _load(self) -> None:
        if not self.folder.is_dir():
            return
        for path in self.folder.glob("*.json"):
            try:
                item = json.loads(path.read_text("utf-8"))
                if _ID.fullmatch(path.stem) and item["id"] == path.stem and (self.folder / f"{path.stem}.wav").exists():
                    self._saved[path.stem] = {"heard": "", "expected": "", "reason": "", "area": "", "area_id": "", "source": "",
                                              "seconds": 0, **item, "ts": float(item["ts"])}
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("recording %s is not readable", path.name)
        self.prune()

    def _write(self, name: str, data: bytes) -> None:
        fresh = self.folder / f"{name}.neu"
        with open(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
            file.write(data)
        os.replace(fresh, self.folder / name)

    def _note(self, item: dict) -> None:
        self._write(f"{item['id']}.json", json.dumps(item, ensure_ascii=False).encode("utf-8"))

    def _unlink(self, key: str) -> None:
        for name in (f"{key}.wav", f"{key}.json", f"{key}.wav.neu", f"{key}.json.neu"):
            (self.folder / name).unlink(missing_ok=True)

    def _trim_recent(self) -> None:
        while self._recent and (len(self._recent) > MAX_RECENT
                                or next(iter(self._recent.values()))[0]["ts"] < time.time() - RECENT_S):
            self._recent.popitem(last=False)

    def _trim_saved(self) -> None:
        for item in self.list()[MAX_SAVED:]:
            self.remove(item["id"])

    def prune(self) -> None:
        self._trim_recent()
        for item in self.list():
            if item["ts"] < time.time() - KEEP_DAYS * 86400:
                self.remove(item["id"])
        self._trim_saved()

    # ------------------------------------------------------------ for the interface
    def list(self) -> list[dict]:
        return sorted(self._saved.values(), key=lambda item: item["ts"], reverse=True)

    def status(self) -> dict:
        self._trim_recent()
        return {"on": self.on, "saved": self.list(), "recent": list(self._recent), "max": MAX_SAVED, "days": KEEP_DAYS, "check": self.check}

    def audio(self, key: str) -> bytes | None:
        """Only numbers from the own list are looked up, so no name from outside ever becomes a path."""
        if key not in self._saved:
            return None
        try:
            return (self.folder / f"{key}.wav").read_bytes()
        except OSError:
            return None

    def expect(self, key: str, text: str) -> bool:
        """What was really said."""
        item = self._saved.get(key)
        if item is None:
            return False
        item = {k: v for k, v in item.items() if k not in ("now", "right")} | {"expected": text.strip()[:200]}
        self._note(item)
        self._saved[key] = item
        return True

    def remove(self, key: str) -> bool:
        if key not in self._saved:
            return False
        self._unlink(key)
        del self._saved[key]
        return True

    def clear(self) -> int:
        count = len(self._saved)
        self._recent.clear()
        for key in list(self._saved):
            self.remove(key)
        return count

    def export(self, items: list[dict]) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in items:
                if (audio := self.audio(item["id"])) is not None:
                    archive.writestr(f"{item['id']}.wav", audio)
            archive.writestr("aufnahmen.json", json.dumps(items, ensure_ascii=False, indent=1))
        return out.getvalue()

    # ------------------------------------------------------------ measuring
    def start_check(self) -> bool:
        """Let today's recognition hear every recording again whose real sentence is known. Nothing is switched."""
        if self.check["running"]:
            return False
        todo = [item["id"] for item in self.list() if item["expected"]]
        self.check = {"running": bool(todo), "done": 0, "total": len(todo)}
        if todo:
            self.house.background(self._check(todo), "recordings check")
        return bool(todo)

    async def _check(self, todo: list[str]) -> None:
        try:
            for key in todo:
                while self.house.coordinator.quiet_for() < QUIET_S:
                    await asyncio.sleep(0.5)
                item, audio = self._saved.get(key), self.audio(key)
                if item is not None and audio is not None:
                    heard = await self._hear(item, audio)
                    right = await self._same(item, heard)
                    # Deleted or corrected by hand meanwhile: that wins.
                    if self._saved.get(key) is item:
                        item.update(now=heard[:200], right=right)
                        self._note(item)
                self.check["done"] += 1
        except Exception as exc:  # noqa: BLE001
            log.exception("checking the recordings failed")
            self.check["error"] = f"{type(exc).__name__}: {exc}"[:160]
        finally:
            self.check["running"] = False
            self.house.events.publish({"type": "recordings"})

    async def _hear(self, item: dict, audio: bytes) -> str:
        pcm = decode(audio).samples.astype("<i2").tobytes()
        area = self.house.areas.get(item["area_id"])
        _, transcript = await self.house.coordinator._transcribe(pcm, area.id if area else None)
        return transcript.text if transcript.usable else ""

    async def _same(self, item: dict, heard: str) -> bool:
        """Right means the same words, or other words that would send exactly the same."""
        said, meant = (_bare(text) for text in (heard, item["expected"]))
        if not said:
            return False
        coordinator = self.house.coordinator
        if _plain(said) == _plain(meant) or _plain(coordinator.normalized(said)) == _plain(coordinator.normalized(meant)):
            return True
        area = self.house.areas.get(item["area_id"])
        if area is None:
            return False
        plan = await coordinator.rehearse(area, meant)
        return bool(plan) and plan == await coordinator.rehearse(area, said)


def _bare(text: str) -> str:
    woke, rest = split_wake(text)
    return rest if woke else text


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))
