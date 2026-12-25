"""A tablet in Live mode on a clock that jumps. Every word is a tone of its own, so the recognition hears exactly the
words that are in the sound it gets: what the segmenter cuts off is really gone."""

from __future__ import annotations

import asyncio
import random
import time
from types import SimpleNamespace

import numpy as np

from jarvis.voice.live import LiveSession
from jarvis.voice.stt import Transcript

from .sim_boards import JumpingLoop

PACKET_S = 0.1
WORD_S = 0.3  # seconds per word


class LiveSim:
    def __init__(self, house, monkeypatch, seed=0, detector=True):
        self.house, self.rng, self.loop = house, random.Random(seed), JumpingLoop()
        self.words: list[str] = []
        self.noise = np.random.default_rng(seed)
        self.track: dict[int, np.ndarray] = {}  # packet number -> what is audible then
        self.handled: list[tuple[float, str]] = []
        self.sent: list[tuple[float, dict]] = []
        self.think = lambda: self.rng.choice([0.05, 0.4, 2.0])
        self.answer = lambda text: f"Antwort auf {text}."
        self.speak_s = lambda text: max(0.6, len(text) * 0.06)
        self.stt_s = lambda: self.rng.choice([0.1, 0.15, 0.5])
        self._playing = None
        loop = self.loop
        offset = time.time() - loop.time()
        monkeypatch.setattr(time, "monotonic", loop.time)
        monkeypatch.setattr(time, "time", lambda: loop.time() + offset)
        monkeypatch.setattr("jarvis.voice.timing.monotonic", loop.time)

        async def thread(function, /, *args, **kwargs):
            if function == house.stt.transcribe:
                await asyncio.sleep(self.stt_s())
            elif function == house.wake_detector.locate:
                await asyncio.sleep(0.03)
            return function(*args, **kwargs)

        monkeypatch.setattr(asyncio, "to_thread", thread)
        house.stt.transcribe = lambda pcm, raw=None, **kw: self._transcribe(raw if raw is not None else pcm)
        house.wake_detector = SimpleNamespace(available=detector, locate=self._locate)

        async def nobody(pcm):
            return None

        house.coordinator.who = nobody
        house.coordinator.handle_text = self._handle

        async def render(text, lang, **kw):
            await asyncio.sleep(0.1)
            return SimpleNamespace(samples=np.zeros(240, dtype="<i2"), rate=24000, duration=self.speak_s(text))

        house.speech.render = render
        monkeypatch.setattr("jarvis.voice.live.wav.encode", lambda pcm: b"wav")
        self.session = LiveSession(house, self._to_browser)

    # ------------------------------------------------------------- words
    def _tone(self, word):
        if word not in self.words:
            self.words.append(word)
        f = 200 + 50 * self.words.index(word)
        n = int(16000 * WORD_S)
        t = np.arange(n) / 16000
        shape = np.minimum(1, np.minimum(np.arange(n), n - np.arange(n)) / 800)
        # A voice swells and fades; an even tone would pass for the noise of the room.
        return np.sin(2 * np.pi * f * t) * 14000 * shape * (0.35 + 0.65 * np.abs(np.sin(2 * np.pi * 5 * t)))

    def heard(self, pcm: bytes) -> list[tuple[str, int]]:
        """(word, where it begins) for every word that is at least two thirds there."""
        x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(float)
        found: list[list] = []
        step = 320
        for start in range(0, len(x) - 640, step):
            part = x[start : start + 640]
            if np.sqrt(np.mean(part**2)) < 1500:
                continue
            spectrum = np.abs(np.fft.rfft(part, 16000))
            index = round((int(spectrum[:8000].argmax()) - 200) / 50)
            if not 0 <= index < len(self.words):
                continue
            word = self.words[index]
            if found and found[-1][0] == word and start - found[-1][2] <= 4 * step:
                found[-1][2] = start
            else:
                found.append([word, start, start])
        return [(w, a) for w, a, b in found if b - a >= 16000 * WORD_S * 0.55]

    def _transcribe(self, pcm):
        words = " ".join(w for w, _ in self.heard(pcm))
        return Transcript(words, "de", -0.2, 0.01) if words else Transcript("", "de", -9.0, 1.0)

    def _locate(self, pcm):
        words = self.heard(pcm[: 1800 * 32])
        return next((at * 2 + int(WORD_S * 32000) for w, at in words if w == "Jarvis"), None)

    # ----------------------------------------------------------- the room
    def say(self, text: str, delay: float = 0.0, gap: float = 0.06, only_s: float = 60.0) -> float:
        """Speak; the time the last word ends."""
        start = self.loop.time() + delay
        parts = []
        for word in text.split():
            parts += [np.zeros(int(16000 * gap)), self._tone(word)]
        sound = np.concatenate(parts)[: int(only_s * 16000)]
        size = int(16000 * PACKET_S)
        first = round(start / PACKET_S)
        sound = np.pad(sound, (0, -len(sound) % size))
        for i in range(len(sound) // size):
            piece = sound[i * size : (i + 1) * size]
            self.track[first + i] = self.track.get(first + i, 0) + piece
        return (first + len(sound) // size) * PACKET_S

    async def _microphone(self):
        number = round(self.loop.time() / PACKET_S)
        while True:
            number += 1
            await asyncio.sleep(max(0, number * PACKET_S - self.loop.time()))
            data = self.noise.normal(0, 25, int(16000 * PACKET_S)) + self.track.pop(number - 1, 0)
            self.session.feed(np.clip(data, -32768, 32767).astype("<i2").tobytes())

    # -------------------------------------------------------- the browser
    async def _to_browser(self, message):
        self.sent.append((self.loop.time(), message))
        if message["type"] == "stop" and self._playing:
            self._playing.cancel()
        if message["type"] == "reply" and message["audio"]:
            before = self._playing

            async def play():
                if before is not None and not before.done():
                    await asyncio.wait([before])
                await asyncio.sleep(self.speak_s(message["text"]))
                await self.session.command({"type": "played", "turn": message.get("turn"), "heard": True})

            self._playing = asyncio.ensure_future(play())

    async def _handle(self, session, area, text, lang, person_id, origin="", followup=False, hold=None):
        self.handled.append((self.loop.time(), text))
        await asyncio.sleep(self.think())
        return self.answer(text), []

    def replies(self):
        return [m["text"] for _, m in self.sent if m["type"] == "reply"]

    def run(self, scenario):
        async def whole():
            worker = asyncio.ensure_future(self.session.run())
            microphone = asyncio.ensure_future(self._microphone())
            await asyncio.sleep(2)
            await scenario()
            for task in (worker, microphone):
                if task.done():
                    task.result()
                task.cancel()

        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(whole())
        finally:
            for task in asyncio.all_tasks(self.loop):
                task.cancel()
            self.loop.run_until_complete(asyncio.sleep(0))
            asyncio.set_event_loop(None)
            self.loop.close()
