"""WAV helpers: decode, resample, prepend silence, encode."""

from __future__ import annotations

import io
import math
import wave
from dataclasses import dataclass

import numpy as np


@dataclass
class Pcm:
    samples: np.ndarray  # int16 mono
    rate: int

    @property
    def duration(self) -> float:
        return self.samples.size / float(self.rate) if self.rate else 0.0


def decode(data: bytes) -> Pcm:
    with wave.open(io.BytesIO(data), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    if width != 2:
        raise ValueError("nur 16-Bit-WAV wird unterstützt")
    samples = np.frombuffer(frames, dtype="<i2")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1).astype("<i2")
    return Pcm(samples.copy(), rate)


def encode(pcm: Pcm) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(pcm.rate)
        wav.writeframes(pcm.samples.astype("<i2").tobytes())
    return buffer.getvalue()


def resample(pcm: Pcm, rate: int) -> Pcm:
    """Band-limited resampling through the spectrum.

    Linear interpolation from Piper's 22.05 kHz to 24 kHz dulls the sibilants and leaves faint mirror tones
    above 11 kHz. A short silent margin keeps the start and the end from bleeding into each other.
    """
    if pcm.rate == rate or pcm.samples.size == 0:
        return Pcm(pcm.samples, rate) if pcm.samples.size == 0 else pcm
    common = math.gcd(rate, pcm.rate)
    up, down = rate // common, pcm.rate // common
    margin = -(-pcm.rate // (50 * down))  # 20 ms, in whole steps of the ratio
    # A length with a large prime factor makes the transform five to ten times slower: a minute of speech then took
    # a second. Filled up with silence to a length made of small factors, it never does.
    steps = _smooth(-(-pcm.samples.size // down) + 2 * margin)
    padded = np.zeros(steps * down)
    padded[margin * down:margin * down + pcm.samples.size] = pcm.samples
    out = np.fft.irfft(np.fft.rfft(padded), n=steps * up) * (up / down)
    target = int(round(pcm.samples.size * rate / pcm.rate))
    out = out[margin * up:margin * up + target]
    return Pcm(np.clip(np.round(out), -32768, 32767).astype("<i2"), rate)


def _smooth(size: int) -> int:
    """The next length that is a product of 2, 3 and 5 only."""
    best = 1 << size.bit_length()
    five = 1
    while five < best:
        three = five
        while three < best:
            quotient = -(-size // three)
            best = min(best, three << max(0, (quotient - 1).bit_length()))
            three *= 3
        five *= 5
    return best


def with_silence(pcm: Pcm, lead_ms: int, tail_ms: int = 250) -> Pcm:
    lead = np.zeros(int(pcm.rate * lead_ms / 1000), dtype="<i2")
    tail = np.zeros(int(pcm.rate * tail_ms / 1000), dtype="<i2")
    return Pcm(np.concatenate([lead, pcm.samples, tail]), pcm.rate)


def concat(parts: list[Pcm], gap_ms: int = 150) -> Pcm:
    if not parts:
        return Pcm(np.zeros(0, dtype="<i2"), 22050)
    rate = parts[0].rate
    gap = np.zeros(int(rate * gap_ms / 1000), dtype="<i2")
    chunks: list[np.ndarray] = []
    for index, part in enumerate(parts):
        if index:
            chunks.append(gap)
        chunks.append(resample(part, rate).samples)
    return Pcm(np.concatenate(chunks), rate)


def pcm16_to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
