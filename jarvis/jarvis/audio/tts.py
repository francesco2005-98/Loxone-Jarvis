"""Client for the piper container."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import os
import time
import wave
from collections import OrderedDict
from pathlib import Path

import aiohttp

from .. import persona
from ..settings import Settings
from . import wav
from .pronounce import clip, plain, pronounce

log = logging.getLogger(__name__)

# Instant answers repeat ("Sehr wohl, Sir. Licht im Esszimmer ist an."), and a high
# quality voice needs a third to half a second per sentence. Repeats come from memory,
# and from disk after a restart.
CACHE_ENTRIES = 256
CACHE_BYTES = 48 * 1024 * 1024
CACHE_MAX_TEXT = 300
DISK_ENTRIES = 2000


# Piper is restarted by an update now and then. A refused connection is tried again after this pause.
RETRY_AFTER_S = 0.4


# The natural voices (Supertonic) in the piper container. They take plain words instead of phonemes.
NATURAL = "-supertonic_"

# Says only what is certain: what became of the order is not known here.
VOICE_DOWN = {"de": "Verzeihung, meine Sprachausgabe ist gerade gestört.", "en": "My apologies, my voice is out of order just now."}


def voice_down(lang: str) -> str:
    return persona.voiced(VOICE_DOWN["en" if lang == "en" else "de"])


class TtsError(RuntimeError):
    pass


class VoiceMissing(TtsError):
    pass


def _usable(audio: bytes) -> bool:
    """A whole WAV with sound in it. Anything else must not be kept: it would stay silent on every repeat."""
    try:
        with wave.open(io.BytesIO(audio), "rb") as clip_:
            frames = clip_.getnframes()
        return 0 < frames == wav.decode(audio).samples.size
    except Exception:  # noqa: BLE001
        return False


class Piper:
    def __init__(self, base_url: str, settings: Settings, cache_dir: Path | None = None):
        self.base_url = base_url
        self.settings = settings
        self.cache_dir = cache_dir
        self._voices: list[dict] = []
        self._voices_at = 0.0
        self._cache: OrderedDict[tuple[str, str, float], bytes] = OrderedDict()
        self._pending: dict[tuple[str, str, float], asyncio.Future] = {}
        self._writes = 0
        self._missing: set[str] = set()
        self._spare: dict[tuple[str, str, float], bytes] = {}

    async def voices(self) -> list[dict]:
        if self._voices and time.monotonic() - self._voices_at < 300:
            return self._voices
        timeout = aiohttp.ClientTimeout(total=5)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            async with http.get(f"{self.base_url}/voices") as resp:
                if resp.status != 200:
                    raise TtsError("Piper antwortet nicht")
                self._voices = await resp.json()
                self._voices_at = time.monotonic()
        return self._voices

    def voice_for(self, lang: str) -> str:
        return self.settings.get("voice.en" if lang == "en" else "voice.de")

    def _payload(self, text: str, lang: str, voice: str | None = None) -> dict:
        voice = voice or self.voice_for(lang)
        return {
            "text": clip((plain if NATURAL in voice else pronounce)(text, lang)),
            "voice": voice,
            "length_scale": round(1.0 / float(self.settings.get("voice.speed")), 3),
        }

    def has(self, text: str, lang: str) -> bool:
        """The sentence is ready or being made: in memory, on its way, or on disk."""
        payload = self._payload(text, lang)
        key = (payload["text"], payload["voice"], payload["length_scale"])
        if key in self._cache or key in self._pending:
            return True
        path = self._path(key)
        return path is not None and path.exists()

    async def synthesize(self, text: str, lang: str, voice: str | None = None) -> bytes:
        payload = self._payload(text, lang, voice)
        key = (payload["text"], payload["voice"], payload["length_scale"])
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        running = self._pending.get(key)
        if running is None:
            running = self._pending[key] = asyncio.ensure_future(self._produce(key, payload))
            running.add_done_callback(lambda _, key=key: self._pending.pop(key, None))
        return await asyncio.shield(running)

    def spare(self, lang: str) -> bytes | None:
        """The recorded sentence for the moment when Piper does not answer, or None if there was never one."""
        payload = self._payload(voice_down(lang), lang)
        key = (payload["text"], payload["voice"], payload["length_scale"])
        return self._spare.get(key) or self._read_disk(key)

    async def keep_spare(self, lang: str) -> None:
        """Record that sentence while Piper works. Costs one short sentence per voice, then nothing."""
        line = voice_down(lang)
        payload = self._payload(line, lang)
        key = (payload["text"], payload["voice"], payload["length_scale"])
        if key in self._spare:
            return
        try:
            audio = await self.synthesize(line, lang)
        except Exception:  # noqa: BLE001
            log.debug("spare sentence not recorded", exc_info=True)
            return
        self._spare = {key: audio, **{k: a for k, a in list(self._spare.items())[:3]}}

    def prerender(self, text: str, lang: str) -> None:
        """Start synthesizing a sentence that is about to be spoken; say() then picks it up."""
        try:
            task = asyncio.ensure_future(self.synthesize(text, lang))
        except RuntimeError:
            return
        task.add_done_callback(lambda t: t.cancelled() or t.exception())

    async def _produce(self, key: tuple[str, str, float], payload: dict) -> bytes:
        keep = len(payload["text"]) <= CACHE_MAX_TEXT
        audio = await asyncio.to_thread(self._read_disk, key) if keep else None
        if audio is None:
            audio, own_voice = await self._voiced(payload)
            keep = keep and own_voice
            if keep:
                asyncio.get_running_loop().run_in_executor(None, self._write_disk, key, audio)
        if keep:
            self._cache[key] = audio
            size = sum(map(len, self._cache.values()))
            while len(self._cache) > CACHE_ENTRIES or (size > CACHE_BYTES and len(self._cache) > 1):
                size -= len(self._cache.popitem(last=False)[1])
        return audio

    def _path(self, key: tuple[str, str, float]) -> Path | None:
        if self.cache_dir is None:
            return None
        # The first natural voices spoke German with English sounds; what was kept of them must not be heard again.
        told = (*key, "de") if any(NATURAL in str(part) for part in key) else key
        digest = hashlib.sha256(repr(told).encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / f"{digest}.wav"

    def _read_disk(self, key: tuple[str, str, float]) -> bytes | None:
        path = self._path(key)
        if path is None:
            return None
        try:
            data = path.read_bytes()
            if not _usable(data):
                path.unlink(missing_ok=True)  # Cut off by a power failure or a full disk.
                return None
            os.utime(path)
            return data
        except OSError:
            return None

    def _write_disk(self, key: tuple[str, str, float], audio: bytes) -> None:
        path = self._path(key)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            try:
                tmp.write_bytes(audio)
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
            self._writes += 1
            if self._writes % 100 == 1:
                self._trim()
        except OSError as exc:
            log.info("tts cache write failed: %s", exc)

    def _trim(self) -> None:
        files = sorted(self.cache_dir.glob("*.wav"), key=lambda p: p.stat().st_mtime)  # type: ignore[union-attr]
        for old in files[: max(0, len(files) - DISK_ENTRIES)]:
            old.unlink(missing_ok=True)

    async def _voiced(self, payload: dict) -> tuple[bytes, bool]:
        """The audio, and whether the chosen voice spoke it."""
        try:
            audio = await self._post(payload)
        except aiohttp.ClientConnectionError:
            await asyncio.sleep(RETRY_AFTER_S)
            audio = await self._post(payload)
        except VoiceMissing:
            other = await self._other_voice(payload["voice"])
            if other is None:
                raise
            if payload["voice"] not in self._missing:
                self._missing.add(payload["voice"])
                log.warning("voice %s is not installed, %s speaks instead", payload["voice"], other)
            audio = await self._post({**payload, "voice": other})
            if not _usable(audio):
                raise TtsError("Piper hat keinen Ton geliefert")
            return audio, False
        if not _usable(audio):
            raise TtsError("Piper hat keinen Ton geliefert")
        return audio, True

    async def _other_voice(self, missing: str) -> str | None:
        """Another installed voice of the same language: better than an answer nobody hears."""
        self._voices_at = float("-inf")
        same = [v["id"] for v in await self.voices() if v.get("lang") == missing[:2] and v.get("id") != missing]
        same.sort(key=lambda other: (NATURAL in other) != (NATURAL in missing))  # The text is written for one kind.
        return same[0] if same else None

    async def _post(self, payload: dict) -> bytes:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            async with http.post(f"{self.base_url}/synthesize", json=payload) as resp:
                if resp.status == 404:
                    raise VoiceMissing(f"Stimme {payload['voice']} ist nicht installiert")
                if resp.status != 200:
                    raise TtsError(f"Piper Fehler {resp.status}")
                return await resp.read()
