"""Locate an addressed wake word at the start of a 16 kHz browser segment."""
from pathlib import Path
from threading import Lock


class AcousticWake:
    def __init__(self, path: Path):
        self.available = path.is_file()
        if self.available:
            from pymicro_wakeword.microwakeword import MicroWakeWord, MicroWakeWordFeatures

            self._model = MicroWakeWord.from_config(str(path))
            self._features = MicroWakeWordFeatures()
            self._lock = Lock()

    def locate(self, pcm: bytes) -> int | None:
        """Byte offset where command decoding can start, with a small overlap."""
        padding_ms = 500
        with self._lock:
            self._model.reset()
            self._features.reset()
            prefix = bytes(padding_ms * 32) + pcm[:1800 * 32]
            for i, frame in enumerate(self._features.process_streaming(prefix)):
                if self._model.process_streaming(frame):
                    return max(0, i * 10 - padding_ms - 130) * 32
        return None
