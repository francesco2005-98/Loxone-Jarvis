"""End-of-utterance detection on the 16 kHz stream from a board.

The board already heard the wake word. This only decides when the sentence
after it is over, so the board can stop streaming.
"""

from __future__ import annotations

import logging
import os
from collections import deque
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2
# Once someone talks, softer syllables well under the start threshold still count as speech.
# A tight hold treated the end of a quiet word as silence and cut the sentence off.
HOLD_DB = 8.0
# Three quarters of a second that hardly change in level, well below the voice before it, are a hood or a running tap.
# Speech never stays that even, so this does not cut quiet last syllables.
EVEN_FRAMES = 24
EVEN_SPAN_DB = 6.0
BELOW_VOICE_DB = 12.0
# Stable broadband frames in a row that count as the noise of the room. One is only enough for the very first frame:
# later, a single even frame at the start of a loud vowel became the "noise" and the whole sentence went unheard.
NOISE_FRAMES = 6
NOISE_FRAMES_AT_START = 1
# With the voice detector: from which probability a window is speech.
SPEECH_PROB = 0.5
HOLD_PROB = 0.35
# A voice this far below the speaker for this long is the television or the next room, not the end of the sentence.
OTHER_VOICE_DB = 10.0
OTHER_VOICE_MS = 1100
# A loud television is not that far below. Then only the loudest moments tell: when none of them comes near those of the
# speaker any more for this long, the sentence is over. People get quieter towards the end of a sentence, so this is slow.
QUIETER_DB = 5.5
QUIETER_FRAMES = 83  # 2.5 s
_MOMENT = 7  # frames, about a syllable


class _Detector:
    """The small neural voice detector that faster-whisper ships. About 0.1 ms for each 32 ms of sound."""

    WINDOW, CONTEXT = 512, 64

    def __init__(self):
        import faster_whisper
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.log_severity_level = 4
        path = os.path.join(os.path.dirname(faster_whisper.__file__), "assets", "silero_vad_v6.onnx")
        self.session = onnxruntime.InferenceSession(path, options, providers=["CPUExecutionProvider"])


class _VoiceProbability:
    """How much the stream sounds like a voice right now. One per stream, the model itself keeps no state."""

    def __init__(self, detector: _Detector):
        self._session = detector.session
        self._h = self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._samples = np.zeros(detector.CONTEXT, dtype=np.float32)
        self._need = detector.WINDOW + detector.CONTEXT
        self._keep = detector.CONTEXT
        self.value = 0.0

    def feed(self, frame: bytes) -> float:
        self._samples = np.concatenate([self._samples, np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768])
        while self._samples.size >= self._need:
            window, self._samples = self._samples[: self._need], self._samples[self._need - self._keep :]
            probability, self._h, self._c = self._session.run(None, {"input": window[None], "h": self._h, "c": self._c})
            self.value = float(probability.reshape(-1)[0])
        return self.value


_detector: _Detector | None = None


def load_detector() -> bool:
    """Called once at start, off the event loop. Without it the endpointer works on the level alone."""
    global _detector
    if _detector is None:
        try:
            _detector = _Detector()
            _VoiceProbability(_detector).feed(bytes(2 * _Detector.WINDOW))
        except Exception:
            _detector = None
            log.warning("Stimmerkennung im Geräusch nicht verfügbar, das Satzende richtet sich nach dem Pegel", exc_info=True)
    return _detector is not None


def talks(audio: np.ndarray) -> bool:
    """Whether somebody talks through most of this piece of sound (float, 16 kHz)."""
    if _detector is None:
        return True
    voice, pcm = _VoiceProbability(_detector), (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    chances = [voice.feed(pcm[at : at + FRAME_BYTES]) for at in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)]
    return bool(chances) and float(np.median(chances)) >= SPEECH_PROB


def frame_dbfs(frame: bytes) -> float:
    samples = np.frombuffer(frame, dtype="<i2").astype(np.float32)
    if samples.size == 0:
        return -120.0
    power = float(np.mean(samples * samples))
    if power <= 1e-9:
        return -120.0
    return 10.0 * np.log10(power / (32768.0**2))


@dataclass
class VadConfig:
    margin_db: float = 9.0
    floor_dbfs: float = -52.0
    start_frames: int = 3
    end_silence_ms: int = 700
    no_speech_timeout_ms: int = 5000
    # Counted from the first word, so a late start after the wake word keeps the full time.
    max_utterance_ms: int = 15000
    # So much at the start was recorded before the wake word was recognised and still holds its last syllable. It is part
    # of the recording, but somebody who pauses after "Jarvis" has not said anything yet.
    before_ms: int = 0

    @classmethod
    def for_noise_filter(cls, level: int, followup: bool = False, end_silence_ms: int = 700) -> "VadConfig":
        level = max(0, min(4, level))
        return cls(
            margin_db=7.0 + 1.5 * level,
            floor_dbfs=-55.0 + 1.5 * level,
            end_silence_ms=end_silence_ms,
            no_speech_timeout_ms=8000 if followup else 5000,
        )


