"""Kroko, asked directly: the sound model of the German recogniser with a search of our own.

sherpa-onnx returns one sentence. Here the same three networks return the likely ones, and the search can lean on
what is said in this house (wording.py) while it listens, not only afterwards. The recording is encoded once, plain
and with the filter against rumble side by side; every further look at it costs a few hundredths of a second.
"""

from __future__ import annotations

import math
import re
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from ..cores import cores
from .timing import go_on

if TYPE_CHECKING:
    from .wording import Wording

RATE = 16000
_CHUNK, _SHIFT = 141, 128  # frames the encoder takes, frames it moves on
_FRAME_S = 0.04  # one step of what the encoder returns
_TAIL_S = 1.6  # it only writes the last words once it has heard silence after them
_PIECE = 8
_BLANK_PENALTY = 0.5
_MOST = 20  # tokens looked at per step


# ------------------------------------------------------------------------------ features
@lru_cache(maxsize=1)
def _mel() -> tuple[np.ndarray, np.ndarray]:
    """(window, filter bank) as Kaldi computes them: 25 ms, 80 bands from 20 to 7600 Hz."""
    n = np.arange(400)
    window = (0.5 - 0.5 * np.cos(2 * np.pi * n / 399)) ** 0.85

    def mel(hz):
        return 1127.0 * np.log(1.0 + hz / 700.0)

    low, high = mel(20.0), mel(RATE / 2 - 400.0)
    step = (high - low) / 81
    bins = mel(np.arange(256) * RATE / 512)[None]
    left = (low + np.arange(80) * step)[:, None]
    bank = np.maximum(0.0, np.minimum((bins - left) / step, (left + 2 * step - bins) / step))
    return window.astype(np.float32), bank.astype(np.float32)


def features(audio: np.ndarray) -> np.ndarray:
    """Log-mel frames, one every 10 ms."""
    window, bank = _mel()
    count = (audio.size + 80) // 160
    padded = np.concatenate([audio[:120][::-1], audio, audio[-400:][::-1]]).astype(np.float32)
    at = np.arange(count)[:, None] * 160 + np.arange(400)[None]
    frames = padded[at]
    frames = frames - frames.mean(1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * 0.03, frames[:, 1:] - 0.97 * frames[:, :-1]], 1) * window
    power = np.abs(np.fft.rfft(frames, 512)) ** 2
    # In small pieces: for a larger product numpy wakes all cores, which costs more than the product.
    bands = np.concatenate([power[i : i + _PIECE, :256] @ bank.T for i in range(0, max(count, 1), _PIECE)])
    return np.log(np.maximum(bands, np.finfo(np.float32).eps)).astype(np.float32)


# ------------------------------------------------------------------------------ the networks
@dataclass(frozen=True)
class Heard:
    """One reading of the recording."""

    text: str
    score: float  # how well the sounds fit, as a logarithm
    tokens: int
    starts: float = 0.0  # seconds of the recording before its first word


