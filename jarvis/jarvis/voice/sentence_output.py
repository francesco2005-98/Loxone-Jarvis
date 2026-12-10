"""One ordered playback queue for a single voice turn."""
import asyncio
import logging
import re
from contextvars import ContextVar

current_output = ContextVar("current_sentence_output", default=None)
_BOUNDARY = re.compile(r'[.!?]+[”»"’)]*(?=\s)')
_ABBREVIATION = re.compile(r'(?:\b(?:Dr|Prof|Nr|ca|bzw|Mr|Mrs|z|B|d|h|u|a)|\b\d+)\.$', re.I)


_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]*\)")
_URL = re.compile(r"(?:https?://|www\.)\S+")
_LIST = re.compile(r"(?m)^\s*(?:[-*•–]|\d{1,2}[.)])\s+")
_HEADING = re.compile(r"(?m)^\s*#{1,6}\s*")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")


def _key(sentence: str) -> str:
    """A sentence compared by its words only."""
    return " ".join(re.sub(r"[^\w]+", " ", sentence.casefold()).split())


def speakable(text: str) -> str:
    """Only what can be said aloud: no Markdown, lists, links or emojis, one line."""
    if not text:
        return text
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _HEADING.sub("", text)
    text = _LIST.sub("", text)
    text = re.sub(r"`{1,3}|\*{1,3}|_{2,}", "", text)
    text = _EMOJI.sub("", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # A list item without a full stop would run into the next one when read out.
    text = " ".join(line if line[-1] in ".!?:;," else line + "." for line in lines)
    return re.sub(r"\s+([.,!?;:])", r"\1", re.sub(r"\s{2,}", " ", text)).strip()


def first_sentences(text: str, limit: int | None) -> str:
    """The first sentences of an answer; the rest is dropped, never cut in the middle."""
    if not limit or not text:
        return text
    ready, rest = split_sentences(text.strip() + " ")
    if len(ready) <= limit:
        return text.strip()
    return " ".join(ready[:limit])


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
        # Sentences the limit left out. They belong to the answer but are never spoken.
        self.dropped = []
        self.heard = True
        # Most sentences spoken for one answer; None for an explanation the speaker asked for.
        self.limit = None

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
        return bool(self.sentences) and not self.remainder(reply)

    def remainder(self, reply):
        """The part of the reply that has not been spoken yet: all of it, a tail such as an offer, or nothing.

        A sentence that was streamed, or left out because the answer reached its limit, is never spoken again.
        """
        if not self.sentences or not reply:
            return reply
        known = {_key(s) for s in (*self.sentences, *self.dropped)}
        parts, rest = split_sentences(reply.strip() + " ")
        if rest.strip():
            parts.append(rest.strip())
        return " ".join(part for part in parts if _key(part) not in known)

    def interrupted_reply(self, lang):
        self.put("Die Antwort wurde unterbrochen." if lang == "de" else "The answer was interrupted.", force=True)
        return " ".join(self.sentences)

    def offer_hold(self, callback):
        if callback and not self.sentences and self.current():
            self._enqueue(callback)

    def check(self):
        if not self.current():
            raise asyncio.CancelledError

    def put(self, sentence, force=False):
        self.check()
        sentence = speakable(re.sub(r"\[still\]", "", sentence, flags=re.I)).strip()
        if not sentence:
            return
        if self.limit and len(self.sentences) >= self.limit and not force:
            self.dropped.append(sentence)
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
