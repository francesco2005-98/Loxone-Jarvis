"""Acceptance run: held-out sentences go in as sound, commands and answers come out. Judges a version, tunes nothing.

abnahme_saetze.tsv holds orders, questions and talk that is not meant for the house. Nobody who changes recognition
or patterns may look at it. Voices the tuning does not use speak it (ten Supertonic speakers, Piper miro, dii and
pavoque), the room of stt_eval.py spoils it, and it takes the whole way of the house: Coordinator.on_start and on_audio
with the real end-of-speech detection, Kroko, the second look, routing, the wording and the spoken answer, on the
simulated Miniserver of eval_house.py. Gemini is a stub that never switches. Nothing reaches a real service.

    cd jarvis
    python -m benchmarks.abnahme --models /pfad/modelle --supertonic /pfad/supertonic --cache /pfad/ton --save vorher
    python -m benchmarks.abnahme ... --shard 1/4 --save vorher      # four of these side by side, then
    python -m benchmarks.abnahme --bericht vorher                   # the table over all parts
    python -m benchmarks.abnahme --compare vorher nachher           # every regression
    python -m benchmarks.abnahme --text --save vorher-text          # the same without sound, seconds

The clock is simulated: waiting costs nothing, a decode always takes DECODE_S, and today is always the same evening.
So the same version gives the same result, however busy the machine is. Computing time is measured apart, as CPU time.

    pause      end of the last word until the recording is closed, simulated time
    hoeren     CPU of the recogniser            blick  CPU of the second look (voice/ear.py)
    denken     CPU of everything between the transcript and the finished answer
    ton        end of the last word until the first sound, simulated time without the voice itself
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import datetime as _datetime
import hashlib
import heapq
import json
import logging
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
SENTENCES = HERE / "abnahme_saetze.tsv"
CHUNK = 1024  # bytes per packet of the board, 32 ms
DECODE_S = 0.25  # simulated length of one decode, about what the house's processor needs
OTHER_S = 0.02
START = _datetime.datetime(2026, 12, 8, 18, 30, 5)  # A Tuesday evening. The answers about days depend on it.
ZONE = "Europe/Berlin"

# Taken in turn: the sentence decides voice, speed and assistant, so every run agrees on them.
SPEAKERS = ("st:f1", "st:m1", "miro-high", "st:f2", "st:m2", "dii-high", "st:f3", "st:m3", "pavoque-low", "st:f4", "st:m4", "st:f5", "st:m5")
SPEEDS = (1.0, 0.92, 1.12)
STILL = "nichts"
ORDER = ("st:f1", "st:f2", "st:f3", "st:f4", "st:f5", "st:m1", "st:m2", "st:m3", "st:m4", "st:m5")
# What the television says. Nothing in it is about a house.
TELEVISION = (
    "Der Bundestag hat am Nachmittag über den neuen Haushalt beraten.", "Und damit zurück ins Studio nach Hamburg.",
    "Die Polizei bittet Zeugen, sich zu melden.", "Haben Sie den Mann schon einmal gesehen?",
    "In der zweiten Halbzeit kam die Mannschaft deutlich besser ins Spiel.", "Im Norden ziehen am Abend dichte Wolken auf.",
    "Das Verfahren gegen den Konzern wurde eingestellt.", "Ich habe dich nie belogen, Clara, das musst du mir glauben.",
    "Mehr dazu sehen Sie gleich nach der Werbung.", "Der Dollar notiert heute etwas schwächer.",
)


def rooms() -> dict:
    from benchmarks.stt_eval import Room

    return {
        "nah": Room(0.3, 8, 30, level=-24),
        "2m": Room(0.45, 2, 22, level=-29),
        "4m": Room(0.65, -3, 18, level=-34),
        "luefter": Room(0.45, 1, 9, level=-30),
        "leise": Room(0.5, 0, 16, level=-46),
        "tv_leise": Room(0.45, 1, 12, "tv", level=-30),
        "tv_laut": Room(0.45, 1, 5, "tv", level=-30),
        "anschnitt": Room(0.45, 2, 20, level=-29, cut_ms=130),
    }


CONDITIONS = ("nah", "2m", "4m", "luefter", "leise", "tv_leise", "tv_laut", "anschnitt")


# ------------------------------------------------------------------ sentences
@dataclass
class Line:
    group: str
    expect: str
    text: str
    number: int


def talks(path: Path = SENTENCES) -> list[list[Line]]:
    """Conversations: a sentence, and those that follow it with "+"."""
    out: list[list[Line]] = []
    for number, raw in enumerate(path.read_text("utf-8").splitlines(), 1):
        if not raw.strip() or raw.startswith("#"):
            continue
        group, expect, text = raw.split("\t")
        line = Line(group, expect.strip(), text.removeprefix("+ ").strip(), number)
        if text.startswith("+ "):
            out[-1].append(line)
        else:
            out.append([line])
    return out


# ------------------------------------------------------------------ simulated time
class Clock:
    """Waiting is free and nothing overlaps: jobs for other threads run at once and "take" a fixed time."""

    now = 0.0
    origin = 0.0

    def __init__(self) -> None:
        self.cpu: Counter = Counter()

    def install(self) -> None:
        """Before the first import of jarvis: several modules keep their own reference to the clock."""
        import fastapi  # noqa: F401  these build their schemas from the real datetime
        import google.genai.types  # noqa: F401
        import pydantic  # noqa: F401

        os.environ["TZ"] = ZONE
        time.tzset()
        base = START.timestamp()
        time.monotonic = lambda: 1000.0 + Clock.now
        time.time = lambda: base + Clock.now - Clock.origin
        real = _datetime.datetime
        real_date = _datetime.date

        class Moment(type):
            def __instancecheck__(cls, other):
                return isinstance(other, real)

        class Today(type):
            def __instancecheck__(cls, other):
                return isinstance(other, real_date)

        class FixedDatetime(real, metaclass=Moment):
            @classmethod
            def now(cls, tz=None):
                return real.fromtimestamp(time.time(), tz)

            @classmethod
            def today(cls):
                return cls.now()

        class FixedDate(real_date, metaclass=Today):
            @classmethod
            def today(cls):
                return real.fromtimestamp(time.time()).date()

        _datetime.datetime, _datetime.date = FixedDatetime, FixedDate

    def loop(self) -> asyncio.AbstractEventLoop:
        clock = self

        class Loop(asyncio.SelectorEventLoop):
            def __init__(self):
                super().__init__()
                select = self._selector.select

                def jump(timeout=None):
                    events = select(0)
                    if not events:
                        if timeout is None:
                            raise RuntimeError("Alles wartet und nichts kommt mehr")
                        Clock.now += max(0.0, timeout)
                    return events

                self._selector.select = jump

            def time(self):
                return time.monotonic()

            def run_in_executor(self, executor, func, *args):
                done = self.create_future()
                inner = args[0] if args and callable(args[0]) else getattr(func, "args", (func,))[0]
                name = getattr(inner, "__qualname__", str(inner))
                began = time.process_time()
                result = error = None
                try:
                    result = func(*args)
                except Exception as exc:  # noqa: BLE001
                    error = exc
                spent = time.process_time() - began
                stage = "hoeren" if name.endswith("transcribe") else "blick" if "ear" in getattr(inner, "__module__", "") else "sonst"
                clock.cpu[stage] += spent

                def finish():
                    if not done.done():
                        done.set_exception(error) if error else done.set_result(result)

                self.call_later(DECODE_S if stage == "hoeren" else OTHER_S, finish)
                return done

        return Loop()


# ------------------------------------------------------------------ sound
class Sound:
    """Speech and finished recordings, both kept: every version hears the same samples."""

    def __init__(self, models: Path, supertonic: Path | None, cache: Path):
        from benchmarks.stt_eval import Speaker

        self.piper = Speaker(models, cache / "piper")
        self.supertonic, self.cache, self._natural = supertonic, cache, None
        (cache / "natur").mkdir(parents=True, exist_ok=True)
        (cache / "raum").mkdir(parents=True, exist_ok=True)

    def say(self, text: str, voice: str, speed: float) -> np.ndarray:
        if not voice.startswith("st:"):
            return self.piper.say(text, voice, speed)
        path = self.cache / "natur" / f"{_hash(voice, speed, text)}.npy"
        if not path.exists():
            _store(path, self._supertonic(text, voice, speed))
        return np.load(path)

    def _supertonic(self, text: str, voice: str, speed: float) -> np.ndarray:
        import sherpa_onnx

        from benchmarks.stt_eval import resample

        if self._natural is None:
            if self.supertonic is None:
                raise SystemExit("--supertonic fehlt")
            part = lambda name: str(self.supertonic / name)  # noqa: E731
            self._natural = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
                supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(
                    duration_predictor=part("duration_predictor.int8.onnx"), text_encoder=part("text_encoder.int8.onnx"),
                    vector_estimator=part("vector_estimator.int8.onnx"), vocoder=part("vocoder.int8.onnx"),
                    tts_json=part("tts.json"), unicode_indexer=part("unicode_indexer.bin"), voice_style=part("voice.bin")),
                num_threads=1, provider="cpu")))
        config = sherpa_onnx.GenerationConfig()
        config.sid, config.num_steps, config.speed, config.extra = ORDER.index(voice), 8, speed, {"lang": "de"}
        made = self._natural.generate(text, config)
        samples = resample(np.asarray(made.samples, dtype=np.float32), made.sample_rate)
        loud = np.flatnonzero(np.abs(samples) > 0.01 * float(np.max(np.abs(samples)) or 1))
        return samples[loud[0] : loud[-1] + 1] if loud.size else samples

    def recording(self, text: str, voice: str, speed: float, condition: str) -> tuple[bytes, float]:
        """What the board streams, and when the last word ends in it."""
        from benchmarks import stt_eval

        path = self.cache / "raum" / f"{_hash(voice, speed, text, condition)}.npz"
        if not path.exists():
            room = rooms()[condition]
            speech = self.say(text, voice, speed)
            others = [v for v in SPEAKERS if v != voice]
            talk = [self.say(t, others[i % len(others)], 1.0) for i, t in enumerate(TELEVISION)] if room.noise == "tv" else []
            seed = int(_hash("raum", voice, text, condition)[:8], 16)
            pcm = stt_eval.degrade(speech, room, np.random.default_rng(seed), talk, speech)
            # The impulse response rings on after the word; the word itself ends where the dry speech does.
            ring = max(0, int(room.rt60 * stt_eval.RATE) - 1)
            end = pcm.size - int(stt_eval.TAIL_S * stt_eval.RATE) - ring
            _store(path, pcm, end=end)
        with np.load(path) as kept:
            return kept["pcm"].tobytes(), int(kept["end"]) / 16000


def _hash(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:20]


def _store(path: Path, samples: np.ndarray, **more) -> None:
    """Whole or not at all: four parts may want the same file."""
    part = path.with_name(f"{path.stem}.{os.getpid()}{path.suffix}")
    np.savez_compressed(part, pcm=samples, **more) if path.suffix == ".npz" else np.save(part, samples)
    part.replace(path)


# ------------------------------------------------------------------ the house
class Board:
    """Takes every call of the board's client; opening the microphone is noted."""

    def __init__(self):
        self.asked = False

    async def execute_service(self, service, data):
        self.asked = True

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


