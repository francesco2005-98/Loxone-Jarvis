"""One ordered playback queue for a single voice turn."""
import asyncio
import logging
import re
from collections import deque
from contextvars import ContextVar

# Sentences in one announcement at most. A story of two minutes as a single file would be a long wait to voice and upload.
MAX_PIECE = 7
current_output = ContextVar("current_sentence_output", default=None)
_BOUNDARY = re.compile(r'[.!?]+[”»"’)]*(?=\s)')
_ABBREVIATION = re.compile(r'(?:\b(?:Dr|Prof|Nr|ca|bzw|Mr|Mrs|z|B|d|h|u|a)|\b\d+)\.$', re.I)
# These stand at the end of a sentence as well ("Das war Ludwig XIV."), so the next word decides.
_PERHAPS = re.compile(r"\b(?:X{0,3}(?:IX|IV|V?I{1,3}|V|X)|St|Hr|Hrn|Fr|[Ii]nkl|[Ee]xkl|Mio|Mrd|Chr|[nv])\.$")
_NEXT_WORD = re.compile(r"[\s\"'„“»«(]*(\w+)(?=\W)")
_OPENERS = frozenset("""
    aber allerdings als also am an auch auf aus außerdem bei bis da dabei dafür daher damit danach dann daraus darum das
    davor dazu den denn der deshalb die dies diese dieser dieses doch dort ein eine einer eines er es für gestern haben
    hat heute hier ich ihr ihre im in ist jetzt kann man mit möchten morgen nach noch nun nur ob obwohl schon sein seine
    seit seitdem sie sind sir so soll später trotzdem um und vom von vor war waren wann warum was weil wenn wer wie wir
    wo wurde zu zuerst zuletzt zum zur zuvor zwar
""".split())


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


def _goes_on(sentence, following):
    """Whether the full stop belongs to an abbreviation or a number; None while the word that tells is not there yet."""
    if _ABBREVIATION.search(sentence):
        return True
    if not _PERHAPS.search(sentence):
        return False
    word = _NEXT_WORD.match(following)
    if word is None:
        return None
    return word[1][0].islower() or word[1].casefold() not in _OPENERS


def split_sentences(buffer):
    start = 0
    ready = []
    for match in _BOUNDARY.finditer(buffer):
        sentence = buffer[start:match.end()].strip()
        goes_on = _goes_on(sentence, buffer[match.end():])
        if goes_on is None:
            break
        if not goes_on:
            ready.append(sentence)
            start = match.end()
    return ready, buffer[start:].lstrip()


class SentenceOutput:
    """Plays the sentences of one answer in order while the model is still writing.

    With merge, sentences that are waiting when the speaker is free are played together as one piece. The
    Audioserver needs that: every piece is an announcement of its own, with a lead-in, a fade of the music and a
    start delay, so three sentences played one by one sound like three separate announcements. gather waits that
    long for the rest of a short answer before the first piece starts. ahead is told the next piece while the
    current one plays, so it can be uploaded before it is needed.
    """

    def __init__(self, play, current, prepare=None, *, merge=False, gather=0.0, ahead=None):
        self.prepare = prepare
        self.started_count = 0
        self.play = play
        self.current = current
        self.merge = merge
        self.gather = gather
        self.ahead = ahead
        self._items = deque()
        self._ready = asyncio.Event()
        # Set while no model stream is being read: the answer is complete as far as it goes.
        self._read = asyncio.Event()
        self._read.set()
        self._busy = False
        self._announced = None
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
        self._read.clear()
        try:
            return await self.reader
        finally:
            self.reader = None
            self._read.set()
            self._look_ahead()

    def interrupt(self):
        if self.reader is not None:
            self.reader.cancel()

    def pending(self):
        """More is coming: sentences wait, or the model is still writing."""
        return any(isinstance(item, str) for item in self._items) or not self._read.is_set()

    def covers(self, reply):
        return bool(self.sentences) and not self.remainder(reply)

    def remainder(self, reply):
        """The part of the reply that has not been spoken yet: all of it, a tail such as an offer, or nothing.

        A sentence that was streamed, or left out because the answer reached its limit, is never spoken again.
        """
        if not self.sentences or not reply:
            return reply
        if _key(reply) == _key(" ".join(self.sentences)):
            # Compared as a whole first: "Es sind 21. Die Antwort wurde unterbrochen." is not split after the number.
            return ""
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
        if self.prepare and self.current():
            # The voice for every waiting sentence is made while the one before it plays.
            self.prepare(sentence)
        if self.limit and len(self.sentences) >= self.limit:
            self._look_ahead()

    def _waiting_text(self):
        """The piece the worker will play next, if it is all words."""
        words = []
        for item in self._items:
            if not isinstance(item, str) or len(words) >= MAX_PIECE:
                break
            words.append(item)
        return " ".join(words)

    def _look_ahead(self):
        if not (self.merge and self.ahead and self._busy and self.current()):
            return
        if not self._read.is_set() and not (self.limit and len(self.sentences) >= self.limit):
            # The model is still writing: the next piece may still grow.
            return
        text = self._waiting_text()
        if text and text != self._announced:
            self._announced = text
            try:
                self.ahead(text)
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).debug("look-ahead failed", exc_info=True)

    def _enqueue(self, item):
        self._items.append(item)
        self._ready.set()
        if self.worker is None:
            self.worker = asyncio.create_task(self._play())

    async def _next(self):
        while not self._items:
            self._ready.clear()
            await self._ready.wait()
        return self._items.popleft()

    async def _play(self):
        while (item := await self._next()) is not None:
            self.check()
            if callable(item):
                try:
                    await item()
                except Exception:
                    logging.getLogger(__name__).debug("hold line failed", exc_info=True)
                continue
            if self.merge:
                if not self.started_count and self.gather and not self._read.is_set():
                    # A short answer usually arrives whole a moment later. One piece then beats two.
                    try:
                        await asyncio.wait_for(self._read.wait(), self.gather)
                    except asyncio.TimeoutError:
                        pass
                    self.check()
                pieces = [item]
                while self._items and isinstance(self._items[0], str) and len(pieces) < MAX_PIECE:
                    pieces.append(self._items.popleft())
                item = " ".join(pieces)
            self.started_count += 1
            self._busy = True
            self._announced = None
            if not self._read.is_set() or self._items:
                asyncio.get_running_loop().call_soon(self._look_ahead)
            try:
                heard = await self.play(item)
            finally:
                self._busy = False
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
                self._items.append(None)
                self._ready.set()
            try:
                await self.worker
            except asyncio.CancelledError:
                if kind is None:
                    raise
