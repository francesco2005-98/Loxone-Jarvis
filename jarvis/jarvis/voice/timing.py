"""Monotonic timing of one voice turn, including the actual WebSocket write."""

import asyncio
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event
from time import monotonic, time
from uuid import uuid4


@dataclass
class SwitchTiming:
    transcript: float
    speech_end: float | None = None
    first_send: float | None = None
    last_ack: float | None = None
    last_write: float | None = None
    station: str = ""
    writes: int = 0
    acknowledgements: int = 0
    # The slowest single command from write to acknowledgement. Between two commands of one sentence the
    # model may have been thinking; that time is not the Miniserver's.
    slowest_ack: float | None = None

    def measurements(self) -> dict:
        if self.first_send is None:
            return {}
        data = {"dispatch_ms": (self.first_send - self.transcript) * 1000, "writes": self.writes,
                "acknowledgements": self.acknowledgements}
        if self.speech_end is not None:
            data["speech_to_send_ms"] = (self.first_send - self.speech_end) * 1000
        if self.slowest_ack is not None:
            data["ack_ms"] = self.slowest_ack * 1000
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


@dataclass
class VoiceTrace:
    source: str
    room: str | None
    station: str
    id: str = field(default_factory=lambda: uuid4().hex)
    started: float = field(default_factory=monotonic)
    timestamp: float = field(default_factory=time)
    stages: deque = field(default_factory=lambda: deque(maxlen=256))

    activation_id: str | None = None
    revision: int = 0
    saved: int = 0

    def mark(self, stage, detail="", *, moment=None):
        self.revision += 1
        self.stages.append({"stage": stage, "ms": round(((monotonic() if moment is None else moment) - self.started) * 1000, 3), "detail": detail})

    def public(self):
        return {"id": self.id, "activation_id": self.activation_id or self.id, "source": self.source, "area": self.room, "station": self.station,
                "time": self.timestamp, "stages": list(self.stages)}


voice_trace: ContextVar[VoiceTrace | None] = ContextVar("voice_trace", default=None)
# What one sentence cost at Gemini, collected for the Logs page. None outside a voice turn.
turn_stats: ContextVar[dict | None] = ContextVar("turn_stats", default=None)


def mark(stage, detail=""):
    trace = voice_trace.get()
    if trace is not None:
        trace.mark(stage, detail)


_given_up: ContextVar[Event | None] = ContextVar("given_up", default=None)


class GivenUp(Exception):
    """Nobody waits for this recognition any more: the speaker went on."""


@contextmanager
def until_given_up() -> Iterator[None]:
    """Cancelling a task does not stop the thread that works for it. What runs in here learns of it at the next go_on()."""
    given_up = Event()
    token = _given_up.set(given_up)
    try:
        yield
    except asyncio.CancelledError:
        given_up.set()
        raise
    finally:
        _given_up.reset(token)


def go_on() -> None:
    """Called in a thread once it is its turn at a model. Abandoned work waiting there held up the whole sentence."""
    given_up = _given_up.get()
    if given_up is not None and given_up.is_set():
        raise GivenUp
