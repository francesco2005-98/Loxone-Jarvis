"""A second pair of ears for the sentences Kroko cannot make sense of.

Parakeet (NVIDIA, CC-BY-4.0) is a much larger model. For clear orders it is no better and several times slower, but
people talking across a noisy room it gets wrong far less often. So it only listens when the first try led to nothing,
and only on a server that has the memory and the speed for it.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import numpy as np

from .timing import go_on

log = logging.getLogger(__name__)

NAME = "parakeet"
FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
NEEDS_MB = 2000  # free memory before loading; the model itself takes about 900
LONGEST_S = 1.5  # a slower answer than this helps nobody who waits for the light
_FORGET = 0.7


def free_mb() -> int | None:
    """Memory that is free on this server and within the limit of the container. None where it cannot be told."""
    found = []
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                found.append(int(line.split()[1]) // 1024)
    except (OSError, ValueError):
        pass
    try:
        limit = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if limit != "max":
            found.append((int(limit) - int(Path("/sys/fs/cgroup/memory.current").read_text())) // 2**20)
    except (OSError, ValueError):
        pass
    return min(found) if found else None


class SecondEars:
    def __init__(self, folder: Path, threads: int):
        import sherpa_onnx

        files = [str(folder / name) for name in FILES]
        self._engine = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=files[0], decoder=files[1], joiner=files[2], tokens=files[3], num_threads=threads, model_type="nemo_transducer")
        self._lock = threading.Lock()
        self._pace = 0.0  # seconds of work for a second of sound
        self.listen(np.zeros(16000, dtype=np.float32))  # The first run is slower than all others.
        self._pace = 0.0
        self.listen(np.zeros(32000, dtype=np.float32))

    @classmethod
    def load(cls, folder: Path, threads: int) -> "SecondEars | None":
        if not all((folder / name).exists() for name in FILES):
            return None
        free = free_mb()
        if free is not None and free < NEEDS_MB:
            log.warning("Zweite Spracherkennung bleibt aus: nur %s MB Speicher frei, nötig sind %s", free, NEEDS_MB)
            return None
        ears = cls(folder, threads)
        log.info("Zweite Spracherkennung bereit, %.2f s je Sekunde Ton", ears._pace)
        return ears

    def quick_enough(self, seconds: float) -> bool:
        if self._pace * seconds <= LONGEST_S:
            return True
        self._pace *= 0.97  # The server may only have been busy for a moment, so it gets another chance.
        return False

    def listen(self, audio: np.ndarray) -> str:
        with self._lock:
            go_on()
            started = time.monotonic()
            stream = self._engine.create_stream()
            stream.accept_waveform(16000, audio)
            self._engine.decode_stream(stream)
            pace = (time.monotonic() - started) / max(audio.size / 16000, 0.5)
            self._pace = pace if not self._pace else _FORGET * self._pace + (1 - _FORGET) * pace
            return stream.result.text.strip()
