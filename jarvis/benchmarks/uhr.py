"""A clock that only runs while somebody works, for time measurements on a busy computer.

Waiting (the sentence being spoken, a pause) is skipped. Work counts with the processor time it took, not with the time
it had to wait for a core that belongs to someone else. Work in a thread runs alongside the event loop as in the house:
it ends its own processor time later. What several cores share (the encoder of Kroko, the voice) is divided by a measured gain.
Every piece of work gets the cores for itself, so the numbers are those of one room on a server with nothing else to do.
"""

from __future__ import annotations

import asyncio
import selectors
import threading
import time

_cpu, _wall = time.thread_time, time.perf_counter
_inside = threading.local()


class _Skipping(selectors.DefaultSelector):
    """Instead of sleeping until the next event, the clock is moved there."""

    loop: "Clock"

    def select(self, timeout=None):
        ready = super().select(0)
        if ready or timeout is None or timeout <= 0:
            return ready
        self.loop.skipped += timeout
        return ready


class Clock(asyncio.SelectorEventLoop):
    def __init__(self, slower: float = 1.0):
        selector = _Skipping()
        selector.loop = self
        self.skipped, self.slower, self._began = 1000.0, slower, _cpu()
        self._owner = threading.get_ident()
        super().__init__(selector)

    def time(self) -> float:
        if threading.get_ident() != self._owner:
            start, began, wall = getattr(_inside, "job", (self.skipped, _cpu(), _wall()))
            # The last part only keeps a wait inside a thread from standing still.
            return start + (_cpu() - began - getattr(_inside, "shared", 0.0)) * self.slower + 0.02 * (_wall() - wall)
        return self.skipped + (_cpu() - self._began) * self.slower

    def run_in_executor(self, executor, func, *args):
        done = self.create_future()
        started, out = self.time(), {}

        def work():
            began = _cpu()
            _inside.job, _inside.shared = (started, began, _wall()), 0.0
            try:
                out["value"] = func(*args)
            except BaseException as exc:  # noqa: BLE001
                out["error"] = exc
            out["took"] = (_cpu() - began - _inside.shared) * self.slower

        thread = threading.Thread(target=work)
        before = _cpu()
        thread.start()
        thread.join()
        self._began += _cpu() - before

        def deliver():
            if done.done():
                return
            if "error" in out:
                done.set_exception(out["error"])
            else:
                done.set_result(out["value"])

        self.call_at(started + out["took"], deliver)
        return done


def shared(func, gain: float):
    """This work is spread over several cores and is `gain` times quicker there than on the one it gets here."""
    def run(*args, **kwargs):
        before = _cpu()
        try:
            return func(*args, **kwargs)
        finally:
            _inside.shared = getattr(_inside, "shared", 0.0) + (_cpu() - before) * (1 - 1 / gain)
    return run


def install(slower: float = 1.0) -> Clock:
    """Before jarvis is imported: some modules take `monotonic` with them."""
    loop = Clock(slower)
    time.monotonic = loop.time
    asyncio.set_event_loop(loop)
    return loop