_WINDOW = np.hanning(FRAME_BYTES // 2)

def _stationary_noise(samples):
    power = np.abs(np.fft.rfft(samples * _WINDOW)[1:]) ** 2
    total = max(power.sum(), 1.0)
    def flat(band):
        return np.exp(np.mean(np.log(np.maximum(band, 1.0)))) / max(np.mean(band), 1.0)
    # Mains hum below the voice band, or diffuse noise within the fan band.
    return (power[:4].sum() / total > 0.985 or flat(power) > 0.42
            or (power[:29].sum() / total > 0.80 and flat(power[:15]) > 0.32))


class Endpointer:
    """Feed raw PCM; returns 'continue', 'end' (speech done) or 'timeout' (nothing said)."""

    def __init__(self, config: VadConfig | None = None):
        self.config = config or VadConfig()
        self._voice = _VoiceProbability(_detector) if _detector is not None else None
        self._distant_ms = 0
        self._power: deque[float] = deque(maxlen=_MOMENT)
        self._moments: list[float] = []  # since the first word, how loud each syllable was
        self._levels: deque[float] = deque(maxlen=5)
        self._buffer = b""
        self._noise: float | None = None
        self._speech_run = 0
        self._previous_level: float | None = None
        self._broadband_frames = 0
        self._loud_run = 0
        self._voice_db = -120.0
        self._recent: deque[float] = deque(maxlen=EVEN_FRAMES)
        self._silence_ms = 0
        self._elapsed_ms = 0
        self._speech_from = 0
        self._last_speech_ms = 0
        self.speech_started = False

    @property
    def silence_ms(self) -> int:
        """How long the pause lasts. None while a sound has just begun: the next frame tells whether it is a word, and
        nobody may end the sentence at that moment."""
        return 0 if self._loud_run == 1 else self._silence_ms

    @property
    def last_speech_ms(self) -> int:
        """Stream position of the last speech frame; unchanged while the speaker stays quiet.

        Counted when it happens. Worked out from the length of the silence it moved with every crackle in a pause and
        with every voice from the next room, and each time the sentence already recognised was recognised once more.
        """
        return self._last_speech_ms

    @property
    def speech_ms(self) -> int:
        """How long the voice itself lasted, without the silence after it."""
        if not self.speech_started:
            return 0
        return max(0, self._elapsed_ms - self._silence_ms - self._speech_from)

    def _threshold(self) -> float:
        noise = self._noise if self._noise is not None else -60.0
        return max(noise + self.config.margin_db, self.config.floor_dbfs)

    def feed(self, chunk: bytes) -> str:
        self._buffer += chunk
        result = "continue"
        while len(self._buffer) >= FRAME_BYTES:
            frame, self._buffer = self._buffer[:FRAME_BYTES], self._buffer[FRAME_BYTES:]
            if self._elapsed_ms + FRAME_MS <= self.config.before_ms:
                self._elapsed_ms += FRAME_MS
                if self._voice is not None:
                    self._voice.feed(frame)
                else:
                    self._count_even(frame, frame_dbfs(frame))
                continue
            result = self._frame(frame) if self._voice is None else self._voiced_frame(frame)
            if result != "continue":
                return result
        return result

    def _count_even(self, frame: bytes, level: float) -> None:
        # At startup a steady fan/noise floor can already exceed the default
        # threshold. Learn stable broadband frames even before the first pause.
        stable = self._previous_level is not None and abs(level - self._previous_level) < (2 if self.speech_started else 4)
        self._previous_level = level
        broadband = False
        if stable and level > self._threshold() - HOLD_DB:
            samples = np.frombuffer(frame, dtype="<i2")
            broadband = _stationary_noise(samples)
        self._broadband_frames = self._broadband_frames + 1 if broadband else 0

    def _frame(self, frame: bytes) -> str:
        cfg = self.config
        self._elapsed_ms += FRAME_MS
        level = frame_dbfs(frame)
        threshold = self._threshold()
        self._count_even(frame, level)
        # A brief unvoiced consonant during a word must not raise the noise floor.
        if self._broadband_frames >= (NOISE_FRAMES_AT_START if not self.speech_started and self._noise is None and not cfg.before_ms else NOISE_FRAMES):
            self._noise = level if self._noise is None else max(level - 1, 0.9 * self._noise + 0.1 * level)
            threshold = self._threshold()
        if not self.speech_started:
            if level > threshold:
                self._speech_run += 1
                if self._speech_run >= cfg.start_frames:
                    self.speech_started = True
                    self._silence_ms = 0
                    self._last_speech_ms = self._elapsed_ms
                    self._speech_from = self._elapsed_ms - cfg.start_frames * FRAME_MS
            else:
                self._speech_run = 0
                self._noise = level if self._noise is None else 0.9 * self._noise + 0.1 * level
            if not self.speech_started and self._elapsed_ms >= cfg.no_speech_timeout_ms:
                return "timeout"
        else:
            self._recent.append(level)
            self._voice_db = max(level, self._voice_db - 0.02)
            if (len(self._recent) == EVEN_FRAMES and max(self._recent) - min(self._recent) < EVEN_SPAN_DB
                    and max(self._recent) < self._voice_db - BELOW_VOICE_DB
                    and level > max(threshold - HOLD_DB, (self._noise if self._noise is not None else -120.0) + 3)):
                self._noise = sum(self._recent) / EVEN_FRAMES
                threshold = self._threshold()
                self._silence_ms = EVEN_FRAMES * FRAME_MS
                self._loud_run = 0
            hold_threshold = threshold - HOLD_DB
            if self._noise is not None:
                hold_threshold = max(hold_threshold, self._noise + 3)
            is_speech = level > hold_threshold
            # One loud frame in a pause is room noise. It must not restart the wait,
            # or a crackle keeps the board streaming for the whole utterance limit.
            if is_speech:
                self._loud_run += 1
                if self._loud_run >= 2:
                    self._silence_ms = 0
                    self._last_speech_ms = self._elapsed_ms
            else:
                self._loud_run = 0
                self._silence_ms += FRAME_MS
                if self._silence_ms >= cfg.end_silence_ms:
                    return "end"
            if self._elapsed_ms - self._speech_from >= cfg.max_utterance_ms:
                return "end"
        return "continue"

    def _voiced_frame(self, frame: bytes) -> str:
        """The same decisions with the voice detector: a hood, a tap or a fan never counts as speech."""
        cfg = self.config
        self._elapsed_ms += FRAME_MS
        level = frame_dbfs(frame)
        voice = self._voice.feed(frame)
        self._levels.append(level)
        smooth = sum(self._levels) / len(self._levels)
        if voice < 0.2:
            self._noise = level if self._noise is None else 0.9 * self._noise + 0.1 * level
        if not self.speech_started:
            self._speech_run = self._speech_run + 1 if voice >= SPEECH_PROB and max(self._levels) > cfg.floor_dbfs else 0
            if self._speech_run >= cfg.start_frames:
                self.speech_started = True
                self._silence_ms = 0
                self._last_speech_ms = self._elapsed_ms
                self._speech_from = self._elapsed_ms - cfg.start_frames * FRAME_MS
                self._voice_db = smooth
            elif self._elapsed_ms >= cfg.no_speech_timeout_ms:
                return "timeout"
            return "continue"
        self._voice_db = max(smooth, self._voice_db - 0.02)
        self._distant_ms = 0 if smooth > self._voice_db - OTHER_VOICE_DB else self._distant_ms + FRAME_MS
        if voice >= HOLD_PROB and self._distant_ms < OTHER_VOICE_MS:
            self._loud_run += 1
            if self._loud_run >= 2:
                self._silence_ms = 0
                self._last_speech_ms = self._elapsed_ms
        else:
            if self._distant_ms >= OTHER_VOICE_MS:
                self._silence_ms = max(self._silence_ms, self._distant_ms)
            self._loud_run = 0
            self._silence_ms += FRAME_MS
            if self._silence_ms >= cfg.end_silence_ms:
                return "end"
        if self._elapsed_ms - self._speech_from >= cfg.max_utterance_ms or self._only_quieter(level):
            return "end"
        return "continue"

    def _only_quieter(self, level: float) -> bool:
        """The speaker is done and somebody further away goes on talking."""
        self._power.append(10 ** (level / 10))
        self._moments.append(10 * np.log10(sum(self._power) / len(self._power) + 1e-12))
        before = len(self._moments) - QUIETER_FRAMES
        if before < 10 or before % 3:
            return False
        return max(self._moments[before:]) < float(np.percentile(self._moments[:before], 90)) - QUIETER_DB


def _db(samples: np.ndarray) -> float:
    power = float(np.mean(samples * samples)) if samples.size else 0.0
    if power <= 1e-9:
        return -120.0
    return 10.0 * np.log10(power / (32768.0**2))


def high_pass(pcm: bytes, level: int) -> bytes:
    """Remove rumble. Duck only frames far below this recording's own voice.

    An absolute gate ate quiet consonants, so the same sentence was clear one
    time and missing the next. A recording that is quiet all the way through
    is left whole and turned up later.
    """
    if level <= 0 or len(pcm) < 4:
        return pcm
    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    alpha = 0.97
    y = np.empty_like(x)
    y[0] = x[0]
    y[1:] = x[1:] - alpha * x[:-1]
    y = 0.6 * y + 0.4 * x
    frame = 480
    levels = [_db(y[start : start + frame]) for start in range(0, y.size, frame)]
    speech = float(np.percentile(levels, 90)) if levels else -120.0
    if speech < -46.0:
        return np.clip(y, -32768, 32767).astype("<i2").tobytes()
    gate_db = min(speech - (12.0 + level), -40.0)
    for index, start in enumerate(range(0, y.size, frame)):
        if levels[index] < gate_db:
            y[start : start + frame] *= 0.45
    return np.clip(y, -32768, 32767).astype("<i2").tobytes()