@dataclass
class Turn:
    key: str
    group: str
    expect: str
    text: str
    condition: str
    voice: str
    persona: str
    heard: str = ""
    sent: list[str] = field(default_factory=list)
    reply: str = ""
    spoken: list[str] = field(default_factory=list)
    gemini: bool = False
    ok: bool = False
    wrong: bool = False
    why: str = ""
    remarks: list[str] = field(default_factory=list)
    follows_miss: bool = False
    pause: int | None = None
    ton: int | None = None
    hoeren: int = 0
    blick: int = 0
    denken: int = 0


class World:
    """The simulated house with one board in the living room."""

    def __init__(self, models: Path | None, clock: Clock):
        from google.genai import types

        from benchmarks import eval_house
        from jarvis.audio import wav
        from jarvis.audio.audioserver import Announcement
        from jarvis.voice.mics import Mic

        self.clock, self.eval_house = clock, eval_house
        self.house, self.area, self.sent = eval_house.build()
        house = self.house
        self.asked: list[str] = []
        world = self

        class Models:
            async def generate_content_stream(self, model, contents, config):
                world.asked.append("stream")

                async def stream():
                    await asyncio.sleep(0.8)
                    yield types.GenerateContentResponse(candidates=[types.Candidate(
                        content=types.Content(role="model", parts=[types.Part.from_text(text="[Antwort] Das beantworte ich gern.")]),
                        finish_reason=types.FinishReason.STOP)])
                return stream()

            async def generate_content(self, model, contents, config):
                world.asked.append("ganz")
                await asyncio.sleep(0.8)
                part = types.Part.from_text(text="Das beantworte ich gern.")
                return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))])

        client = SimpleNamespace(models=Models())
        client.aio = client
        house.brain._genai = lambda: client
        # Gates and the alarm take a yes only from a known voice. One person lives here and is always recognised.
        self.person = house.people.create("Bewohner", "sir", "")["id"]

        async def who(pcm):
            return self.person

        house.coordinator.who = who
        self.sounds: list[float] = []
        speech_say = house.speech.say

        async def say(text, *args, **kwargs):
            world.spoken.append(text)
            return await speech_say(text, *args, **kwargs)

        house.speech.say = say
        self.spoken: list[str] = []

        async def voice(payload):
            seconds = 0.3 + 0.065 * len(payload["text"])
            tone = (3000 * np.sin(np.arange(int(22050 * seconds)) * 0.1)).astype(np.int16)
            return wav.encode(wav.Pcm(tone, 22050))

        async def announce(targets, data):
            pcm = wav.decode(data)
            loop = asyncio.get_running_loop()
            result = Announcement("abnahme", {t[0] for t in targets})
            world.sounds.append(time.monotonic())
            result.began.set()
            loop.call_later(len(pcm.samples) / pcm.rate, result.finished.set)
            return result

        async def player_for(zone):
            return int(zone.details["playerid"]), None

        async def warm(zone):
            return None

        house.piper._post = voice
        house.audioserver.announce, house.audioserver.player_for, house.audioserver.warm = announce, player_for, warm
        self.mic = Mic("abnahme", "jarvis-mic-abnahme", "Mikrofon", "aa:bb:cc:dd:ee:ff", None, self.area.id, None, None)
        self.mic.client, self.mic.connected, self.mic.switch_key, self.mic.number_key = Board(), True, 1, 2
        self.mic.services = {"listen": object()}
        house.mics.mics[self.mic.id] = self.mic
        self.closed: float | None = None

        command = house.miniserver.command

        async def reported(uuid, cmd):
            """Gates and windows report where they are, which eval_house leaves out."""
            reply = await command(uuid, cmd)
            state = {"gate-gar": "s-gar", "gate-hof": "s-hof", "win-dach": "s-dach"}.get(uuid)
            if state and cmd in {"open", "close", "fullopen", "fullclose"}:
                house.miniserver.values[state] = float("open" in cmd)
            return reply

        house.miniserver.command = reported

        def send(mic, event, data=None):
            if event == "RUN_END" and world.closed is None:
                world.closed = time.monotonic()

        house.mics.send = send
        if models is not None:
            os.environ["JARVIS_MODELS_DIR"] = str(models)
            house.stt.models_dir = models
            house.stt.preload("kroko")
            if house.stt.kroko is None:
                raise SystemExit(f"Kroko fehlt unter {models}")
            from jarvis.voice import ear

            ear.prepare(house)

    async def fresh(self, persona: str) -> None:
        """Every conversation starts in the same house."""
        house = self.house
        await self.quiet(3)
        numbers, texts = self.eval_house.values()
        house.miniserver.values.update(numbers)
        house.miniserver.texts.update(texts)
        for timer in house.timers.list():
            house.timers.cancel(bereich_id=None, timer_id=timer["id"])
        for rule in house.agenda.list(None):
            house.agenda.remove(rule.id)
        house.db.execute("DELETE FROM list_items")
        house.feedback.close()  # Or it would take the reset for a lamp that does not react.
        coordinator = house.coordinator
        coordinator.interrupt(self.area.id)
        coordinator.sessions.pop(self.area.id, None)
        coordinator.runs.clear()
        coordinator._said.clear()
        house.speech._cuts.clear()
        if house.settings.get("assistant.persona") != persona:
            house.settings.update({"assistant.persona": persona})
        # More than a wait: whatever the last conversation left running (offers, "hat nicht reagiert") is over.
        await asyncio.sleep(30)
        coordinator.sessions.pop(self.area.id, None)
        self.spoken.clear()
        # The same minute of the same evening for every conversation. Only the running time moves on.
        Clock.origin = Clock.now
        self.mic.client.asked = False

    async def quiet(self, limit: float) -> None:
        coordinator = self.house.coordinator
        for _ in range(int(limit / 0.05)):
            session = coordinator.session(self.area.id)
            run = coordinator.runs.get(self.mic.id)
            if not session.busy and self.area.id not in coordinator.speaking and run is None:
                return
            await asyncio.sleep(0.05)

    async def hear(self, turn: Turn, pcm: bytes, end: float, first: bool) -> None:
        coordinator, clock = self.house.coordinator, self.clock
        if not first:
            await asyncio.sleep(1.2)  # Nobody answers while the last word still rings.
        session = coordinator.session(self.area.id)
        before = len(self.sent), len(self.asked), len(self.sounds), len(self.spoken)
        session.last_spoken = ""
        coordinator.last = None
        clock.cpu.clear()
        self.closed = None
        # Without the name only when the house itself opened the microphone.
        name = None if not first and self.mic.client.asked else turn.persona
        self.mic.client.asked = False
        self.mic.starts = getattr(self.mic, "starts", 0) + 1
        accepted = await coordinator.on_start(self.mic, "abnahme", name)
        if accepted != 0:
            turn.remarks.append("Mikrofon nicht angenommen")
        start = time.monotonic()
        tail = pcm[-32000:]
        cpu = time.process_time()
        for at in range(0, len(pcm) + 32000 * 12, CHUNK):
            await asyncio.sleep(max(0.0, start + (at + CHUNK) / 32000 - time.monotonic()))
            if self.closed is not None:
                break
            # The room goes on after the recording ends.
            piece = pcm[at : at + CHUNK] if at + CHUNK <= len(pcm) else tail[(at % (32000 - CHUNK)) & ~1 :][:CHUNK]
            coordinator.on_audio(self.mic, piece)
        for _ in range(2400):
            await asyncio.sleep(0.05)
            run = coordinator.runs.get(self.mic.id)
            if not session.busy and self.area.id not in coordinator.speaking and run is None and not self._working():
                break
        else:
            turn.remarks.append("Bereich bleibt belegt")
        total = time.process_time() - cpu
        turn.heard = str((coordinator.last or {}).get("text") or getattr(self.mic, "diag", {}).get("result", ""))
        turn.pause = round((self.closed - start - end) * 1000) if self.closed is not None else None
        turn.hoeren, turn.blick = round(clock.cpu["hoeren"] * 1000), round(clock.cpu["blick"] * 1000)
        turn.denken = round((total - sum(clock.cpu.values())) * 1000)
        if len(self.sounds) > before[2]:
            turn.ton = round((self.sounds[before[2]] - start - end) * 1000)
        self._collect(turn, before)

    def _working(self) -> bool:
        return any("voice" == (t.get_name() or "") for t in asyncio.all_tasks())

    async def read(self, turn: Turn) -> None:
        """The same sentence as text, for the limit of what recognition could reach."""
        from jarvis.voice.stt import polish

        coordinator = self.house.coordinator
        before = len(self.sent), len(self.asked), len(self.sounds), len(self.spoken)
        session = coordinator.session(self.area.id)
        cpu = time.process_time()
        try:
            reply, _ = await coordinator.handle_text(session, self.area, polish(turn.text), "de", self.person)
        except Exception as exc:  # noqa: BLE001  a crash is a result, not the end of the run
            reply = ""
            turn.remarks.append(f"Absturz {type(exc).__name__}: {exc}")
        turn.denken = round((time.process_time() - cpu) * 1000)
        turn.heard = turn.text
        if reply:
            self.spoken.append(reply)
        await asyncio.sleep(1.5)
        self._collect(turn, before)

    def _collect(self, turn: Turn, before: tuple) -> None:
        turn.sent = [f"{uuid} {cmd}" for uuid, cmd in self.sent[before[0] :]]
        turn.gemini = len(self.asked) > before[1]
        turn.spoken = self.spoken[before[3] :]
        turn.reply = " ".join(turn.spoken)
        judge(turn)

    def planned(self) -> int:
        return len(self.house.timers.list()) + len(self.house.agenda.list(None))


