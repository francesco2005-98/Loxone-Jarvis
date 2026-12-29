"""A question goes to Gemini while the speaker's pause is still running.

Until now the request left when the pause was over and the second look at the words was done, though the words were there
long before. Here it leaves at once, and what comes back is only collected: nothing is spoken and nothing is switched.
The real turn takes it over if it asks the same thing, and otherwise it is dropped.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, AsyncIterator, Callable

log = logging.getLogger(__name__)

KEEP_S = 6.0  # Nobody came for it: the sentence went on, or the house answered it itself.


def same_words(text: str) -> str:
    """Two recognisers write "Eiffelturm" and "Eiffelturm?". That is one question."""
    return " ".join(re.findall(r"\w+", text.casefold()))


class EarlyAnswer:
    def __init__(self, key: tuple, model: str, open_stream: Callable[[], Any], seen: Callable[[Any], None] | None = None):
        self.key, self.model = key, model
        self._open, self._seen = open_stream, seen
        self._chunks: list = []
        self._more = asyncio.Event()
        self._over = False
        self._error: BaseException | None = None
        self.taken = False
        self._task = asyncio.create_task(self._collect())
        self._timer = asyncio.get_running_loop().call_later(KEEP_S, self._forget)

    async def _collect(self) -> None:
        stream = None
        try:
            stream = await self._open()
            async for chunk in stream:
                self._chunks.append(chunk)
                self._more.set()
                if self._seen is not None and not self.taken:
                    try:
                        self._seen(chunk)
                    except Exception:  # noqa: BLE001 - Only a head start for the voice.
                        self._seen = None
                        log.debug("voice not prepared early", exc_info=True)
        except asyncio.CancelledError:
            self._error = self._error or ConnectionError("dropped")
            raise
        except Exception as exc:  # noqa: BLE001 - Raised where the answer is read.
            self._error = exc
        finally:
            self._over = True
            self._more.set()
            if stream is not None and hasattr(stream, "aclose"):
                await stream.aclose()

    def _forget(self) -> None:
        if not self.taken:
            self.drop()

    def drop(self) -> None:
        self._timer.cancel()
        self._task.cancel()

    async def replay(self) -> AsyncIterator[Any]:
        """Everything that came so far at once, then the rest as it comes. Ends the request when the reader leaves."""
        self.taken = True
        self._timer.cancel()
        at = 0
        try:
            while True:
                while at < len(self._chunks):
                    at += 1
                    yield self._chunks[at - 1]
                if self._over:
                    if self._error is not None:
                        raise self._error
                    return
                self._more.clear()
                await self._more.wait()
        finally:
            self._task.cancel()
