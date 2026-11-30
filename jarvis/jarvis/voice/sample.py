"""One explicitly requested diagnostic utterance, held only in server memory."""

import asyncio
import time

import numpy as np

from ..audio.wav import Pcm, encode


class DiagnosticSample:
    def __init__(self):
        self.timer = None
        self.clear()

    def clear(self):
        if self.timer:
            self.timer.cancel()
        self.timer = None
        self.area = self.source = self.trace_id = None
        self.audio = None
        self.expires = 0

    def _expire_in(self, seconds):
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(seconds, self.clear)
        self.expires = time.time() + seconds

    def arm(self, area, source):
        self.clear()
        self.area, self.source = area, source
        self._expire_in(60)

    def capture(self, area, source, pcm, trace):
        if (area, source) != (self.area, self.source) or self.audio is not None or not pcm:
            return
        if time.time() >= self.expires:
            self.clear()
            return
        pcm = memoryview(pcm)[:16000 * 2 * 15]
        self.audio = encode(Pcm(np.frombuffer(pcm[:len(pcm)//2*2], dtype="<i2"), 16000))
        self.trace_id = trace.id if trace else None
        self._expire_in(600)

    def status(self):
        if self.expires and time.time() >= self.expires:
            self.clear()
        return {"area": self.area, "source": self.source, "available": self.audio is not None,
                "expires": self.expires, "trace_id": self.trace_id}