class Kroko:
    # What the networks said about the last recording: (which one, {(frame, context): (blank, likely tokens)}).
    _last: tuple = (lambda: None, {})

    def __init__(self, folder: Path, threads: int = 4):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads, options.inter_op_num_threads = threads, 1
        small = ort.SessionOptions()  # Tiny matrices: a second thread only costs.
        small.intra_op_num_threads = small.inter_op_num_threads = 1
        self._encoder = ort.InferenceSession(str(folder / "encoder.onnx"), options)
        self._decoder = ort.InferenceSession(str(folder / "decoder.onnx"), small)
        self._joiner = ort.InferenceSession(str(folder / "joiner.onnx"), small)
        self.size = int(self._joiner.get_outputs()[0].shape[-1])
        lines = (folder / "tokens.txt").read_text(encoding="utf-8").splitlines()
        self.tokens = [line.rpartition(" ")[0] for line in lines][: self.size]
        # What a token adds to the bare words: no capitals, no punctuation.
        self.letters = ["" if t.startswith("<") else re.sub(r"[^a-zäöüß ]", "", t.replace("▁", " ").lower()) for t in self.tokens]
        self._states = [(i.name, i.shape, np.float32 if "float" in i.type else np.int64) for i in self._encoder.get_inputs()[1:]]
        self._after: dict[tuple[int, int], np.ndarray] = {}
        self._habit: dict[tuple[int, int], np.ndarray] = {}
        self._cores = ThreadPoolExecutor(cores(), thread_name_prefix="kroko")
        self._lock = threading.Lock()  # what was worked out once is kept, and two rooms may ask at a time

    def encode(self, sounds: list[np.ndarray]) -> np.ndarray:
        """Several versions of one recording, all of the same length: (frames, versions, 512).

        Each on a core of its own. One after the other in a single run took half as long again, and more threads for
        one run gain next to nothing. Two rooms that speak at the same time share the cores as well."""
        if len(sounds) > 1:
            return np.concatenate(list(self._cores.map(lambda sound: self._encode([sound]), sounds)), 1)
        return self._encode(sounds)

    def _encode(self, sounds: list[np.ndarray]) -> np.ndarray:
        tail = np.zeros(int(_TAIL_S * RATE), dtype=np.float32)
        frames = np.stack([features(np.concatenate([s, tail])) for s in sounds])
        state = {name: np.zeros([len(sounds) if d == "N" else d for d in shape], kind) for name, shape, kind in self._states}
        out = []
        for start in range(0, frames.shape[1] - _CHUNK + 1, _SHIFT):
            first, *rest = self._encoder.run(None, {"x": frames[:, start : start + _CHUNK], **state})
            state = {name: value for (name, *_), value in zip(self._states, rest)}
            out.append(first)
        return np.concatenate(out, 1).transpose(1, 0, 2) if out else np.zeros((0, len(sounds), 512), np.float32)

    def _contexts(self, contexts: list[tuple[int, int]]) -> np.ndarray:
        missing = [c for c in dict.fromkeys(contexts) if c not in self._after]
        if missing:
            if len(self._after) > 60_000:
                self._after.clear()
                missing = list(dict.fromkeys(contexts))
            for context, value in zip(missing, self._decoder.run(None, {"y": np.array(missing, np.int64)})[0]):
                self._after[context] = value
        return np.stack([self._after[c] for c in contexts])

    def chances(self, frame: np.ndarray, contexts: list[tuple[int, int]]) -> np.ndarray:
        """Logarithms for every token after each context, the mean over the versions of the recording."""
        after, versions = self._contexts(contexts), frame.shape[0]
        logits = self._joiner.run(None, {"encoder_out": np.repeat(frame, len(contexts), 0).astype(np.float32), "decoder_out": np.tile(after, (versions, 1))})[0]
        logits = logits.copy()
        logits[:, 0] -= _BLANK_PENALTY
        logits -= logits.max(1, keepdims=True)
        logits -= np.log(np.exp(logits).sum(1, keepdims=True))
        return logits.reshape(versions, len(contexts), -1).mean(0)

    def _likely(self, sound: np.ndarray) -> dict:
        """The searches in one recording mostly ask the same things. Gone as soon as the recording is."""
        of, found = self._last
        if of() is not sound:
            found = {}
            self._last = (weakref.ref(sound, lambda _: found.clear()), found)
        return found

    def _look(self, found: dict, at: int, frame: np.ndarray, contexts: list[tuple[int, int]]) -> list[tuple[float, list]]:
        """For each context how likely nothing is, and the likeliest tokens."""
        missing = [c for c in dict.fromkeys(contexts) if (at, c) not in found]
        if missing:
            for context, row in zip(missing, self.chances(frame, missing)):
                blank = float(row[0])
                likely = []
                if blank <= -0.002:
                    best = np.argpartition(-row, _MOST)[:_MOST]
                    likely = [(t, c) for t, c in zip(best.tolist(), row[best].tolist()) if t >= 3 and c >= -14]
                found[at, context] = blank, likely
        return [found[at, c] for c in contexts]

    def habit(self, context: tuple[int, int]) -> np.ndarray:
        """What the model expects to come next without hearing anything: everyday German, not orders."""
        found = self._habit.get(context)
        if found is None:
            if len(self._habit) > 20_000:
                self._habit.clear()
            logits = self._joiner.run(None, {"encoder_out": np.zeros((1, 512), np.float32), "decoder_out": self._contexts([context])})[0][0].copy()
            logits[0] = -1e9
            logits -= logits.max()
            found = self._habit[context] = logits - np.log(np.exp(logits).sum())
        return found

    def text(self, tokens: tuple[int, ...]) -> str:
        return re.sub(r"\s+", " ", "".join(self.tokens[t] for t in tokens).replace("▁", " ")).strip()

    # -------------------------------------------------------------------------- search
    def listen(self, sound: np.ndarray, wording: "Wording | None" = None, *, lean: "Lean | None" = None, paths: int = 8) -> list[Heard]:
        """The likeliest readings, best first. With `wording` sentences of this house are preferred."""
        with self._lock:
            go_on()
            return self._search(sound, wording, lean, paths)

    def _search(self, sound: np.ndarray, wording: "Wording | None", lean: "Lean | None", paths: int) -> list[Heard]:
        # tokens -> (rank, score of the sounds, letters so far)
        beam: dict[tuple[int, ...], tuple[float, float, str]] = {(): (0.0, 0.0, "^")}
        found = self._likely(sound)
        begins: dict[int, int] = {}  # first token -> where it was heard first
        for at, frame in enumerate(sound):
            known = list(beam)
            looks = self._look(found, at, frame, [((0, 0) + h)[-2:] for h in known])
            following: dict[tuple[int, ...], tuple[float, float, str]] = {}

            def keep(tokens, rank, score, letters):
                old = following.get(tokens)
                if old is not None:
                    rank, score = float(np.logaddexp(old[0], rank)), float(np.logaddexp(old[1], score))
                following[tokens] = (rank, score, letters)

            for (blank, likely), tokens in zip(looks, known):
                rank, score, letters = beam[tokens]
                keep(tokens, rank + blank, score + blank, letters)
                context = ((0, 0) + tokens)[-2:]
                for token, chance in likely:
                    bonus, after = lean.bonus(self, wording, letters, token, context) if lean and wording else (0.0, letters)
                    if not tokens:
                        begins.setdefault(token, at)
                    keep(tokens + (token,), rank + chance + bonus, score + chance, after)
            beam = dict(sorted(following.items(), key=lambda item: -item[1][0])[:paths])
        ends = [(rank + (lean.end(wording, letters) if lean and wording and tokens else 0.0), score, tokens)
                for tokens, (rank, score, letters) in beam.items()]
        return [Heard(self.text(tokens), score, len(tokens), begins[tokens[0]] * _FRAME_S if tokens else 0.0) for _, score, tokens in sorted(ends, reverse=True)]


