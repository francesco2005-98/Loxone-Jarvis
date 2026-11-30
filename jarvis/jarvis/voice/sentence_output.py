"""One ordered playback queue for a single voice turn."""
import asyncio
import logging
import re
from contextvars import ContextVar

current_output = ContextVar("current_sentence_output", default=None)
_BOUNDARY = re.compile(r'[.!?]+[”»"’)]*(?=\s)')
_ABBREVIATION = re.compile(r'(?:\b(?:Dr|Prof|Nr|ca|bzw|Mr|Mrs|z|B|d|h|u|a)|\b\d+)\.$', re.I)


def split_sentences(buffer):
    start = 0
    ready = []
    for match in _BOUNDARY.finditer(buffer):
        sentence = buffer[start:match.end()].strip()
        if not _ABBREVIATION.search(sentence):
            ready.append(sentence)
            start = match.end()
    return ready, buffer[start:].lstrip()


class SentenceOutput:
    def __init__(self, play, current, prepare=None):
        self.prepare = prepare
        self.started_count = 0
        self.prepared_count = 0
        self.play = play
        self.current = current
        self.queue = asyncio.Queue()
        self.worker = None
        self.reader = None
        self.sentences = []
        self.heard = True

    async def receive(self, coroutine):
        self.reader = asyncio.create_task(coroutine)
        try:
            return await self.reader
        finally:
            self.reader = None

    def interrupt(self):
        if self.reader is not None:
            self.reader.cancel()

    def covers(self, reply):
        return bool(self.sentences) and " ".join(" ".join(self.sentences).split()) == " ".join(reply.split())

    def interrupted_reply(self, lang):
        self.put("Die Antwort wurde unterbrochen." if lang == "de" else "The answer was interrupted.")
        return " ".join(self.sentences)

    def offer_hold(self, callback):
        if callback and not self.sentences and self.current():
            self._enqueue(callback)

    def check(self):
        if not self.current():
            raise asyncio.CancelledError

    def put(self, sentence):
        self.check()
        sentence = re.sub(r"\[still\]", "", sentence, flags=re.I).strip()
        if not sentence:
            return
        self.sentences.append(sentence)
        self._enqueue(sentence)
        self._prepare_next()

    def _prepare_next(self):
        # Warm at most one waiting sentence while the preceding one plays.
        index = self.started_count
        if self.prepare and self.current() and 0 < index < len(self.sentences) and self.prepared_count <= index:
            self.prepare(self.sentences[index])
            self.prepared_count = index + 1

    def _enqueue(self, item):
        self.queue.put_nowait(item)
        if self.worker is None:
            self.worker = asyncio.create_task(self._play())

    async def _play(self):
        while (sentence := await self.queue.get()) is not None:
            self.check()
            if callable(sentence):
                try:
                    await sentence()
                except Exception:
                    logging.getLogger(__name__).debug("hold line failed", exc_info=True)
                continue
            self.started_count += 1
            asyncio.get_running_loop().call_soon(self._prepare_next)
            heard = await self.play(sentence)
            self.heard = self.heard and heard

    async def __aenter__(self):
        self.token = current_output.set(self)
        return self

    async def __aexit__(self, kind, exc, tb):
        current_output.reset(self.token)
        if self.worker is not None:
            if kind is not None or not self.current():
                self.worker.cancel()
            else:
                self.queue.put_nowait(None)
            try:
                await self.worker
            except asyncio.CancelledError:
                if kind is None:
                    raise
