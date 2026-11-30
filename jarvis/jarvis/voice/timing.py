"""Monotonic timing of one voice turn, including the actual WebSocket write."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic


@dataclass
class SwitchTiming:
    transcript: float
    speech_end: float | None = None
    first_send: float | None = None
    last_ack: float | None = None
    writes: int = 0
    acknowledgements: int = 0

    def measurements(self) -> dict:
        if self.first_send is None:
            return {}
        data = {"dispatch_ms": (self.first_send - self.transcript) * 1000, "writes": self.writes,
                "acknowledgements": self.acknowledgements}
        if self.speech_end is not None:
            data["speech_to_send_ms"] = (self.first_send - self.speech_end) * 1000
        if self.last_ack is not None:
            data["ack_ms"] = (self.last_ack - self.first_send) * 1000
        return data


output_started: ContextVar[dict | None] = ContextVar("output_started", default=None)


active_switch: ContextVar[SwitchTiming | None] = ContextVar("active_switch", default=None)


@contextmanager
def measure_switch(transcript: float | None = None, speech_end: float | None = None):
    trace = SwitchTiming(monotonic() if transcript is None else transcript, speech_end)
    token = active_switch.set(trace)
    try:
        yield trace
    finally:
        active_switch.reset(token)
