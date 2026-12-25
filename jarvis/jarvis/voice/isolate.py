"""One voice out of several: what is left of an order when the television talks over it.

VoxLock (Arbaz Siddiqui, Apache-2.0) gets a sample of the wanted voice and removes all others. The sample is the start
of the very same recording, right after "Jarvis". Nothing is kept from one sentence to the next.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import numpy as np

from .second import free_mb
from .timing import go_on

log = logging.getLogger(__name__)

NAME = "voxlock"
FILES = ("enroll.onnx", "chunk.onnx")
NEEDS_MB = 1000  # free memory before loading; the model itself takes about 400
LONGEST_S = 1.8  # a slower answer than this is no help any more
_RATE, _HOP, _FRAME, _PAD, _AT_ONCE = 16000, 128, 512, 256, 100
_WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(_FRAME) / _FRAME)).astype(np.float32) ** 2
_GAIN = -0.5  # the network answers upside down and twice as loud
_SAMPLE = 3 * _RATE  # it wants exactly this much of the voice
_OWN_S = 1.5  # what an order offers; repeated until it is long enough


class Isolator:
    def __init__(self, folder: Path, threads: int):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        options.log_severity_level = 4
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._enroll, self._chunk = (
            onnxruntime.InferenceSession(str(folder / name), options, providers=["CPUExecutionProvider"]) for name in FILES)
        self._lock = threading.Lock()
        self._pace = 0.0
        still = np.zeros(2 * _RATE, dtype=np.float32)
        self.only(still)  # The first run is slower than all others.
        self._pace = 0.0
        self.only(still)

    @classmethod
    def load(cls, folder: Path, threads: int) -> "Isolator | None":
        if not all((folder / name).exists() for name in FILES):
            return None
        free = free_mb()
        if free is not None and free < NEEDS_MB:
            log.warning("Stimmentrennung bleibt aus: nur %s MB Speicher frei, nötig sind %s", free, NEEDS_MB)
            return None
        isolator = cls(folder, threads)
        log.info("Stimmentrennung bereit, %.2f s je Sekunde Ton", isolator._pace)
        return isolator

    def quick_enough(self, seconds: float) -> bool:
        if self._pace * seconds <= LONGEST_S:
            return True
        self._pace *= 0.97  # The server may only have been busy for a moment, so it gets another chance.
        return False

    def only(self, audio: np.ndarray) -> np.ndarray:
        """The same recording with nothing but the voice it starts with, lifted to a good level."""
        with self._lock:
            go_on()
            started = time.monotonic()
            audio = audio.astype(np.float32)
            magnitude, context = self._enroll.run(None, {"enroll": own_voice(audio)[None]})
            h = c = np.zeros((6, 32, 256), dtype=np.float32)
            padded = np.pad(audio, _PAD, mode="reflect")
            count = 1 + (padded.size - _FRAME) // _HOP
            out, weight = np.zeros_like(padded), np.zeros_like(padded)
            for first in range(0, count, _AT_ONCE):
                last = min(count, first + _AT_ONCE)
                frames, h, c = self._chunk.run(None, {
                    "wav": padded[None, first * _HOP : (last - 1) * _HOP + _FRAME],
                    "enroll_mag": magnitude, "context": context, "h": h, "c": c})
                for n in range(last - first):
                    at = (first + n) * _HOP
                    out[at : at + _FRAME] += frames[0, n]
                    weight[at : at + _FRAME] += _WINDOW
            voice = (_GAIN * out / np.maximum(weight, 1e-6))[_PAD : _PAD + audio.size]
            pace = (time.monotonic() - started) / max(audio.size / _RATE, 0.5)
            self._pace = pace if not self._pace else 0.7 * self._pace + 0.3 * pace
        peak = float(np.max(np.abs(voice))) if voice.size else 0.0
        return voice * (0.5 / peak) if peak > 1e-3 else voice


def own_voice(audio: np.ndarray) -> np.ndarray:
    """Three seconds of the voice that starts right after "Jarvis"."""
    loud = np.flatnonzero(np.abs(audio) > 0.3 * float(np.max(np.abs(audio), initial=0.0)))
    start = max(0, int(loud[0]) - 800) if loud.size else 0
    piece = audio[start : start + int(_OWN_S * _RATE)]
    if piece.size < 1600:
        piece = audio
    return np.resize(piece, _SAMPLE).astype(np.float32)
