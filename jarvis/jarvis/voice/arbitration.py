"""One listening decision per Bereich.

Several boards in the same Bereich may wake on the same sentence. Jarvis
collects for ARBITRATION_WINDOW seconds, keeps the board where the voice
stands out most from the noise and rejects the rest. Different Bereiche never block each other, unless
their boards carry the same sentence through an open door (class Earshot).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from ..brain.block_voice import RoomAction

import numpy as np

ARBITRATION_WINDOW = 0.4
FOLLOWUP_SECONDS = 8.0


class Phase(str, Enum):
    IDLE = "idle"
    COLLECTING = "collecting"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    FOLLOWUP = "followup"


def rms(chunk: bytes) -> float:
    if len(chunk) < 2:
        return 0.0
    samples = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype="<i2").astype(np.float32)
    return float(np.sqrt(np.mean(samples * samples)))


STEP = 256  # samples, 16 ms: short enough to see the gaps between syllables
MIN_STEPS = 6
HISS = 100.0  # power of a microphone's own noise, so that a silent one gains nothing
ALIKE_DB = 1.0


@dataclass
class Candidate:
    mic_id: str
    started: float
    energy: float = 0.0
    frames: int = 0
    chunks: list[bytes] = field(default_factory=list)

    def feed(self, chunk: bytes) -> None:
        self.chunks.append(chunk)
        self.energy += rms(chunk)
        self.frames += 1

    @property
    def level(self) -> float:
        return self.energy / self.frames if self.frames else 0.0

    def clearness(self) -> float:
        """How far the voice stands out from the noise at this board, in dB. Loudness alone chose the board beside a fan or
        television, and the more sensitive one."""
        sound = b"".join(self.chunks)
        samples = np.frombuffer(sound[: len(sound) // 2 * 2], dtype="<i2").astype(np.float32)
        power = np.mean(samples[: len(samples) // STEP * STEP].reshape(-1, STEP) ** 2, axis=1)
        power = power[power > 0]  # A microphone that is not running yet sends zeros, that is no quiet room.
        if len(power) < MIN_STEPS:
            return 0.0
        low, high = np.percentile(10 * np.log10(power + HISS), (10, 90))
        return float(high - low)


FRAME = 512  # samples, 32 ms
_WINDOW = np.hanning(FRAME)
_BANDS = [(2, 8), (8, 16), (16, 32), (32, 64), (64, 120)]  # 60 Hz to 3.7 kHz
_FLOOR = 20_000.0  # keeps the hiss of a quiet microphone out of the comparison
# Boards that woke further apart than this did not hear the same "Jarvis".
SAME_CALL_S = 0.7
MIN_FRAMES = 20
MIN_SHARED = 8  # frames two boards of one room have in common before one of them is sent away
MAX_SHIFT = 4  # frames, for packets that were late
SAME_SOUND = 0.72
SAME_ROOM = 0.5  # two boards of one room hear the same voice anyway, this only sorts out noise


class Earshot:
    """What one board heard, as the course of its loudness in five bands. Enough to tell whether two boards in different
    rooms carry the same voice, and at which of them it is louder. No sound is kept."""

    def __init__(self):
        self._rest = b""
        self._bands: list[np.ndarray] = []
        self._power: list[float] = []
        self._received = 0
        self.begin = float("inf")  # when the first sample was spoken: the best of all packets, late ones say later

    def feed(self, data: bytes, now: float) -> None:
        self._received += len(data)
        self.begin = min(self.begin, now - self._received / 32000)
        self._rest += data
        size = FRAME * 2
        while len(self._rest) >= size:
            frame = np.frombuffer(self._rest[:size], dtype="<i2").astype(np.float32)
            self._rest = self._rest[size:]
            power = np.abs(np.fft.rfft(frame * _WINDOW)) ** 2
            self._bands.append(np.log([power[a:b].mean() + _FLOOR for a, b in _BANDS]))
            self._power.append(float(np.mean(frame * frame)))

    @property
    def end(self) -> float:
        return self.begin + len(self._power) * FRAME / 16000

    def _span(self, start: float, end: float) -> np.ndarray:
        first, last = (round((at - self.begin) / (FRAME / 16000)) for at in (start, end))
        return np.array(self._power[max(0, first) : max(0, last)])

    def level(self, start: float = 0.0, end: float = float("inf")) -> float:
        """The voice without the noise of the room: a television next door may be louder than the speaker here.
        Not Candidate.clearness: the question is where the speaker stands, not who hears best. With a fan beside the
        speaker the quiet room next door hears more clearly and would switch its own light."""
        power = self._span(max(start, self.begin), min(end, self.end))
        low, high = np.percentile(power, (10, 90)) if len(power) else (0.0, 0.0)
        return float(np.sqrt(max(0.0, high - low)))

    def louder(self, other: "Earshot") -> float:
        """How many times louder the same voice is at another board of this room, at least 1. From the part both heard,
        which is short: the board that was not chosen stops after the decision. Only what rises and falls together
        counts, so a fan at the other board adds nothing."""
        if not self._power or not other._power:
            return 1.0
        start, end = max(self.begin, other.begin), min(self.end, other.end)
        best, gain = SAME_ROOM, 1.0
        for move in range(-MAX_SHIFT, MAX_SHIFT + 1):
            late = move * FRAME / 16000
            mine, theirs = self._span(start, end), other._span(start + late, end + late)
            n = min(len(mine), len(theirs))
            if n < MIN_SHARED:
                continue
            mine, theirs = mine[:n] - mine[:n].mean(), theirs[:n] - theirs[:n].mean()
            both, alone = float((mine * theirs).sum()), float((mine * mine).sum())
            alike = both / np.sqrt(alone * float((theirs * theirs).sum()) + 1e-9)
            if alike > best:
                best, gain = alike, float(np.sqrt(both / alone))
        return max(1.0, gain)

    def likeness(self, other: "Earshot") -> float:
        if not self._power or not other._power:
            return 0.0  # A board that has not sent anything yet.
        shift = round((other.begin - self.begin) / (FRAME / 16000))
        mine, theirs = np.array(self._bands), np.array(other._bands)
        best = 0.0
        for move in range(shift - MAX_SHIFT, shift + MAX_SHIFT + 1):
            a, b = (mine[move:], theirs) if move >= 0 else (mine, theirs[-move:])
            n = min(len(a), len(b))
            if n < MIN_FRAMES:
                continue
            a, b = a[:n] - a[:n].mean(0), b[:n] - b[:n].mean(0)
            best = max(best, float((a * b).sum() / np.sqrt((a * a).sum() * (b * b).sum() + 1e-9)))
        return best

    def same_voice(self, other: "Earshot") -> bool:
        return self.likeness(other) >= SAME_SOUND


class Offer(str, Enum):
    ACCEPT = "accept"
    REJECT = "reject"
    FOLLOWUP = "followup"


@dataclass
class AreaSession:
    area_id: str
    clock: Callable[[], float] = time.monotonic
    phase: Phase = Phase.IDLE
    candidates: dict[str, Candidate] = field(default_factory=dict)
    winner: str | None = None
    window_started: float = 0.0
    followup_until: float = 0.0
    followup_mic: str | None = None
    history: list = field(default_factory=list)
    pending: object | None = None
    suggestion: object | None = None
    affair: object | None = None
    last_spoken: str = ""
    last_playback: str = ""
    last_sources: list = field(default_factory=list)
    activation_id: str | None = None
    awaiting_command: bool = False
    # Sentences in a row that were not understood and said so. A running television must not keep him apologising.
    missed: int = 0
    # A board reported the wake word, but the sentence is neither a question nor an order: perhaps the television said it.
    doubtful: bool = False
    woke_at: float = 0.0
    context_until: float = 0.0
    last_room: str | None = None
    last_command: str = ""
    last_block: RoomAction | None = None
    room_speaker: str | None = None
    # Kennungen of the devices the last sentence switched, for "wieder aus" or "noch etwas heller".
    last_targets: list = field(default_factory=list)
    targets_speaker: str | None = None
    # What the last sentence changed, for "mach das rückgängig". Outlives the conversation (see undo.py).
    undo: object | None = None
    # The last order with its parts, for "nein, in der Küche" and "und im Flur auch" (see brain/dialog.py). Expires by itself.
    last_order: object | None = None
    # What the last sentence was about, for one that leaves it out (see brain/followon.py).
    topic: object | None = None
    in_plain_words: bool = False  # a sentence put another way is on its way through (brain/blocks.py)
    # How the last sentence was routed (local or Gemini, why, which intent): for the Logs page.
    route: dict = field(default_factory=dict)

    def woke(self) -> None:
        """Someone said "Jarvis": the conversation starts (again) now."""
        now = self.clock()
        if self.context_until and now >= self.context_until:
            self.reset()
        self.context_until = 0.0
        self.awaiting_command = False
        self.missed = 0
        self.woke_at = now

    def expects_reply(self) -> bool:
        return self.last_playback == "gehört" and (
            self.pending is not None
            or (self.affair is not None and not self.affair.executed)
            or self.last_spoken.rstrip().endswith("?")
        )

    def keep_talking(self, limit: float) -> bool:
        """Follow-ups without the wake word: while a question is open or within limit seconds of the last "Jarvis"."""
        return self.pending is not None or self.clock() - self.woke_at < limit

    def offer(self, mic_id: str, wake_word: bool) -> Offer:
        """A board in this Bereich wants to start a run."""
        now = self.clock()
        if self.phase == Phase.IDLE:
            if not wake_word:
                return Offer.REJECT
            self.woke()
            self.phase = Phase.COLLECTING
            self.window_started = now
            self.candidates = {mic_id: Candidate(mic_id, now)}
            self.winner = None
            return Offer.ACCEPT
        if self.phase == Phase.COLLECTING and wake_word:
            if mic_id not in self.candidates and now - self.window_started <= ARBITRATION_WINDOW:
                self.candidates[mic_id] = Candidate(mic_id, now)
                return Offer.ACCEPT
            return Offer.REJECT
        if self.phase == Phase.FOLLOWUP and not wake_word and mic_id == self.followup_mic:
            if now <= self.followup_until:
                self.phase = Phase.LISTENING
                self.winner = mic_id
                self.candidates = {mic_id: Candidate(mic_id, now)}
                return Offer.FOLLOWUP
            return Offer.REJECT
        if self.phase == Phase.FOLLOWUP and wake_word:
            # A fresh wake word inside the window starts a normal run.
            self.woke()
            self.phase = Phase.COLLECTING
            self.window_started = now
            self.candidates = {mic_id: Candidate(mic_id, now)}
            self.winner = None
            return Offer.ACCEPT
        return Offer.REJECT

    def feed(self, mic_id: str, chunk: bytes) -> None:
        candidate = self.candidates.get(mic_id)
        if candidate is not None:
            candidate.feed(chunk)

    def window_elapsed(self) -> bool:
        return self.phase == Phase.COLLECTING and self.clock() - self.window_started >= ARBITRATION_WINDOW

    def decide(self) -> tuple[str | None, list[str]]:
        """Pick the clearest board. Returns (winner, losers)."""
        if self.phase != Phase.COLLECTING or not self.candidates:
            return None, []
        clear = {c.mic_id: c.clearness() for c in self.candidates.values()} if len(self.candidates) > 1 else {}
        best = max(clear.values(), default=0.0)
        ranked = sorted(
            self.candidates.values(),
            key=lambda c: (clear.get(c.mic_id, 0.0) >= best - ALIKE_DB, c.level, -c.started),
            reverse=True,
        )
        winner = ranked[0]
        self.winner = winner.mic_id
        self.phase = Phase.LISTENING
        losers = [c.mic_id for c in ranked[1:]]
        self.candidates = {winner.mic_id: winner}
        return winner.mic_id, losers

    def drop(self, mic_id: str) -> None:
        """A board stopped on its own before the decision."""
        self.candidates.pop(mic_id, None)
        if self.phase == Phase.COLLECTING and not self.candidates:
            self.reset()

    def buffered_audio(self) -> bytes:
        if self.winner and self.winner in self.candidates:
            return b"".join(self.candidates[self.winner].chunks)
        return b""

    def start_thinking(self) -> None:
        self.phase = Phase.THINKING

    def start_speaking(self) -> None:
        self.phase = Phase.SPEAKING

    def open_followup(self, mic_id: str | None, seconds: float = FOLLOWUP_SECONDS) -> None:
        if mic_id is None or seconds <= 0:
            self.reset()
            return
        self.phase = Phase.FOLLOWUP
        self.followup_mic = mic_id
        self.followup_until = self.clock() + seconds

    def followup_expired(self) -> bool:
        return self.phase == Phase.FOLLOWUP and self.clock() > self.followup_until

    def interrupt(self) -> None:
        """Cut off while speaking: the conversation goes on, the rest of the answer does not."""
        if self.suggestion is not None and hasattr(self.suggestion, "cancel"):
            self.suggestion.cancel()
        self.suggestion = None
        self.pending = None
        self.phase = Phase.IDLE
        self.candidates = {}
        self.winner = None
        self.followup_mic = None
        self.followup_until = 0.0

    def release(self) -> None:
        """The board that was listening gives way to another one. Dialogue and an open question stay."""
        self.phase = Phase.IDLE
        self.candidates = {}
        self.winner = None
        self.followup_mic = None
        self.followup_until = 0.0

    def wait_for_name(self, limit: float) -> None:
        """Keep recent dialogue for a named follow-up. Discard every pending action."""
        history, spoken, playback, sources = self.history, self.last_spoken, self.last_playback, self.last_sources
        block = self.last_block
        room, command, speaker = self.last_room, self.last_command, self.room_speaker
        targets, targets_speaker = self.last_targets, self.targets_speaker
        until = self.woke_at + limit
        self.reset()
        if self.clock() < until:
            self.last_targets, self.targets_speaker = targets, targets_speaker
            self.history, self.last_spoken, self.last_playback, self.last_sources = history, spoken, playback, sources
            self.last_block = block
            self.last_room, self.last_command, self.room_speaker = room, command, speaker
            self.context_until = until

    def reset(self) -> None:
        if self.suggestion is not None and hasattr(self.suggestion, "cancel"):
            self.suggestion.cancel()
        self.suggestion = None
        self.activation_id = None
        self.last_room = None
        self.last_command = ""
        self.last_block = None
        self.room_speaker = None
        self.last_targets = []
        self.targets_speaker = None
        self.context_until = 0.0
        self.awaiting_command = False
        self.missed = 0
        self.phase = Phase.IDLE
        self.candidates = {}
        self.winner = None
        self.followup_mic = None
        self.followup_until = 0.0
        self.pending = None
        self.affair = None
        self.last_spoken = ""
        self.last_playback = ""
        self.last_sources = []
        self.history = []

    @property
    def busy(self) -> bool:
        return self.phase not in (Phase.IDLE, Phase.FOLLOWUP)
