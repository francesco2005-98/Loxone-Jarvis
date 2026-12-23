"""Speak a reply in one or more Bereiche. Saying "Jarvis" meanwhile cuts it off."""

from __future__ import annotations

import asyncio

from ..voice.timing import mark, output_started
import logging
import re
import time
from typing import TYPE_CHECKING

from ..areas import Area
from ..voice.sentence_output import split_sentences
from . import wav
from .audioserver import UPLOAD_RATE
from .tts import VOICE_DOWN

if TYPE_CHECKING:
    from ..house import House

log = logging.getLogger(__name__)

UNMUTE_DELAY = 0.4
BEGIN_TIMEOUT = 4.0
# The pause between two sentences of one announcement, as a speaker takes a breath.
SENTENCE_GAP_MS = 180
# Piper takes 1500 characters at a time. A longer answer is voiced in pieces, or its end would be missing.
PIECE_CHARS = 900
SPARE_GAP_S = 20.0
SPARE_AFTER_S = 8.0


class Speech:
    def __init__(self, house: "House"):
        self.house = house
        self._locks: dict[str, asyncio.Lock] = {}
        self._cuts: dict[str, asyncio.Event] = {}
        self._interrupted_at: dict[str, float] = {}
        self.last_start_latency: float | None = None
        self.last_voice_ms: int | None = None
        self.last_timing: dict[str, int] = {}
        self.last_heard = False
        self._spare_at = float("-inf")
        self._sparing: asyncio.Task | None = None

    async def render(self, text: str, lang: str, lead_ms: int | None = None) -> wav.Pcm:
        """Lead silence protects the first syllable on the Audioserver; a browser plays it right away.

        Several sentences are voiced one by one and joined with a short breath. Each sentence then comes from the
        voice cache, where it was put while the sentence before it was still playing.
        """
        piper = self.house.piper
        sentences, rest = split_sentences(text.strip() + " ")
        if rest.strip():
            sentences.append(rest.strip())
        # A whole reply that is already voiced (the warmed confirmations) is taken as it is. Sentence by sentence
        # only when those sentences are ready or on their way, as for a streamed answer; otherwise one Piper call
        # is quicker than several.
        has = getattr(piper, "has", None)
        if len(sentences) < 2 or has is None or has(text, lang) or not all(has(s, lang) for s in sentences):
            sentences = [text]
        raws = await asyncio.gather(*(piper.synthesize(piece, lang) for sentence in sentences for piece in _pieces(sentence)))
        lead = int(self.house.settings.get("announce.silence_ms")) if lead_ms is None else lead_ms
        # A minute of speech takes a noticeable moment to convert. Done aside, the microphones keep streaming.
        return await asyncio.to_thread(_join_voice, raws, lead, 150 if lead_ms is not None else 250)

    def prepare(self, text: str, lang: str, areas: list[Area]) -> None:
        """Voice and upload the next piece of an answer while the current piece is still playing."""
        self.house.background(self._prepare(text, lang, areas), "announcement ahead")

    async def _prepare(self, text: str, lang: str, areas: list[Area]) -> None:
        try:
            zones = [zone for area in areas if (zone := self.house.zone_of(area)) is not None
                     and zone.details.get("playerid") is not None]
            if not zones:
                return
            encoded = wav.encode(await self.render(text, lang))
            targets = []
            for zone in zones:
                player, host = await self.house.audioserver.player_for(zone)
                targets.append((player, 0, host))
            await self.house.audioserver.preload(targets, encoded)
        except Exception:  # noqa: BLE001
            log.debug("announcement could not be prepared ahead", exc_info=True)

    def _volume(self, area: Area) -> int:
        fixed = int(self.house.settings.get("announce.volume"))
        if fixed > 0:
            return fixed
        current = self.house.miniserver.state(area.zone_uuid, "volume") if area.zone_uuid else None
        try:
            return max(15, min(100, int(float(current)))) if current is not None else 40
        except (TypeError, ValueError):
            return 40

    def interrupt(self, area_id: str) -> bool:
        """Stop waiting for the running answer in this Bereich. True if one was running."""
        self._interrupted_at[area_id] = time.monotonic()
        cut = self._cuts.get(area_id)
        if cut is None:
            return False
        cut.set()
        return True

    def interrupted_since(self, area_id: str, moment: float) -> bool:
        return self._interrupted_at.get(area_id, float("-inf")) >= moment

    async def say(self, text: str, lang: str, areas: list[Area], linger: bool = True) -> bool:
        """Returns True when the Audioserver confirmed the announcement.

        linger keeps the Bereich marked as speaking a moment past the end, for the echo. A piece that is followed
        right away by the next piece of the same answer does without.
        """
        chosen: list[tuple[Area, object]] = []
        for area in areas:
            zone = self.house.zone_of(area)
            if zone is None or zone.details.get("playerid") is None:
                continue
            chosen.append((area, zone))
        if not chosen:
            self.house.events.log("audio", "Keine Audio-Zone für die Antwort", ", ".join(a.name for a in areas))
            return False
        self.last_heard = False
        substitute = False
        speaking = [area for area, _ in chosen]
        # Two Bereiche can share one zone. It is spoken to once, and never by two answers at a time. Always in the same
        # order: two announcements for the same rooms would otherwise wait for each other for good.
        zones: dict[str, object] = {}
        loudest: dict[str, int] = {}
        for area, zone in chosen:
            key = getattr(zone, "uuid", None) or area.id
            zones[key] = zone
            loudest[key] = max(loudest.get(key, 0), self._volume(area))
        held: list[asyncio.Lock] = []
        try:
            for key in sorted(zones):
                lock = self._locks.setdefault(key, asyncio.Lock())
                await lock.acquire()
                held.append(lock)
        except BaseException:
            for lock in held:
                lock.release()
            raise
        coordinator = self.house.coordinator
        cut = asyncio.Event()
        for area in speaking:
            self._cuts[area.id] = cut
        try:
            # The Audioserver connection and the voice are prepared together.
            # After a pause the first reply otherwise waits while the link is rebuilt.
            warming = [asyncio.ensure_future(self.house.audioserver.warm(zone)) for zone in zones.values()]
            render_started = time.monotonic()
            voice = asyncio.ensure_future(self.render(text, lang))
            try:
                # "Jarvis" ends this answer also while Piper is still working on it.
                if not await _done(voice, cut):
                    return False
                try:
                    pcm = voice.result()
                except Exception as exc:  # noqa: BLE001
                    recorded = self._spare_voice(lang)
                    if recorded is None:
                        raise
                    self.house.events.log("audio", "Sprachausgabe gestört", _why(exc))
                    log.warning("voice failed, playing the recorded line: %s", exc)
                    pcm, substitute, text = recorded, True, VOICE_DOWN["en" if lang == "en" else "de"]
                mark("tts", "ready")
                await _done(asyncio.gather(*warming, return_exceptions=True), cut)
            finally:
                for task in (voice, *warming):
                    task.add_done_callback(lambda t: t.cancelled() or t.exception())
                    if not task.done():
                        task.cancel()
            if cut.is_set():
                return False
            targets: list[tuple[int, int, str | None]] = []
            for key, zone in zones.items():
                player, host = await self.house.audioserver.player_for(zone)
                targets.append((player, loudest[key], host))
            for area in speaking:
                coordinator.set_speaking(area.id, True, text)
            encoded = wav.encode(pcm)
            played = False
            for attempt in (1, 2):
                if cut.is_set():
                    break
                try:
                    announcement = await self.house.audioserver.announce(targets, encoded)
                except Exception as exc:  # noqa: BLE001
                    log.warning("announcement failed: %s", exc)
                    if attempt == 2:
                        self.house.events.log("audio", "Ansage fehlgeschlagen", _why(exc))
                        return False
                    self.house.events.log("audio", "Ansage wird wiederholt", _why(exc))
                    continue
                started = time.monotonic()
                heard = await self._wait_playback(announcement, cut, pcm, started, render_started)
                if heard:
                    played = True
                    break
                if cut.is_set():
                    break
                await self.house.audioserver.cut(announcement)
                if attempt == 1:
                    self.house.events.log("audio", "Ansage hat nicht begonnen", "zweiter Versuch")
            if not played:
                self.house.events.log("audio", "Ansage hat nicht begonnen", "")
            if substitute:
                # The answer itself was not heard. A question in it was never asked, so no yes may count for it.
                self.last_heard = False
                return False
            if played and (self._sparing is None or self._sparing.done()):
                self._sparing = self.house.background(self._keep_spare(lang), "spare sentence")
            return played
        except Exception as exc:  # noqa: BLE001
            log.warning("announcement failed: %s", exc)
            self.house.events.log("audio", "Ansage fehlgeschlagen", _why(exc))
            return False
        finally:
            for area in speaking:
                if self._cuts.get(area.id) is cut:
                    del self._cuts[area.id]
            try:
                if linger and not cut.is_set():
                    await asyncio.sleep(UNMUTE_DELAY)
            finally:
                for area in speaking:
                    coordinator.set_speaking(area.id, False)
                for lock in held:
                    lock.release()

    async def _keep_spare(self, lang: str) -> None:
        # Not while the next sentences of this answer still need the processor.
        await asyncio.sleep(SPARE_AFTER_S)
        await self.house.piper.keep_spare(lang)

    def _spare_voice(self, lang: str) -> wav.Pcm | None:
        """The recorded "my voice is out of order", at most once in a while: an answer comes in several pieces."""
        if time.monotonic() - self._spare_at < SPARE_GAP_S:
            return None
        audio = self.house.piper.spare(lang)
        if audio is None:
            return None
        self._spare_at = time.monotonic()
        return _join_voice([audio], int(self.house.settings.get("announce.silence_ms")), 250)

    async def _wait_playback(self, announcement, cut: asyncio.Event, pcm: wav.Pcm, started: float, render_started: float) -> bool:
        """True when the Audioserver started the file, or the speaker interrupted it."""
        try:
            began_now = await _until(announcement.began, cut, BEGIN_TIMEOUT)
            if not began_now and not cut.is_set():
                began_now = await self._started_anyway(announcement)
            if began_now:
                began = time.monotonic()
                mark("playback_started")
                metrics = output_started.get()
                if metrics is not None:
                    metrics["began"] = began
                self.last_start_latency = began - started
                self.last_voice_ms = int((began - render_started) * 1000)
                self.last_timing = {
                    "tts": int((started - render_started) * 1000),
                    "upload": announcement.upload_ms,
                    "server": int((began - started) * 1000),
                }
                await _until(announcement.finished, cut, pcm.duration + 5.0)
                heard = True
            else:
                heard = False
        except asyncio.CancelledError:
            if not announcement.finished.is_set():
                self.house.background(self.house.audioserver.cut(announcement), "cut cancelled announcement")
            raise
        except asyncio.TimeoutError:
            heard = announcement.began.is_set() or await self._started_anyway(announcement)
            if heard:
                remaining = pcm.duration + 1.0 - (time.monotonic() - started)
                if remaining > 0 and not cut.is_set():
                    try:
                        await asyncio.wait_for(cut.wait(), timeout=remaining)
                    except asyncio.TimeoutError:
                        pass
        if cut.is_set() and not announcement.finished.is_set():
            self.house.background(self.house.audioserver.cut(announcement), "cut announcement")
        self.last_heard = heard
        return heard

    async def _started_anyway(self, announcement) -> bool:
        """The start event did not name the file, but the zones are playing an announcement right now.

        Treating that as silence would pause the zone and play the sentence a second time.
        """
        audioserver = self.house.audioserver
        zones = getattr(announcement, "zones", None)
        if zones and hasattr(audioserver, "client_for_host"):
            active = [(client := audioserver.client_for_host(host, player)) is not None and client.event_active(player)
                      for host, player in zones]
        else:
            active = [audioserver.event_active(player) for player in getattr(announcement, "players", ()) or ()]
        if not active or not all(active):
            return False
        self.house.events.log("audio", "Ansage läuft", "Start ohne Dateinamen gemeldet, kein zweiter Versuch")
        announcement.began.set()
        return True