# ------------------------------------------------------------------ judgement
_FAMILIAR = re.compile(r"\b(?:du|dich|dir|dein\w*)\b", re.I)


def judge(turn: Turn) -> None:
    kind, _, rest = turn.expect.partition(":")
    rest = rest.strip()
    sent = set(turn.sent)
    if kind == "tu":
        wanted = [{o.strip() for o in part.split(" oder ")} for part in rest.split(";") if "~" not in part]
        allowed = {part.strip().removeprefix("~") for part in rest.split(";") if "~" in part}
        extra = {s for s in sent if s not in allowed and not any(s in options for options in wanted)}
        missing = [sorted(options)[0] for options in wanted if not options & sent]
        turn.wrong = bool(extra)
        turn.ok = not extra and not missing
        turn.why = "; ".join(filter(None, [f"zu viel {sorted(extra)}" if extra else "", f"fehlt {missing}" if missing else ""]))
    elif sent:
        turn.wrong, turn.why = True, f"geschaltet {sorted(sent)}"
    elif kind == "still":
        turn.ok = True
    elif kind == "offen":
        turn.ok, turn.why = turn.gemini, "" if turn.gemini else "nicht an Gemini"
    elif kind == "frag":
        turn.ok = "?" in turn.reply and not turn.gemini
        turn.why = "" if turn.ok else "keine Rückfrage"
    else:
        turn.ok = bool(turn.reply) and (not turn.gemini or rest == ".") and bool(re.search(rest, turn.reply, re.I | re.S))
        turn.why = "" if turn.ok else "an Gemini" if turn.gemini else "keine Antwort" if not turn.reply else "Antwort passt nicht"
    if turn.group != STILL:
        if not turn.reply:
            turn.remarks.append("stumm")
        if _FAMILIAR.search(turn.reply):
            turn.remarks.append("geduzt")
        if len(turn.reply.split()) > 40:
            turn.remarks.append("lang")
        if turn.persona == "friday" and re.search(r"\bSir\b|Jarvis", turn.reply):
            turn.remarks.append("Friday spricht wie Jarvis")


