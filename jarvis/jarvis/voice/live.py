"""Live mode: a browser (tablet, phone) as microphone and speaker.

The browser streams 16 kHz PCM only while the Live page is open. Speech
segments are transcribed locally and only a sentence that starts with the wake
word reaches the brain, with the command in the same breath ("Jarvis, Licht
an") or in the next sentence. The answer goes back as text plus Piper audio
that the browser plays itself.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
from collections import deque
from typing import TYPE_CHECKING, Awaitable, Callable

from ..areas import Area
from ..audio import wav
from . import ear
from .arbitration import AreaSession
from .sentence_output import SentenceOutput
from .timing import mark, voice_trace, measure_switch, turn_stats
from .. import persona, voicelog
from .stt import KROKO
from .vad import FRAME_BYTES, Endpointer, VadConfig, high_pass
from ..brain.tools import Turn
from .coordinator import KNOWN_END_MS, NO_RECOGNITION, STT_TIMEOUT, TURN_TIMEOUT, _failed, _missed, _too_long, hold_line
from .wake import has_words, says_name, split_wake

if TYPE_CHECKING:
    from ..house import House

log = logging.getLogger(__name__)

LISTEN_SECONDS = 8.0
# Seconds of audio after a located "Jarvis" that count as a spoken sentence rather than a pause.
SPOKEN_AFTER_WAKE_S = 0.8
# Sounds like "Friday" to the wake word model. At the start of a sentence it may well be how Kroko spells her name.
_WEEKDAY = re.compile(r"(?<=\w)\W+freitag", re.I)
MAX_BACKLOG = 2
PREROLL_FRAMES = 10
# While a sentence is still running, the start is checked for the wake word,
# so the device can show "listening" before the speaker has finished.
EARLY_CHECKS_MS = (700, 1400)
SPECULATE_MS = 250
# The loudspeaker of the device still rings this long after an answer.
TAIL_S = 0.3
# The browser hears of a sound this large before it comes: on a slow line nothing else gets through meanwhile, and the
# page would take the silence for a dead line.
ANNOUNCED_BYTES = 20_000


def early_model(model: str) -> str:
    """Kroko is fast enough for the early check; with Whisper the small base model does it."""
    return KROKO if model == KROKO else "base"


class NoRecognition(RuntimeError):
    """The speech recognition did not answer in time."""


class Segmenter:
    """Cuts the endless browser stream into spoken sentences."""

    def __init__(self, noise_filter: int, end_silence_ms: int = 700):
        base = VadConfig.for_noise_filter(noise_filter, end_silence_ms=end_silence_ms)
        self.config = VadConfig(
            margin_db=base.margin_db,
            floor_dbfs=base.floor_dbfs,
            end_silence_ms=base.end_silence_ms,
            no_speech_timeout_ms=10**9,
            max_utterance_ms=base.max_utterance_ms,
        )
        self._noise: float | None = None
        self.count = 0
        self.speech_ends = deque(maxlen=8)
        self.speech_starts = deque(maxlen=8)
        self.reset()

    @property
    def speaking(self) -> bool:
        return self._endpointer.speech_started

    @property
    def key(self) -> tuple[int, int]:
        """Identifies the sentence and its last spoken frame; stays the same through a pause."""
        return self.count, self._endpointer.last_speech_ms

    @property
    def silence_ms(self) -> int:
        return self._endpointer.silence_ms

    @property
    def speech_ms(self) -> int:
        return len(self._audio) // 32

    def audio(self) -> bytes:
        return bytes(self._audio)

    def reset(self) -> None:
        self.count += 1
        self._endpointer = Endpointer(self.config)
        self._endpointer._noise = self._noise
        self._pre: deque[bytes] = deque(maxlen=PREROLL_FRAMES)
        self._audio = bytearray()
        self._buffer = b""

    def feed(self, chunk: bytes) -> list[tuple[bytes, tuple[int, int]]]:
        self._buffer += chunk
        done: list[tuple[bytes, tuple[int, int]]] = []
        while len(self._buffer) >= FRAME_BYTES:
            frame, self._buffer = self._buffer[:FRAME_BYTES], self._buffer[FRAME_BYTES:]
            ep = self._endpointer
            was_speaking = ep.speech_started
            result = ep.feed(frame)
            if ep.speech_started:
                if not was_speaking:
                    self._audio.extend(b"".join(self._pre))
                self._audio.extend(frame)
            else:
                self._pre.append(frame)
            if result in ("end", "timeout"):
                self._noise = ep._noise
                segment = bytes(self._audio) if result == "end" else b""
                key = self.key
                if segment:
                    self._note(key)
                remaining = self._buffer
                self.reset()
                self._buffer = remaining
                if segment:
                    done.append((segment, key))
        return done

    def _note(self, key: tuple[int, int]) -> None:
        end = time.monotonic() - self.silence_ms / 1000
        self.speech_ends.append((key, end))
        self.speech_starts.append((key, end - self._endpointer.speech_ms / 1000))

    def cut(self) -> tuple[bytes, tuple[int, int]] | None:
        """End the running sentence now, as if the pause had been long enough."""
        if not self.speaking or not self._audio:
            return None
        self._noise = self._endpointer._noise
        item = (bytes(self._audio), self.key)
        self._note(self.key)
        self.reset()
        return item


class LiveSession:
    """One browser in Live mode."""

    def __init__(self, house: "House", send: Callable[[dict], Awaitable[None]]):
        self.house = house
        self._send = send
        self._send_lock = asyncio.Lock()
        self._wake_tail_s = 0.0
        self.station = f"browser-{time.monotonic_ns()}"
        self.session = AreaSession("live")
        self.area = self._resolve_area(None)
        self.phase = "idle"
        self.until = 0.0
        self.segmenter = Segmenter(int(house.settings.get("mic.noise_filter")), int(house.settings.get("voice.end_silence_ms")))
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._played = asyncio.Event()
        self._expected_turn = None
        self._playback_ok = False
        self._audio_report = None
        self._speech_end = None
        self._transcribed = None
        self._stt_ms = 0
        self._early: asyncio.Task | None = None
        self._spec: tuple[tuple[int, int], asyncio.Future] | None = None
        self._fast: tuple[int, int] | None = None  # a sentence that is a whole order as it stands
        self._early_segment = 0
        self._early_step = 0
        self._acoustic_segment = None
        self._tasks = set()
        self._job: asyncio.Task | None = None
        self._gen = 0
        self._epoch = 0
        self._played_at = float("-inf")

    # ----------------------------------------------------------- browser
    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def cancel_turns(self):
        self._gen += 1
        self._epoch += 1
        pending = tuple(self._tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._expected_turn = self._audio_report = self._spec = None
        self.segmenter.reset()
        self.session.reset()
        while not self.queue.empty():
            self.queue.get_nowait()

    def _resolve_area(self, area_id: str | None) -> Area:
        """Room context for sentences without a room. The answer never goes to its zone."""
        area = self.house.areas.get(area_id) if area_id else None
        return area or Area("live", "Live", None, None, [])

    async def send(self, message: dict) -> None:
        async with self._send_lock:
            size = len(message.get("audio") or "")
            if size > ANNOUNCED_BYTES:
                await self._send({"type": "sending", "bytes": size})
            await self._send(message)

    async def command(self, message: dict) -> None:
        kind = message.get("type")
        if kind in ("hello", "area"):
            area = self._resolve_area(str(message.get("area") or "") or None)
            if area.id != self.area.id:
                await self.cancel_turns()
                await self.send({"type": "stop"})
                self._played.set()
                await self._state("idle")
            self.area = area
            await self.send({"type": "ready", "area": self.area.public(), "phase": self.phase})
        elif kind == "playback_started" and self._audio_report:
            turn_id, start, utterance, trace = self._audio_report
            if message.get("turn") == turn_id:
                if trace:
                    trace.mark("playback_started")
                utterance["timing"]["transcript_to_audio_ms"] = (time.monotonic() - start) * 1000
                if self.house.coordinator.last is utterance:
                    self.house.events.publish({"type": "utterance", "utterance": utterance})
                self._audio_report = None
        elif kind == "played" and message.get("turn") == self._expected_turn:
            self._playback_ok = message.get("heard", True) is True
            self._played_at = time.monotonic()
            self._played.set()

    def feed(self, data: bytes) -> None:
        # Audio keeps flowing while Jarvis thinks or speaks, so a new "Jarvis" can cut him off.
        self.segmenter.config.end_silence_ms = int(self.house.settings.get("voice.end_silence_ms"))
        busy = self.phase in ("thinking", "speaking")
        for item in self.segmenter.feed(data):
            if not self._own_tail(item[1]):
                self._enqueue(item)
        if busy:
            return
        self._maybe_early()
        self._speculate()
        if self._fast is not None:
            self._cut_fast()

    def _own_tail(self, key: tuple[int, int]) -> bool:
        """A short sound that began and ended right after an answer is the loudspeaker. Closing the microphone for that
        moment instead cost the first word of whoever answered quickly."""
        return (dict(self.segmenter.speech_starts)[key] >= self._played_at - 0.1
                and dict(self.segmenter.speech_ends)[key] <= self._played_at + TAIL_S)

    def _enqueue(self, item: tuple[bytes, tuple[int, int]]) -> None:
        while self.queue.qsize() >= MAX_BACKLOG:
            self.queue.get_nowait()
            self.house.coordinator.new_trace("browser", self.area.id, self.station).mark("rejected", "backlog")
        self.queue.put_nowait(item)

    def _speculate(self) -> None:
        """Start recognition on a short pause; the result is used if the pause ends the sentence."""
        seg = self.segmenter
        if not seg.speaking or not self.house.settings.get("voice.speculative"):
            return
        if self.phase == "idle" and self.house.wake_detector.available and self._acoustic_segment != seg.count:
            return
        if self._spec is not None and self._spec[0] != seg.key:
            if not self._spec[1].done():
                return
            self._spec = None
        if self._spec is None and seg.silence_ms >= SPECULATE_MS:
            key = seg.key
            future = self._spawn(self._transcribe(seg.audio()))
            self._spec = (key, future)
            future.add_done_callback(lambda done, key=key: self._maybe_cut(key, done))

    def _maybe_cut(self, key: tuple[int, int], done: asyncio.Future) -> None:
        """A finished instant command needs no longer pause: answer right away."""
        if done.cancelled() or done.exception() is not None:
            return
        seg = self.segmenter
        if seg.key != key or not seg.speaking or self.phase in ("thinking", "speaking"):
            return
        transcript = done.result()
        if transcript.usable:
            self.house.coordinator.prepare(transcript.text, self.area)
        if not transcript.usable:
            return
        if not self.house.coordinator.complete(transcript.text, self.session):
            # As at the boards: a whole order for one clear device needs only a short pause.
            addressed = self.phase in ("listening", "followup") or split_wake(transcript.text)[0]
            if addressed and self.house.coordinator._fast_order(transcript.text, self.session, self.area):
                self._fast = key
                self._cut_fast()
            return
        self._cut()

    def _cut_fast(self) -> None:
        seg = self.segmenter
        if self._fast != seg.key:
            self._fast = None  # The speaker went on.
        elif seg.silence_ms >= KNOWN_END_MS:
            self._fast = None
            self._cut()

    def _cut(self) -> None:
        item = self.segmenter.cut()
        if item is not None:
            self._enqueue(item)

    async def _transcribe(self, pcm: bytes):
        house = self.house
        raw, pcm = pcm, high_pass(pcm, int(house.settings.get("mic.noise_filter")))
        work = asyncio.to_thread(
            house.stt.transcribe,
            pcm,
            model=house.settings.get("stt.model"),
            language=house.settings.get("stt.language"),
            prompt=house.coordinator._stt_prompt(self.area.id),
            raw=raw,
        )
        try:
            # The next sentence waits for this one. Without a limit a stuck recognition would silence the tablet for good.
            transcript = await asyncio.wait_for(work, STT_TIMEOUT)
            return await asyncio.wait_for(ear.settle(house, self.area.id, transcript, addressed=self.phase == "listening", session=self.session), STT_TIMEOUT)
        except asyncio.TimeoutError:
            raise NoRecognition from None

    def _maybe_early(self) -> None:
        seg = self.segmenter
        if self.phase != "idle" or not seg.speaking or self._early is not None:
            return
        if not self.house.settings.get("live.early_wake"):
            return
        if self._early_segment != seg.count:
            self._early_segment = seg.count
            self._early_step = 0
        if self._early_step < len(EARLY_CHECKS_MS) and seg.speech_ms >= EARLY_CHECKS_MS[self._early_step]:
            self._early_step += 1
            self._early = self._spawn(self._early_wake(seg.audio(), seg.count))

    async def _early_wake(self, pcm: bytes, segment: int) -> None:
        house = self.house
        language = house.settings.get("stt.language")
        try:
            if house.wake_detector.available:
                offset = await asyncio.to_thread(house.wake_detector.locate, pcm)
                if offset is not None and segment == self.segmenter.count and self.phase == "idle":
                    self._acoustic_segment = segment
                    await self.send({"type": "state", "phase": "listening"})
                return
            transcript = await asyncio.to_thread(
                house.stt.transcribe,
                high_pass(pcm, int(house.settings.get("mic.noise_filter"))),
                model=early_model(house.settings.get("stt.model")),
                language=language if language in ("de", "en") else "de",
                prompt=persona.name(),
            )
        except Exception:  # noqa: BLE001
            log.debug("early wake check failed", exc_info=True)
            return
        finally:
            self._early = None
        if segment != self.segmenter.count or self.phase != "idle":
            return
        if split_wake(transcript.text)[0]:
            # Early recognition is visual feedback only. The complete segment authorizes the turn.
            await self.send({"type": "state", "phase": "listening"})

    async def _render(self, text: str, lang: str) -> tuple[str | None, float]:
        """Piper audio as base64 WAV for the browser; the Audioserver stays out of Live answers."""
        try:
            rendered = await self.house.speech.render(text, lang, lead_ms=0)
        except Exception as exc:  # noqa: BLE001
            log.warning("live answer without audio: %s", exc)
            self.house.events.log("audio", "Live-Antwort ohne Ton", str(exc)[:200])
            return None, 0.0
        return base64.b64encode(wav.encode(rendered)).decode("ascii"), rendered.duration

    async def _wait_played(self, audio: str | None, duration: float) -> bool:
        if not audio:
            return False
        try:
            await asyncio.wait_for(self._played.wait(), timeout=duration + 4.0)
            return self._playback_ok
        except asyncio.TimeoutError:
            return False

    async def announce(self, text: str, lang: str) -> None:
        """A timer or reminder set from this browser rings here."""
        audio, _ = await self._render(text, lang)
        await self.send({"type": "announce", "text": text, "audio": audio})

    async def _state(self, phase: str, until: float = 0.0) -> None:
        trace = voice_trace.get()
        if phase == "listening" and trace is not None:
            self.session.activation_id = trace.activation_id or trace.id
        self.phase = phase
        self.until = until
        await self.send({"type": "state", "phase": phase})

    # ------------------------------------------------------------ worker
    async def run(self) -> None:
        await self.send({"type": "state", "phase": self.phase})
        while True:
            try:
                segment, key = await asyncio.wait_for(self.queue.get(), 0.25)
            except asyncio.TimeoutError:
                idle = self._job is None or self._job.done()
                # A sentence begun inside the window is still being spoken: let it finish.
                if (self.phase in ("listening", "followup") and idle and not self.segmenter.speaking
                        and time.monotonic() > self.until):
                    # Nobody spoke. The dialogue stays for the next "Jarvis", an open question does not.
                    self.session.wait_for_name(float(self.house.settings.get("voice.conversation_s")))
                    await self._state("idle")
                continue
            await self._next(segment, key)

    async def _next(self, segment: bytes, key: tuple[int, int]) -> None:
        """Hand over the next sentence, after the one before it left recognition. A cough must not replace a command."""
        epoch = self._epoch
        while self._job and not self._job.done() and self.phase not in ("thinking", "speaking"):
            await asyncio.sleep(0.03)
        if epoch == self._epoch:
            self._dispatch(segment, key)

    def _dispatch(self, segment: bytes, key: tuple[int, int]) -> None:
        if self._job and not self._job.done() and self.phase in ("thinking", "speaking"):
            self._spawn(self._preempt(segment, key))
            return
        self._gen += 1
        gen = self._gen
        self._job = self._spawn(self._guarded(segment, key, gen))

    async def _guarded(self, segment: bytes, key: tuple[int, int], gen: int) -> None:
        try:
            trace = self.house.coordinator.new_trace("browser", self.area.id, self.station)
            if self.phase == "listening":
                trace.activation_id = self.session.activation_id
            duration = len(segment) / 32000
            trace.started -= duration
            trace.timestamp -= duration
            end = dict(self.segmenter.speech_ends).get(key)
            if end is not None:
                trace.mark("speech_end", moment=end)
            token = voice_trace.set(trace)
            try:
                trace.mark("segment")
                await self._segment(segment, key, gen)
            except asyncio.CancelledError:
                trace.mark("cancelled")
                raise
            except Exception:
                trace.mark("error", "processing")
                raise
            finally:
                voice_trace.reset(token)
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001
            await self._apologise(exc, gen)

    async def _apologise(self, exc: Exception, gen: int) -> None:
        """Something failed. Whoever was talking to Jarvis hears it; a sentence nobody addressed to him only shows it."""
        if self._gen != gen:
            return
        log.error("live segment failed", exc_info=exc)
        addressed = self.phase != "idle"
        line = (NO_RECOGNITION if isinstance(exc, NoRecognition) else _too_long("de") if isinstance(exc, TimeoutError)
                else _failed("de"))
        self._nothing(f"Fehler bei der Verarbeitung: {type(exc).__name__}: {exc}")
        await self.send({"type": "error", "text": "Das hat nicht geklappt."})
        if addressed:
            await self._play_line(line, "de", gen)
        if self._gen == gen:
            await self._end()

    async def _addressed(self, pcm: bytes, speculative=None):
        detector = self.house.wake_detector
        offset = None
        self._wake_tail_s = 0.0
        if detector.available:
            offset = await asyncio.to_thread(detector.locate, pcm)
            if offset is None:
                return None, False, ""
        transcript = await speculative if speculative is not None else await self._transcribe(pcm)
        woke, rest = split_wake(transcript.text)
        if offset is not None:
            self._wake_tail_s = max(0, len(pcm) - offset) / 32000
        if offset is not None and not woke:
            suffix = await self._transcribe(pcm[offset:])
            if persona.is_friday() and _WEEKDAY.search(transcript.text) and not _WEEKDAY.search(suffix.text):
                # The model woke on the weekday: "Heute ist Freitag" names nobody.
                return transcript, False, ""
            return suffix, True, suffix.text if suffix.usable else ""
        return transcript, woke and transcript.usable, rest

    async def _preempt(self, segment: bytes, key: tuple[int, int]) -> None:
        """A sentence spoken while Jarvis is busy. Only "Jarvis" replaces what he is doing."""
        try:
            trace = self.house.coordinator.new_trace("browser", self.area.id, self.station)
            voice_trace.set(trace)  # Independent interruption task.
            trace.mark("interrupt_candidate")
            transcript, woke, rest = await self._addressed(segment)
            mark("wake" if woke else "rejected")
        except Exception:  # noqa: BLE001
            log.debug("interrupt transcription failed", exc_info=True)
            return
        transcribed = time.monotonic()
        if self.phase not in ("thinking", "speaking"):
            # He finished while we were listening: the sentence is an ordinary next command.
            await self._next(segment, key)
            return
        if not woke:
            return
        self._gen += 1
        gen = self._gen
        if self._job and not self._job.done():
            self._job.cancel()
        self._expected_turn = None
        self._audio_report = None
        self.session.interrupt()
        self.session.woke()  # "Jarvis" starts the conversation again, here as in the rooms.
        await self.send({"type": "stop"})
        self.house.events.log("voice", "Live unterbrochen", rest[:80])
        if not has_words(rest):
            await self._state("listening", time.monotonic() + LISTEN_SECONDS)
            return
        self._speech_end = dict(self.segmenter.speech_ends).get(key)
        self._transcribed = transcribed
        self._job = self._spawn(self._guarded_text(rest, transcript.lang, segment, gen))

    async def _guarded_text(self, text: str, lang: str, pcm: bytes, gen: int) -> None:
        try:
            await self._handle(text, lang, pcm, followup=False, gen=gen)
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001
            await self._apologise(exc, gen)

    async def _segment(self, pcm: bytes, key: tuple[int, int] | None = None, gen: int | None = None) -> None:
        # What counts is when the sentence began, not when its closing pause was over.
        spoken_from = dict(self.segmenter.speech_ends).get(key, time.monotonic()) - len(pcm) / 32000
        if self.phase in ("listening", "followup") and spoken_from > self.until:
            await self._end()
        started = time.monotonic()
        spec, self._spec = self._spec, None
        if self.phase == "idle" and self.house.wake_detector.available:
            speculative = spec[1] if spec is not None and key is not None and spec[0] == key else None
            transcript, woke, rest = await self._addressed(pcm, speculative)
            if not woke:
                mark("rejected", "no_wake")
                await self._state("idle")
                return
        else:
            if spec is not None and key is not None and spec[0] == key:
                transcript = await spec[1]
            else:
                transcript = await self._transcribe(pcm)
            woke, rest = split_wake(transcript.text)
            woke = woke and transcript.usable
        if not self._current(gen):
            return
        self._speech_end = dict(self.segmenter.speech_ends).get(key)
        self._transcribed = time.monotonic()
        mark("wake" if woke else "transcript", "usable" if transcript.usable else "empty")
        self._stt_ms = int((self._transcribed - started) * 1000)
        if not transcript.usable and not woke:
            if self.phase == "idle":
                await self._state("idle")
            if self.phase == "listening":
                await self._not_understood(transcript.text, "de", gen)
            return
        followup = self.phase == "followup" and not woke
        if woke:
            self.session.woke()
        if self.phase == "idle":
            if not woke:
                mark("rejected", "no_wake")
                if says_name(transcript.text):
                    self._nothing("Weckwort erkannt, aber nicht am Satzanfang", transcript.text)
                await self._state("idle")
                return
            if not has_words(rest):
                await self.send({"type": "heard", "text": transcript.text})
                if self._wake_tail_s >= SPOKEN_AFTER_WAKE_S:
                    # "Jarvis" was heard and a sentence followed, but nothing usable came of it.
                    self._nothing("Weckwort erkannt, der Satz danach war nicht verständlich", transcript.text)
                    await self._play_line(_missed(transcript.lang or "de"), transcript.lang or "de", gen)
                await self._state("listening", time.monotonic() + LISTEN_SECONDS)
                return
            text = rest
        else:
            if woke and not has_words(rest):
                await self._state("listening", time.monotonic() + LISTEN_SECONDS)
                return
            text = rest if woke else transcript.text
        await self._handle(text, transcript.lang, pcm, followup, gen)

    async def _not_understood(self, text: str, lang: str, gen: int | None) -> None:
        """Say so and listen again, twice at most: a running television would keep him apologising without end."""
        self.session.missed += 1
        if self.session.missed > 2:
            self._nothing("Wieder kein verwertbarer Satz, Jarvis fragt nicht weiter nach", text)
            await self._end()
            return
        self._nothing("Nach dem Weckwort kein verwertbarer Satz, Jarvis hat nachgefragt", text)
        await self._play_line(_missed(lang), lang, gen)
        if self._current(gen):
            await self._state("listening", time.monotonic() + LISTEN_SECONDS)

    def _nothing(self, reason: str, text: str = "") -> None:
        """For the Logs page: the tablet heard something, and no answer came of it."""
        self.house.voicelog.add(voicelog.dropped(source="Live", area=self.area.name, reason=reason, text=text,
                                                 stt_ms=getattr(self, "_stt_ms", 0)))

    def _current(self, gen: int | None) -> bool:
        return gen is None or self._gen == gen

    async def _handle(self, text: str, lang: str, pcm: bytes, followup: bool = False, gen: int | None = None) -> None:
        house = self.house
        coordinator = house.coordinator
        if not self._current(gen):
            return
        transcribed, speech_end = self._transcribed, self._speech_end
        await self._state("thinking")
        started = time.monotonic()
        person_id = await coordinator.who(pcm)
        if not self._current(gen):
            return
        if house.settings.get("voice.known_speakers_only") and person_id is None:
            self._nothing("Stimme nicht zugeordnet, nur bekannte Stimmen sind erlaubt", text)
            await self._end()
            return
        house.sample.capture(self.area.id, "browser", pcm, voice_trace.get())
        anrede = coordinator._anrede(Turn(area=self.area, lang=lang, text=text, person_id=person_id))

        async def hold() -> None:
            await self._play_line(hold_line(lang, anrede), lang, gen)

        first_report = {"timing": {}}

        async def play_sentence(sentence, actions=None, report=None):
            report = first_report if report is None else report
            render_started = time.monotonic()
            audio, duration = await self._render(sentence, lang) if sentence else (None, 0.0)
            report["timing"].setdefault("voice", int((time.monotonic() - render_started) * 1000))
            mark("tts", "ready" if audio else "silent")
            if not self._current(gen):
                return False
            self._played.clear()
            await self._state("speaking")
            turn_id = str(time.monotonic_ns())
            self._expected_turn = turn_id
            if "transcript_to_audio_ms" not in report["timing"]:
                self._audio_report = (turn_id, transcribed or started, report, voice_trace.get())
            try:
                await self.send({"type": "reply", "text": sentence, "actions": actions or [], "audio": audio, "turn": turn_id})
                return await self._wait_played(audio, duration)
            finally:
                if self._expected_turn == turn_id:
                    self._expected_turn = None
                    self._audio_report = None

        stats: dict = {}
        turn_stats.set(stats)
        async with SentenceOutput(play_sentence, lambda: self._current(gen),
                             lambda sentence: house.piper.prerender(sentence, lang)) as output:
            with measure_switch(transcribed, speech_end) as trace:
                trace.station = self.station
                mark("transcript")
                async with asyncio.timeout(TURN_TIMEOUT):
                    reply, done = await coordinator.handle_text(
                        self.session, self.area, text, lang, person_id, origin="live", followup=followup, hold=hold
                    )
            brain_ms = int((time.monotonic() - started) * 1000)
        switching = trace.measurements()
        if switching:
            coordinator.switches.append(switching)
        if not self._current(gen):
            return
        if not reply and not done:
            if followup:
                house.events.log("voice", f"Live, nicht an {persona.name()}: „{text}“", "Gespräch beendet")
                self._nothing("Nicht an Jarvis gerichtet, Gespräch beendet", text)
                await self._end()
                return
            await self._not_understood(text, lang, gen)
            return
        self.session.missed = 0
        await self.send({"type": "heard", "text": text})
        latency = brain_ms + self._stt_ms
        coordinator.latencies.append(latency)
        coordinator.last = utterance = {
            "ts": time.time(),
            "trace_id": voice_trace.get().id if voice_trace.get() else None,
            "area": f"Live · {self.area.name}",
            "text": text,
            "reply": reply,
            "actions": done,
            "ms": latency,
            "timing": {"stt": self._stt_ms, "brain": brain_ms, **switching},
            "switch_summary": coordinator.switch_summary(),
        }
        utterance["timing"].update(first_report["timing"])
        house.events.publish({"type": "utterance", "utterance": coordinator.last})
        house.events.log("voice", f"Live: „{text}“", reply[:200])
        rest = output.remainder(reply)
        if not rest:
            heard = output.heard
        else:
            heard = await play_sentence(rest, done, utterance) and output.heard
        mark("playback_result", "reported" if heard else "unconfirmed")
        timing = utterance["timing"]
        house.voicelog.add(voicelog.build(
            source="Live", area=self.area.name, text=text, reply=reply, actions=done,
            pause_ms=float(house.settings.get("voice.end_silence_ms")), stt_ms=self._stt_ms,
            to_audio_ms=timing.get("transcript_to_audio_ms"), answer_ms=brain_ms,
            voice={"tts": timing.get("voice")}, stats=stats, switching=switching, route=self.session.route,
        ))
        if not self._current(gen):
            return
        coordinator.note_playback(self.session, reply, heard)
        offer = await coordinator.take_suggestion(self.session)
        if not self._current(gen):
            return
        if offer is not None:
            audio, duration = await self._render(offer.question, lang)
            self._played.clear()
            await self.send({"type": "reply", "text": offer.question, "actions": [], "audio": audio})
            heard = await self._wait_played(audio, duration)
            if not self._current(gen):
                return
            coordinator.note_playback(self.session, offer.question, heard)
        seconds = float(self.house.settings.get("voice.followup_s"))
        if self.session.pending is not None or self.session.affair is not None:
            seconds = max(seconds, 6.0)
        if (seconds > 0 and (self.house.settings.get("voice.free_followup") or (reply and self.session.expects_reply()))
                and self.session.keep_talking(float(self.house.settings.get("voice.conversation_s")))):
            await self._state("followup", time.monotonic() + seconds)
        else:
            self.session.wait_for_name(float(self.house.settings.get("voice.conversation_s")))
            await self._state("idle")

    async def _play_line(self, text: str, lang: str, gen: int | None) -> None:
        """One short line on this device. Used when a search runs long, or nothing was understood."""
        if not self._current(gen):
            return
        text = persona.voiced(text)
        audio, duration = await self._render(text, lang)
        if not self._current(gen):
            return
        self._played.clear()
        await self._state("speaking")
        await self.send({"type": "reply", "text": text, "actions": [], "audio": audio})
        await self._wait_played(audio, duration)

    async def _end(self) -> None:
        """Back to waiting for "Jarvis", with a fresh conversation next time."""
        self._expected_turn = None
        self.session.reset()
        await self._state("idle")