@dataclass(frozen=True)
class Lean:
    """How much the search leans on the sentences of the house.

    A token is worth more when it fits a sentence of the house better than everyday German. The other way round it
    loses at most a fixed amount, so an open question still gets through.
    """

    weight: float
    share: float
    even: float = 0.0  # 1 takes the fixed loss back: fewer swallowed words, more invented ones

    def _worth(self, gain: float) -> float:
        lost = math.log(1 - self.share)
        return self.weight * (math.log(self.share * math.exp(min(gain, 50.0)) + 1 - self.share) - self.even * lost)

    def bonus(self, kroko: Kroko, wording: "Wording", letters: str, token: int, context: tuple[int, int]) -> tuple[float, str]:
        added = kroko.letters[token]
        if not added:
            return 0.0, letters
        if added[0] == " " and letters[-1] in "^ ":
            added = added[1:]
        chance, after = wording.follow(letters, added) if added else (0.0, letters)
        return self._worth(chance - float(kroko.habit(context)[token])), after

    def end(self, wording: "Wording", letters: str) -> float:
        return self.weight * math.log(self.share * wording.chance(letters.rstrip() or "^", "$") / 0.05 + 1 - self.share + 1e-9)


# Once carefully, once boldly. What each finds is weighed again afterwards (ear.py).
CAREFUL, BOLD = Lean(0.7, 0.8), Lean(0.7, 0.95, 0.6)