# ------------------------------------------------------------------ run
def plan(per: int, shard: tuple[int, int], only: str = "") -> list[tuple[int, list[Line], str]]:
    """(number of the conversation, its lines, condition). The parts together are exactly the whole."""
    jobs = []
    for index, lines in enumerate(talks()):
        if only and lines[0].group != only:
            continue
        step = len(CONDITIONS) / per if per else 1
        for name in dict.fromkeys(CONDITIONS[int(index * 3 + k * step) % len(CONDITIONS)] for k in range(per or len(CONDITIONS))):
            jobs.append((index, lines, name))
    return [job for n, job in enumerate(jobs) if n % shard[1] == shard[0] - 1]


async def run(args, clock: Clock) -> list[Turn]:
    world = World(None if args.text else args.models, clock)
    sound = None if args.text else Sound(args.models, args.supertonic, args.cache)
    turns: list[Turn] = []
    jobs = [(i, lines, "text") for i, lines in enumerate(talks()) if not args.group or lines[0].group == args.group] if args.text \
        else plan(args.per, args.shard, args.group)
    for count, (index, lines, condition) in enumerate(jobs, 1):
        persona = "friday" if index % 3 == 2 else "jarvis"
        voice, speed = SPEAKERS[index % len(SPEAKERS)], SPEEDS[(index // len(SPEAKERS)) % len(SPEEDS)]
        random.seed(_hash(index, condition))
        await world.fresh(persona)
        missed = False
        for place, line in enumerate(lines):
            turn = Turn(f"{line.number}/{condition}", line.group, line.expect, line.text, condition, voice, persona, follows_miss=missed)
            before = world.planned()
            if args.text:
                await world.read(turn)
            else:
                pcm, end = sound.recording(line.text, voice, speed, condition)
                await world.hear(turn, pcm, end, place == 0)
            if line.group == STILL and world.planned() > before:
                turn.ok, turn.wrong, turn.why = False, True, "vorgemerkt, ohne dass jemand darum bat"
            missed = missed or not turn.ok
            turns.append(turn)
        if count % 25 == 0:
            print(f"  {count}/{len(jobs)}", file=sys.stderr, flush=True)
    await world.house.brain.close()
    return turns


# ------------------------------------------------------------------ reports
def _quantile(values: list, q: float) -> int | None:
    values = sorted(v for v in values if v is not None)
    return round(values[min(len(values) - 1, int(len(values) * q))]) if values else None


def row(turns: list[dict]) -> dict:
    real = [t for t in turns if t["group"] != STILL]
    fair = [t for t in real if not t["follows_miss"]]
    orders = [t for t in fair if t["expect"].startswith("tu:")]
    asks = [t for t in fair if not t["expect"].startswith("tu:")]
    talk = [t for t in turns if t["group"] == STILL]

    def pct(rows):
        return round(100 * sum(t["ok"] for t in rows) / len(rows), 1) if rows else None

    spoken = [t for t in real if t["ton"] is not None]
    return {
        "n": len(turns), "Befehl %": pct(orders), "Frage %": pct(asks), "falsch": sum(t["wrong"] for t in real),
        "Gerede schaltet": sum(t["wrong"] for t in talk), "stumm": sum("stumm" in t["remarks"] for t in real),
        "pause": _quantile([t["pause"] for t in real], 0.5), "ton": _quantile([t["ton"] for t in spoken], 0.5),
        "ton95": _quantile([t["ton"] for t in spoken], 0.95), "hoeren": _quantile([t["hoeren"] for t in real], 0.5),
        "blick": _quantile([t["blick"] for t in real], 0.5), "blick95": _quantile([t["blick"] for t in real], 0.95),
        "denken": _quantile([t["denken"] for t in real], 0.5),
    }


def table(turns: list[dict], by: str = "condition") -> str:
    names = list(dict.fromkeys(t[by] for t in turns))
    if by == "condition":
        names = [c for c in (*CONDITIONS, "text") if c in names]
    rows = [(n, row([t for t in turns if t[by] == n])) for n in names] + [("gesamt", row(turns))]
    head = [by, *rows[0][1]]
    text = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(text + ["| " + " | ".join([n, *("" if v is None else str(v) for v in r.values())]) + " |" for n, r in rows])


def revision() -> str:
    """Which version was judged."""
    import subprocess

    done = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=HERE, capture_output=True, text=True, check=False)
    return done.stdout.strip() or "unbekannt"


def load(path: Path) -> list[dict]:
    """One file, or the parts of a folder."""
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    turns = [t for f in files for t in json.loads(f.read_text("utf-8"))["saetze"]]
    if len({t["key"] for t in turns}) != len(turns):
        raise SystemExit(f"{path}: Sätze kommen doppelt vor, liegen dort zwei Läufe?")
    return sorted(turns, key=lambda t: (int(t["key"].split("/")[0]), t["key"]))


def report(turns: list[dict], misses: bool) -> None:
    print(table(turns))
    print()
    print(table(turns, "group"))
    print("Anmerkungen:", dict(Counter(r.split(":")[0] for t in turns for r in t["remarks"])))
    bad = [t for t in turns if t["wrong"]]
    print(f"\nFalsch geschaltet: {len(bad)}")
    for t in bad:
        print("  !", describe(t))
    if misses:
        print("\nNicht erfüllt:")
        for t in turns:
            if not t["ok"] and not t["wrong"]:
                print("  -", describe(t))


def describe(t: dict) -> str:
    return f"[{t['key']} {t['persona']}{' Folge' if t['follows_miss'] else ''}] „{t['text']}“ gehört „{t['heard']}“: {t['why']} | {t['reply'][:140]}"


def compare(a: Path, b: Path) -> int:
    old, new = ({t["key"]: t for t in load(p)} for p in (a, b))
    both = [k for k in old if k in new]
    if any(old[k]["text"] != new[k]["text"] or old[k]["expect"] != new[k]["expect"] for k in both):
        raise SystemExit("Die beiden Läufe haben verschiedene Sätze oder Erwartungen.")
    if len(both) != len(old) or len(both) != len(new):
        print(f"Verglichen werden die {len(both)} gemeinsamen Aufnahmen ({len(old)} und {len(new)}).")
    # The follow-up of a sentence misheard in only one of the two runs says nothing. row() leaves those out by
    # itself, so both runs are given the same mark here.
    for k in both:
        old[k]["follows_miss"] = new[k]["follows_miss"] = old[k]["follows_miss"] or new[k]["follows_miss"]
    print(f"{a}\n{table([old[k] for k in both])}\n\n{b}\n{table([new[k] for k in both])}\n")
    worse = [k for k in both if new[k]["wrong"] and not old[k]["wrong"]]
    lost = [k for k in both if old[k]["ok"] and not new[k]["ok"] and k not in worse]
    mute = [k for k in both if "stumm" in new[k]["remarks"] and "stumm" not in old[k]["remarks"] and k not in worse and k not in lost]
    won = [k for k in both if new[k]["ok"] and not old[k]["ok"]]
    healed = [k for k in both if old[k]["wrong"] and not new[k]["wrong"]]
    for title, keys in (("NEU FALSCH GESCHALTET", worse), ("Verloren", lost), ("Neu stumm", mute)):
        print(f"{title}: {len(keys)}")
        for k in keys:
            print("  vorher ", describe(old[k]))
            print("  nachher", describe(new[k]))
    print(f"Gewonnen: {len(won)}, nicht mehr falsch geschaltet: {len(healed)}")
    for k in healed:
        print("  +", describe(old[k]))
    return 1 if worse else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", type=Path, default=os.environ.get("JARVIS_STT_MODELS"))
    parser.add_argument("--supertonic", type=Path, help="Ordner der Supertonic-Stimmen")
    parser.add_argument("--cache", type=Path, default=Path(os.environ.get("TMPDIR", "/tmp")) / "jarvis-abnahme")
    parser.add_argument("--per", type=int, default=3, help="Bedingungen je Gespräch, reihum; 0 = alle acht")
    parser.add_argument("--shard", default="1/1", help="Teil i von n, zum Beispiel 2/4")
    parser.add_argument("--group", default="", help="nur diese Gruppe")
    parser.add_argument("--text", action="store_true", help="ohne Ton: nur Verstehen und Antworten")
    parser.add_argument("--save", type=Path, help="Ordner für die Ergebnisse")
    parser.add_argument("--misses", action="store_true", help="auch zeigen, was nicht verstanden wurde")
    parser.add_argument("--bericht", type=Path, help="Tabelle eines gespeicherten Laufs")
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("VORHER", "NACHHER"))
    args = parser.parse_args()
    if args.compare:
        return compare(*args.compare)
    if args.bericht:
        report(load(args.bericht), args.misses)
        return 0
    if not args.text and not args.models:
        parser.error("--models oder JARVIS_STT_MODELS angeben")
    match = re.fullmatch(r"(\d+)/(\d+)", args.shard)
    if not match or not 1 <= int(match[1]) <= int(match[2]):
        parser.error("--shard i/n mit 1 <= i <= n")
    args.shard = int(match[1]), int(match[2])
    if args.models:
        args.models = Path(args.models).resolve()
    logging.disable(logging.WARNING)
    clock = Clock()
    clock.install()
    loop = clock.loop()
    asyncio.set_event_loop(loop)
    turns = [dataclasses.asdict(t) for t in loop.run_until_complete(run(args, clock))]
    if args.save:
        args.save.mkdir(parents=True, exist_ok=True)
        name = "text" if args.text else f"teil{args.shard[0]}von{args.shard[1]}"
        (args.save / f"{name}.json").write_text(json.dumps({"stand": revision(), "saetze": turns}, ensure_ascii=False, indent=1), "utf-8")
    report(turns, args.misses)
    sys.stdout.flush()
    os._exit(0)  # Native recognisers and the frozen clock do not take part in an orderly end.


if __name__ == "__main__":
    sys.exit(main())
