"""How well Jarvis hears: German sentences as audio through the real recognition and the real routing.

The sentences of tests/routing_cases.tsv and tests/routing_holdout.tsv are spoken by Piper voices, degraded
like a room microphone two to four metres away (reverb, fan noise, television, low level, clipping, a cut
start) and then take the path of the house: Endpointer with the speculative decode, high_pass,
Recognizer.transcribe with the real name list, the second look of voice/ear.py, correct(), Coordinator.handle_text on the simulated house of
benchmarks/eval_house.py. Nothing reaches a real Miniserver or Google.

    cd jarvis
    python -m benchmarks.stt_eval --models /pfad/modelle                    # held-out sentences and voices
    python -m benchmarks.stt_eval --models /pfad/modelle --split dev        # the part used for tuning

The models directory (or JARVIS_STT_MODELS) holds one folder per model: kroko, optionally the second engine,
and the voices thorsten, kerstin, eva, ramona, karlsson (.onnx with .onnx.json, for example from the
sherpa-onnx packages vits-piper-de_DE-*). Piper (pip install piper-tts) speaks them; its noise is random, so
the clean speech is cached in --cache and a second run hears the same. Nothing generated is committed.

Two splits that share neither a sentence nor a voice. Only "dev" may be used for tuning.

The rate is a yardstick between two versions, not the hit rate in the living room: most conditions are harder than
a normal evening, and even without any noise the recogniser gets one word in ten of these synthetic voices wrong,
against one in fifteen for people reading aloud.

Metrics
    WER       word errors after correct(), numbers and spelling variants made equal
    Satz      share of sentences without any word error
    Befehl    share of smart-home sentences with exactly the expected result
    falsch    sentences that switched something other than expected. Must stay at the level of the plain text.
    Fragen    open questions that reached Gemini
    ms        recognition with the second look where it was needed, median and 95th percentile
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent / "tests"
RATE = 16000
VOICES = {"dev": ("thorsten", "kerstin", "eva"), "test": ("ramona", "karlsson")}
# --voices natural: Supertonic, much closer to people. Again nobody speaks in both splits.
NATURAL = {"dev": ("f1", "m1", "f2", "m2", "f3", "m3"), "test": ("f4", "m4", "f5", "m5")}
SPEAKERS = {"piper": VOICES, "natural": NATURAL}
SPEEDS = (0.9, 1.0, 1.15)
TAIL_S = 2.6  # the room goes on after the last word


# ------------------------------------------------------------------ sentences
@dataclass
class Item:
    category: str
    expect: str
    text: str
    voice: str
    speed: float


def items(split: str, speakers: str = "piper") -> list[Item]:
    """The tuning set is for "dev", the routing hold-out for "test"; the voices differ as well."""
    from benchmarks.routing_eval import load

    source = "routing_cases.tsv" if split == "dev" else "routing_holdout.tsv"
    picked = [c for c in load(TESTS / source) if not c.continues and c.category != "stt"]
    voices = SPEAKERS[speakers][split]
    out, seen = [], set()
    for case in picked:
        if case.text in seen:
            continue
        seen.add(case.text)
        i = len(out)
        out.append(Item(case.category, case.expect, case.text, voices[i % len(voices)], SPEEDS[(i // len(voices)) % len(SPEEDS)]))
    return out


# ------------------------------------------------------------------ speech
_NATURAL_IDS = ("f1", "f2", "f3", "f4", "f5", "m1", "m2", "m3", "m4", "m5")  # the order inside the model


class Speaker:
    """Piper voices, cached as 16 kHz mono float files."""

    def __init__(self, models: Path, cache: Path):
        self.models, self.cache = models, cache
        self._tts: dict = {}
        cache.mkdir(parents=True, exist_ok=True)

    def say(self, text: str, voice: str, speed: float) -> np.ndarray:
        key = hashlib.sha1(f"{voice}|{speed}|{text}".encode()).hexdigest()[:20]
        path = self.cache / f"{key}.npy"
        if path.exists():
            return np.load(path)
        samples = resample(*(self._natural(text, voice, speed) if voice in _NATURAL_IDS else self._piper(text, voice, speed)))
        loud = np.flatnonzero(np.abs(samples) > 0.01 * float(np.max(np.abs(samples)) or 1))
        samples = samples[loud[0] : loud[-1] + 1] if loud.size else samples
        np.save(path, samples)
        return samples

    def _piper(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
        from piper import SynthesisConfig

        chunks = list(self._engine(voice).synthesize(text, SynthesisConfig(length_scale=1 / speed)))
        return np.concatenate([c.audio_float_array for c in chunks]), chunks[0].sample_rate

    def _natural(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
        """The same call as in piper/server.py."""
        import sherpa_onnx

        if "supertonic" not in self._tts:
            part = {name: str(self.models / "supertonic" / file) for name, file in (
                ("duration_predictor", "duration_predictor.int8.onnx"), ("text_encoder", "text_encoder.int8.onnx"),
                ("vector_estimator", "vector_estimator.int8.onnx"), ("vocoder", "vocoder.int8.onnx"),
                ("tts_json", "tts.json"), ("unicode_indexer", "unicode_indexer.bin"), ("voice_style", "voice.bin"))}
            self._tts["supertonic"] = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
                supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(**part), num_threads=2, provider="cpu")))
        config = sherpa_onnx.GenerationConfig()
        config.sid, config.num_steps, config.speed = _NATURAL_IDS.index(voice), 5, 1.05 * speed
        config.extra = {"lang": "de"}  # as a whole, or it stays English
        audio = self._tts["supertonic"].generate(text, config)
        return np.asarray(audio.samples, dtype=np.float32), audio.sample_rate

    def _engine(self, voice: str):
        from piper import PiperVoice

        if voice not in self._tts:
            self._tts[voice] = PiperVoice.load(next((self.models / voice).glob("*.onnx")))
        return self._tts[voice]


def resample(x: np.ndarray, rate: int) -> np.ndarray:
    """Band-limited through the spectrum; plenty for short clips."""
    if rate == RATE:
        return x
    n = round(x.size * RATE / rate)
    spectrum = np.fft.rfft(x)
    keep = n // 2 + 1
    spectrum = spectrum[:keep] if spectrum.size >= keep else np.pad(spectrum, (0, keep - spectrum.size))
    return (np.fft.irfft(spectrum, n) * (n / x.size)).astype(np.float32)


# ------------------------------------------------------------------ the room
@dataclass(frozen=True)
class Room:
    rt60: float = 0.0
    drr: float = 0.0  # direct sound over reverb, dB
    snr: float = 40.0
    noise: str = "fan"  # fan or tv
    level: float = -23.0  # speech level in dBFS
    drive: float = 0.0  # dB of overload before clipping
    cut_ms: int = 0  # up to this much of the first word is missing
    wake_tail: bool = False  # the end of "Jarvis" is still in the recording


CONDITIONS = {
    "sauber": Room(),
    "raum2m": Room(0.4, 3, 25, level=-28),
    "raum4m": Room(0.6, -3, 20, level=-33),
    "luefter10": Room(0.4, 0, 10, level=-30),
    "luefter5": Room(0.4, 0, 5, level=-30),
    "tv10": Room(0.4, 0, 10, "tv", level=-30),
    "tv5": Room(0.4, 0, 5, "tv", level=-30),
    "leise": Room(0.5, 0, 15, level=-48),
    "uebersteuert": Room(0.4, 3, 25, drive=22),
    "anschnitt": Room(0.4, 3, 20, level=-30, cut_ms=120),
    "wecktail": Room(0.4, 3, 20, level=-30, wake_tail=True),
}


def _convolve(x: np.ndarray, h: np.ndarray) -> np.ndarray:
    n = 1 << (x.size + h.size).bit_length()
    return np.fft.irfft(np.fft.rfft(x, n) * np.fft.rfft(h, n), n)[: x.size + h.size - 1]


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x * x))) + 1e-12


def _impulse(room: Room, rng) -> np.ndarray:
    """Direct sound, a few early reflections, then a decaying tail that loses its treble."""
    if not room.rt60:
        return np.ones(1)
    n = int(room.rt60 * RATE)
    t = np.arange(n) / RATE
    tail = rng.standard_normal(n) * 10 ** (-3 * t / room.rt60)
    tail = np.convolve(tail, np.array([0.25, 0.5, 0.25]), "same")
    tail[: int(0.004 * RATE)] = 0
    for at in rng.uniform(0.004, 0.05, 6):
        tail[int(at * RATE)] += rng.choice((-1, 1)) * rng.uniform(2, 5)
    tail *= 10 ** (-room.drr / 20) / np.sqrt(np.sum(tail * tail))
    tail[0] += 1.0
    return tail


def _coloured(n: int, rng, slope: float = 1.0) -> np.ndarray:
    spectrum = np.fft.rfft(rng.standard_normal(n))
    freq = np.maximum(np.fft.rfftfreq(n, 1 / RATE), 40)
    return np.fft.irfft(spectrum / freq**slope, n)


def _television(n: int, rng, talk: list[np.ndarray]) -> np.ndarray:
    """Two other voices talking over a slowly changing chord."""
    out = np.zeros(n)
    for _ in range(2):
        at = -int(rng.integers(0, RATE))
        while at < n:
            clip = talk[int(rng.integers(len(talk)))]
            clip = clip / _rms(clip)
            start, stop = max(0, at), min(n, at + clip.size)
            if stop > start:
                out[start:stop] += clip[start - at : stop - at]
            at += clip.size + int(rng.integers(1600, 8000))
    t = np.arange(n) / RATE
    music = np.zeros(n)
    for start in range(0, n, RATE // 2):
        root = 110 * 2 ** (int(rng.integers(0, 24)) / 12)
        part = t[start : start + RATE // 2] - t[start]
        for ratio in (1, 1.26, 1.5, 2, 3):
            music[start : start + part.size] += np.sin(2 * np.pi * root * ratio * part) * np.exp(-3 * part) / ratio
    return out / _rms(out) + 0.6 * music / _rms(music)


def degrade(speech: np.ndarray, room: Room, rng, talk: list[np.ndarray], wake: np.ndarray) -> np.ndarray:
    """What the board streams: room before and after the sentence, int16 PCM."""
    if room.cut_ms:
        speech = speech[int(rng.integers(room.cut_ms // 3, room.cut_ms) * RATE / 1000) :]
    if room.wake_tail:
        end = wake[-int(rng.uniform(0.08, 0.25) * RATE) :]
        speech = np.concatenate([end * _rms(speech) / _rms(end), np.zeros(int(rng.uniform(0.05, 0.25) * RATE)), speech])
    wet = _convolve(speech, _impulse(room, rng))
    # Level and SNR count on the voice itself, not on the pauses.
    voice = _rms(speech) * 1.2
    lead = 0 if room.wake_tail else int(rng.uniform(0.1, 0.4) * RATE)
    dry = np.concatenate([np.zeros(lead), wet, np.zeros(int(TAIL_S * RATE))])
    noise = _television(dry.size, rng, talk) if room.noise == "tv" else _coloured(dry.size, rng)
    if room.noise == "tv":  # the set stands in the same room
        noise = _convolve(noise, _impulse(replace(room, drr=-3), rng))[: dry.size]
    out = dry / voice + noise / _rms(noise) * 10 ** (-room.snr / 20)
    out = out * 10 ** ((room.level + room.drive) / 20)
    out += rng.standard_normal(out.size) * 10 ** (-72 / 20)  # the microphone's own noise
    return (np.clip(out, -1, 1) * 32767).astype("<i2")


def heard_by_board(pcm: np.ndarray, noise_filter: int) -> bytes | None:
    """The part of the stream Jarvis transcribes: the speculative decode in the pause, like Coordinator._speculate."""
    from jarvis.voice.coordinator import SPECULATE_MS
    from jarvis.voice.vad import FRAME_BYTES, Endpointer, VadConfig

    data = pcm.tobytes()
    ep = Endpointer(VadConfig.for_noise_filter(noise_filter))
    anchor, used = None, None
    for start in range(0, len(data) - FRAME_BYTES + 1, FRAME_BYTES):
        result = ep.feed(data[start : start + FRAME_BYTES])
        so_far = data[: start + FRAME_BYTES]
        if result == "timeout":
            return None
        if result == "end":
            return used if used is not None and anchor == ep.last_speech_ms else so_far
        if ep.speech_started and ep.silence_ms >= SPECULATE_MS and anchor != ep.last_speech_ms:
            anchor, used = ep.last_speech_ms, so_far
    return (used if used is not None and anchor == ep.last_speech_ms else data) if ep.speech_started else None


def clips(split: str, speaker: Speaker, conditions: list[str], limit: int = 0, per: int = 0, speakers: str = "piper"):
    """(item, condition, audio), the same every time. With `per`, each sentence takes only that many conditions."""
    every = items(split, speakers)
    sentences = every[: limit or None]
    # The television speaks with the Piper voices either way, so both sets of speakers fight the same one.
    talk = [speaker.say(i.text, v, 1.0) for i in every if i.expect == "gemini" for v in VOICES[split]][:60]
    for index, item in enumerate(sentences):
        speech = speaker.say(item.text, item.voice, item.speed)
        wake = speaker.say("Jarvis.", item.voice, item.speed)
        others = [t for t in talk if t is not speech]
        chosen = [conditions[(index + k * max(1, len(conditions) // per)) % len(conditions)] for k in range(per)] if per else conditions
        for name in dict.fromkeys(chosen):
            seed = int(hashlib.sha1(f"{name}|{item.text}".encode()).hexdigest()[:8], 16)
            yield item, name, degrade(speech, CONDITIONS[name], np.random.default_rng(seed), others, wake)


# ------------------------------------------------------------------ word error rate
_ONES = "null ein zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn".split()
_TENS = ["", "", "zwanzig", "dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig"]


def _number(n: int) -> str:
    if n < 20:
        return "eins" if n == 1 else _ONES[n]
    if n < 100:
        tens, one = divmod(n, 10)
        return (_ONES[one] + "und" if one else "") + _TENS[tens]
    if n < 1000:
        return ("" if n < 200 else _ONES[n // 100]) + "hundert" + (_number(n % 100) if n % 100 else "")
    return str(n)


def words(text: str) -> list[str]:
    """Spelling variants that change nothing for the listener count as equal."""
    text = text.casefold().replace("%", " prozent ").replace("°", " grad ")
    text = re.sub(r"(\d+)[.,:](\d+)", r"\1 komma \2", text)
    text = re.sub(r"\d+", lambda m: f" {_number(int(m[0]))} ", text)
    text = re.sub(r"\beinhundert\b", "hundert", text).replace("rolladen", "rollladen").replace("rolläden", "rollläden")
    return re.findall(r"[a-zäöüß]+", text.replace("-", ""))


def word_errors(reference: list[str], heard: list[str]) -> int:
    prev = list(range(len(heard) + 1))
    for i, a in enumerate(reference, 1):
        cur = [i]
        for j, b in enumerate(heard, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (a != b)))
        prev = cur
    return prev[-1]


# ------------------------------------------------------------------ run
@dataclass
class Result:
    item: Item
    condition: str
    text: str
    usable: bool
    confidence: float
    ms: float
    errors: int = 0
    length: int = 0
    outcome: object = None


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)

    def row(self, pick=lambda r: True) -> dict:
        rs = [r for r in self.results if pick(r)]
        home = [r for r in rs if r.item.expect != "gemini"]
        questions = [r for r in rs if r.item.expect == "gemini"]
        ms = sorted(r.ms for r in rs)

        def pct(part, whole):
            return round(100 * part / whole, 1) if whole else 0.0

        return {
            "n": len(rs),
            "WER": pct(sum(r.errors for r in rs), sum(r.length for r in rs)),
            "Satz": pct(sum(not r.errors for r in rs), len(rs)),
            "Befehl": pct(sum(r.outcome.ok for r in home), len(home)),
            "falsch": sum(r.outcome.wrong_switch for r in rs),
            "Fragen": pct(sum(r.outcome.ok for r in questions), len(questions)),
            "ms": round(statistics.median(ms)) if ms else 0,
            "p95": round(ms[int(len(ms) * 0.95)]) if ms else 0,
        }

    def table(self) -> str:
        names = [c for c in CONDITIONS if any(r.condition == c for r in self.results)]
        rows = [(name, self.row(lambda r, name=name: r.condition == name)) for name in names] + [("gesamt", self.row())]
        head = ["Bedingung", *rows[0][1]]
        lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        return "\n".join(lines + ["| " + " | ".join([name, *map(str, row.values())]) + " |" for name, row in rows])


def the_house():
    """Name list and corrector of the simulated house."""
    from benchmarks.eval_house import build

    house, area, _ = build()
    return house, area


def route(results: list[Result]) -> None:
    """Fill in the outcome: what the simulated house does with the recognised text."""
    from benchmarks.routing_eval import Case, Outcome, evaluate
    from jarvis.voice.wake import has_words, split_wake

    cases, index = [], []
    for r in results:
        woke, rest = split_wake(r.text)
        spoken = rest if woke else r.text
        if r.usable and has_words(spoken):
            cases.append(Case(r.item.category, r.item.expect, spoken))
            index.append(r)
        else:
            r.outcome = Outcome(r.item.category, r.item.expect, r.text, "local", "", why="nicht verstanden")
    for r, outcome in zip(index, evaluate(cases), strict=True):
        r.outcome = outcome


def recognise(recognizer, sounds, *, model: str = "kroko", house=None, area=None) -> list[Result]:
    from jarvis.voice import ear
    from jarvis.voice.correct import correct
    from jarvis.voice.vad import high_pass

    if house is None:
        house, area = the_house()
    house.stt = recognizer
    if recognizer.kroko is not None:
        ear.prepare(house)
    level = int(house.settings.get("mic.noise_filter"))
    prompt = house.coordinator._stt_prompt(area.id)
    out = []
    for item, condition, pcm in sounds:
        data = heard_by_board(pcm, level)
        started = time.perf_counter()
        if data is None:
            text, usable, confidence = "", False, -9.0
        else:
            t = recognizer.transcribe(high_pass(data, level), model=model, language="de", prompt=prompt, raw=data)
            t = asyncio.run(ear.settle(house, area.id, t))
            text, usable, confidence = t.text, t.usable, t.confidence
        ms = (time.perf_counter() - started) * 1000
        wanted, got = words(item.text), words(correct(text, house))
        # The board has already heard the wake word; whether it is in the recording is not a word error.
        wanted, got = [w for w in wanted if w != "jarvis"], [w for w in got if w != "jarvis"]
        out.append(Result(item, condition, text, usable, confidence, ms, word_errors(wanted, got), len(wanted)))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", type=Path, default=os.environ.get("JARVIS_STT_MODELS"), help="Verzeichnis mit kroko und den Stimmen")
    parser.add_argument("--cache", type=Path, default=Path(os.environ.get("TMPDIR", "/tmp")) / "jarvis-stt-eval")
    parser.add_argument("--split", choices=("dev", "test"), default="test")
    parser.add_argument("--voices", choices=tuple(SPEAKERS), default="piper", help="natural: Supertonic aus dem Ordner supertonic")
    parser.add_argument("--model", default="kroko", help="Einstellung stt.model")
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument("--limit", type=int, default=0, help="nur die ersten N Sätze")
    parser.add_argument("--per", type=int, default=0, help="nur N Bedingungen je Satz, reihum")
    parser.add_argument("--save", type=Path, help="alle Sätze als JSON speichern")
    parser.add_argument("--misses", action="store_true", help="jeden Fehlschlag zeigen")
    args = parser.parse_args()
    if not args.models:
        parser.error("--models oder JARVIS_STT_MODELS angeben")
    logging.disable(logging.WARNING)
    from jarvis.voice.stt import Recognizer

    recognizer = Recognizer(args.models.resolve())
    recognizer.preload(args.model)
    speaker = Speaker(args.models.resolve(), args.cache)
    report = Report(recognise(recognizer, clips(args.split, speaker, args.conditions.split(","), args.limit, args.per, args.voices), model=args.model))
    route(report.results)
    print(report.table())
    if args.misses:
        for r in report.results:
            if not r.outcome.ok:
                print(f"  {r.condition:12} {'FALSCH ' if r.outcome.wrong_switch else ''}{r.item.text!r} -> {r.text!r} ({r.confidence:.2f}) {r.outcome.why}")
    if args.save:
        args.save.write_text(json.dumps({"gesamt": report.row(), "saetze": [
            {"satz": r.item.text, "stimme": r.item.voice, "bedingung": r.condition, "gehoert": r.text, "sicher": round(r.confidence, 3),
             "ok": r.outcome.ok, "falsch": r.outcome.wrong_switch, "warum": r.outcome.why, "ms": round(r.ms)} for r in report.results
        ]}, ensure_ascii=False, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