def _why(exc: Exception) -> str:
    return (str(exc) or type(exc).__name__)[:200]


def _pieces(text: str) -> list[str]:
    """Text in pieces the voice takes whole: at sentence ends, else at a comma, else at a space."""
    pieces: list[str] = []
    rest = text.strip()
    while len(rest) > PIECE_CHARS:
        head = rest[:PIECE_CHARS]
        ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", head)]
        cut = (ends[-1] if ends else 0) or head.rfind(", ") + 1 or max(0, head.rfind(" ")) or PIECE_CHARS
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return [*pieces, rest] if rest or not pieces else pieces


def _join_voice(raws: list[bytes], lead_ms: int, tail_ms: int) -> wav.Pcm:
    pcm = wav.concat([wav.resample(wav.decode(raw), UPLOAD_RATE) for raw in raws], gap_ms=SENTENCE_GAP_MS)
    return wav.with_silence(pcm, lead_ms, tail_ms=tail_ms)


async def _done(task: asyncio.Future, cut: asyncio.Event) -> bool:
    """Wait for the task unless the speaker cuts in first. True when it finished."""
    waiter = asyncio.ensure_future(cut.wait())
    try:
        await asyncio.wait([task, waiter], return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiter.cancel()
    return task.done()


async def _until(event: asyncio.Event, cut: asyncio.Event, timeout: float) -> bool:
    """Wait for event, unless cut comes first. True when event fired; raises TimeoutError otherwise."""
    if event.is_set():
        return True
    waiters = [asyncio.ensure_future(event.wait()), asyncio.ensure_future(cut.wait())]
    try:
        done, _ = await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()
    if not done:
        raise asyncio.TimeoutError
    return event.is_set()
