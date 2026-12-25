"""One complete day with Jarvis: spoken sentences go in at the microphone, answers come out as audio.

Every sentence is spoken by a German voice, streamed in real time into three simulated boards in three rooms at
once, and takes the whole way of the house: arbitration, end of speech, Kroko, routing, the simulated Miniserver,
the wording, the voice and a simulated Audioserver. Checked for each sentence: exactly the expected commands, a
spoken answer, the run ended and the room free again. Sentences the recognition got wrong are listed apart: they may
end in a question, never in a command nobody gave. Nothing reaches a real Miniserver, Audioserver or Google.

    cd jarvis
    python -m benchmarks.durchlauf --models /pfad/modelle            # about a minute
    python -m benchmarks.durchlauf --models /pfad/modelle --rounds 5 # longer, watches memory and tasks
    python -m benchmarks.durchlauf --models /pfad/modelle --uhr      # one room at a time, on a clock that counts work only

At the end the time from the last word to the first sound is taken apart: what the house was busy with, on average and in
the slowest sentences. With --uhr (see uhr.py) that also holds while other programs keep the computer busy.

The models directory holds kroko and the voices thorsten, kerstin and ramona (sherpa-onnx packages
vits-piper-de_DE-*); piper-tts speaks them.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import os
import re
import resource
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from benchmarks import uhr

GAIN = 2.0  # with --uhr: how much quicker the encoder and the voice are on four cores than on one
CHUNK = 1024  # bytes per packet of the board, 32 ms
VOICES = {"Wohnzimmer": "thorsten", "Küche": "kerstin", "Schlafzimmer": "ramona"}
# (sentence, commands sent or None, answer matches). "+" continues the conversation.
# "Gemini" marks an open question that has to reach the (simulated) model.
SCENES: dict[str, list[tuple[str, tuple[str, ...], str]]] = {
    "Wohnzimmer": [
        ("Mach das Licht an.", ("lc-wz plus",), "Licht"),
        ("Dimme das Licht auf fünfzig Prozent.", ("lc-wz/masterValue 50",), "50"),
        ("Fahr die Jalousien im Wohnzimmer runter.", ("jal-wzs FullDown", "jal-wzw FullDown"), "."),
        ("Wie warm ist es im Bad?", (), "22,8"),
        ("Öffne das Garagentor.", (), r"Stimme|\?"),
        ("Ja, bitte.", (), "Stimme|nichts offen"),
        ("Was ist siebzehn mal dreiundzwanzig?", (), "391"),
        ("Stelle einen Timer auf zehn Minuten.", (), "10 Minuten"),
        ("Warum ist der Himmel blau?", (), "Gemini"),
        ("Mach das Licht aus.", ("lc-wz changeTo/778",), "Licht"),
    ],
    "Küche": [
        ("Schalte das Licht in der Küche aus.", ("lc-kue changeTo/778",), "Küche"),
        ("Ist das Garagentor offen?", (), "zu|geschlossen"),
        ("Setze Milch und Butter auf die Einkaufsliste.", (), "Einkaufsliste|Butter"),
        ("Was steht auf der Einkaufsliste?", (), "Milch"),
        ("Wie viele Tage sind es noch bis Ostern?", (), "Tag"),
        ("Mach das Licht im Kinderzimmer an.", ("lc-kind plus",), "Kinderzimmer"),
        ("Mach das rückgängig.", ("lc-kind changeTo/778",), "."),
        ("Wer hat die Glühbirne erfunden?", (), "Gemini"),
        ("Wie hoch ist der Stromverbrauch?", (), "1,82"),
    ],
    "Schlafzimmer": [
        ("Mach den Rollladen im Schlafzimmer hoch.", ("jal-schlaf FullUp",), "."),
        ("Wecke mich morgen um halb sieben.", (), "6 Uhr 30|halb sieben|6:30"),
        ("Schalte das Licht im Bad und im Flur ein.", ("lc-bad plus", "lc-flur plus"), "."),
        ("Erzähl mir einen Witz.", (), "."),
        ("Stelle die Heizung im Schlafzimmer auf neunzehn Grad.", ("irc-schlaf setComfortTemperature/19.0",), "19"),
        ("Welche Fenster sind offen?", (), "Fenster"),
        ("Was ist die Hauptstadt von Australien?", (), "Gemini"),
        ("Schalte das Licht im Bad aus.", ("lc-bad changeTo/778",), "Bad"),
        ("Danke, das war alles.", (), ""),
    ],
}


def _plain(text: str) -> str:
    return re.sub(r"[^a-zäöüß0-9]", "", text.casefold())


class Voices:
    """The people and Jarvis himself."""

    def __init__(self, models: Path, cache: Path | None = None):
        self.models, self._tts, self.cache = models, {}, cache

    def recorded(self, text: str, voice: str) -> tuple[np.ndarray, int]:
        """The same recording in every run: the voices never say a sentence twice alike."""
        if self.cache is None:
            return self.say(text, voice)
        path = self.cache / f"{hashlib.sha256(f'{voice}|{text}'.encode()).hexdigest()[:24]}.npz"
        if not path.exists():
            samples, rate = self.say(text, voice)
            self.cache.mkdir(parents=True, exist_ok=True)
            np.savez(path, samples=samples, rate=rate)
        with np.load(path) as kept:
            return kept["samples"], int(kept["rate"])

    def say(self, text: str, voice: str) -> tuple[np.ndarray, int]:
        from piper import PiperVoice

        if voice not in self._tts:
            self._tts[voice] = PiperVoice.load(next((self.models / voice).glob("*.onnx")))
        chunks = list(self._tts[voice].synthesize(text))
        return np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32), chunks[0].sample_rate


def at_the_microphone(samples: np.ndarray, rate: int, rng: np.random.Generator) -> bytes:
    """Quiet speech over the hiss of a room, with the pause after the last word."""
    n = round(samples.size * 16000 / rate)
    spectrum = np.fft.rfft(samples)[: n // 2 + 1]
    speech = np.fft.irfft(np.pad(spectrum, (0, n // 2 + 1 - spectrum.size)), n) * (n / samples.size)
    speech *= 0.12 / max(1e-6, float(np.sqrt(np.mean(speech**2)))) * 0.6
    audio = np.concatenate([np.zeros(6400), speech, np.zeros(16000 * 4)])
    audio += rng.normal(0, 0.0025, audio.size)
    return (audio.clip(-1, 1) * 32767).astype("<i2").tobytes()


# The marks of a sentence (VoiceTrace) and what the house was busy with until each of them.
STEPS = {"look": "Pause bis zum ersten Hinhören", "decoded": "Kroko", "settled": "zweiter Blick", "end": "Warten auf das Satzende",
         "transcript": "Abschrift übernehmen", "sent": "Befehl bis zum Schalten", "answer": "Antwort formulieren", "tts": "Stimme",
         "playback_started": "Übergabe an den Audioserver"}


def taken_apart(trace, speech_end: float, sent_at: float | None) -> dict[str, float]:
    """Where the milliseconds between the last word and the first sound went."""
    times = [(s["stage"], trace.started + s["ms"] / 1000) for s in trace.stages]
    known = [(stage, at) for stage, at in times if stage in STEPS]
    if sent_at is not None:
        known.append(("sent", sent_at))
    # An attempt in an earlier pause was dropped. Only the last one counts.
    looks = [at for stage, at in known if stage == "look"]
    known = sorted(((stage, at) for stage, at in known if stage not in ("look", "decoded", "settled") or at >= looks[-1]), key=lambda k: k[1])
    steps, now = dict.fromkeys(STEPS.values(), 0.0), speech_end
    for stage, at in known:
        if at > now:
            steps[STEPS[stage]] += (at - now) * 1000
            now = at
        if stage == "playback_started":
            break
    return steps


class Boardless:
    """Takes every call of the board's client and answers nothing."""

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


async def run(models: Path, rounds: int, clock: bool = False, cache: Path | None = None, details: bool = False) -> int:
    from google.genai import types

    from benchmarks import eval_house
    from jarvis.audio import wav
    from jarvis.audio.audioserver import Announcement
    from jarvis.voice import ear
    from jarvis.voice.arbitration import Phase
    from jarvis.voice.mics import Mic

    base = eval_house.structure

    def structure():
        data = base()
        for player, (key, room) in enumerate((("kue", "r-kue"), ("schlaf", "r-schlaf")), start=4):
            data["controls"][f"zone-{key}"] = {
                "name": f"Audio {key}", "type": "AudioZoneV2", "uuidAction": f"zone-{key}", "room": room,
                "details": {"playerid": player, "server": "ms-audio"}, "states": {"volume": f"s-zone-{key}"}}
        return data

    eval_house.structure = structure
    house, living, sent = eval_house.build()
    os.environ["JARVIS_MODELS_DIR"] = str(models)
    house.stt.models_dir = models
    voices = Voices(models, cache)
    problems: list[str] = []
    errors = Counter()

    class Watch(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.ERROR or record.exc_info:
                errors[record.getMessage()[:160]] += 1

    logging.getLogger().addHandler(Watch())
    asyncio.get_running_loop().set_exception_handler(lambda loop, c: errors.update([str(c.get("exception") or c["message"])[:160]]))

    asked: list[str] = []

    class Models:
        async def generate_content_stream(self, model, contents, config):
            asked.append(model)

            async def stream():
                yield types.GenerateContentResponse(candidates=[types.Candidate(
                    content=types.Content(role="model", parts=[types.Part.from_text(text="[Antwort] Das sagt Ihnen Gemini, Sir.")]),
                    finish_reason=types.FinishReason.STOP)])
            return stream()

        async def generate_content(self, model, contents, config):
            asked.append(model)
            part = types.Part.from_text(text="Das sagt Ihnen Gemini, Sir.")
            return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))])

    client = SimpleNamespace(models=Models())
    client.aio = client
    house.brain._genai = lambda: client

    # Jarvis' voice and the Audioserver.
    speaking = asyncio.Lock()

    async def piper(payload):
        async with speaking:
            samples, rate = await asyncio.to_thread(speak, payload["text"], "thorsten")
        return wav.encode(wav.Pcm((samples.clip(-1, 1) * 32767).astype(np.int16), rate))

    heard: dict[int, list[tuple[float, float]]] = {3: [], 4: [], 5: []}

    async def announce(targets, data):
        pcm = wav.decode(data)
        for player, *_ in targets:
            heard[player].append((time.monotonic(), len(pcm.samples) / pcm.rate))
        result = Announcement("durchlauf", {t[0] for t in targets})
        result.began.set()
        asyncio.get_running_loop().call_later(0.25, result.finished.set)
        return result

    async def player_for(zone):
        return int(zone.details["playerid"]), None

    async def warm(zone):
        return None

    async def upload(targets, data):
        return None

    house.piper._post = piper
    house.audioserver.preload = upload
    house.audioserver.announce, house.audioserver.player_for, house.audioserver.warm = announce, player_for, warm

    loop = asyncio.get_running_loop()
    speak = voices.say
    if clock:
        house.stt._threads = lambda: 1
    house.stt.preload("kroko")
    if clock:
        house.stt.kroko.encode = uhr.shared(house.stt.kroko.encode, GAIN)
        speak = uhr.shared(speak, GAIN)
    await piper({"text": "Bereit."})  # as after every start
    order = house.miniserver.command
    sent_at: list[float] = []

    async def command(uuid, cmd):
        sent_at.append(time.monotonic())
        return await order(uuid, cmd)

    house.miniserver.command = command
    rng = np.random.default_rng(7)
    recordings = {}
    for room, lines in SCENES.items():
        for text, *_ in lines:
            samples, rate = await loop.run_in_executor(None, voices.recorded, text, VOICES[room])
            recordings[room, text] = at_the_microphone(samples, rate, rng)

    entries = {e.name: e for e in house.catalog.entries()}
    ended: dict[str, asyncio.Event] = {}
    house.mics.send = lambda mic, event, data=None: ended[mic.id].set() if event == "RUN_END" else None
    waits: list[tuple[float, str, dict[str, float]]] = []
    switched: list[float] = []
    misheard: list[str] = []
    count = 0

    areas = {}
    for room in SCENES:
        area = living
        if room != "Wohnzimmer":
            main = entries[f"Lichtsteuerung {room}"]
            zone = "zone-kue" if room == "Küche" else "zone-schlaf"
            known = next((a for a in house.areas.list() if a.name == room), None) or house.areas.create(room)
            area = house.areas.update(known.id, rooms=[room], main_light=main.short_id, zone_uuid=zone)
        areas[room] = area
    await asyncio.to_thread(ear.prepare, house)  # as after every start and every change of the house

    async def room_day(room: str, player: int) -> None:
        nonlocal count
        area = areas[room]
        mic = house.mics.mics.get(room)
        if mic is None:
            mic = Mic(room, f"jarvis-mic-{room}", f"Mikrofon {room}", "aa:bb:cc:dd:ee:ff", None, area.id, None, None)
            mic.client, mic.connected, mic.switch_key, mic.number_key = Boardless(), True, 1, 2
            house.mics.mics[mic.id] = mic
        session = house.coordinator.session(area.id)
        for text, commands, answer in SCENES[room]:
            count += 1
            ended[mic.id] = asyncio.Event()
            pcm = recordings[room, text]
            before, spoken_before, asked_before = len(sent), len(heard[player]), len(asked)
            session.last_spoken = ""
            if await house.coordinator.on_start(mic, "gespräch", "jarvis") != 0:
                problems.append(f"{room}: „{text}“ wurde nicht angenommen ({session.phase.value})")
                await asyncio.sleep(1)
                continue
            start = time.monotonic()
            speech_end = start + (len(pcm) - 128000) / 32000
            for at in range(0, len(pcm), CHUNK):
                await asyncio.sleep(max(0.0, start + (at + CHUNK) / 32000 - time.monotonic()))
                house.coordinator.on_audio(mic, pcm[at:at + CHUNK])
                if ended[mic.id].is_set():
                    break
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and (session.busy or area.id in house.coordinator.speaking or not ended[mic.id].is_set()):
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.1)
            if session.busy or not ended[mic.id].is_set():
                problems.append(f"{room}: nach „{text}“ nicht wieder frei ({session.phase.value})")
            mine = {"Wohnzimmer": ("lc-wz", "jal-wz", "gate", "irc-wz"), "Küche": ("lc-kue", "lc-kind"), "Schlafzimmer": ("jal-schlaf", "irc-schlaf", "lc-schlaf", "lc-bad")}[room]
            got = [f"{uuid} {cmd}" for uuid, cmd in sent[before:]]
            # The other rooms talk at the same time: their commands are theirs.
            others = {c for r, lines in SCENES.items() if r != room for _t, cs, _a in lines for c in cs}
            wrong = [c for c in got if c not in commands and (c.startswith(mine) or c not in others)]
            missing = [c for c in commands if c not in got]
            said = session.last_spoken
            understood = str(session.route.get("text") or "nichts")
            heard_right = _plain(understood) == _plain(text)
            if wrong or missing or (answer and not re.search(answer, said, re.I)):
                line = f"{room}: „{text}“ verstanden als „{understood}“, gesendet {got}, Antwort „{said}“"
                # A misheard sentence may lead to a question or to Gemini, but never to a command nobody gave.
                (problems if heard_right or wrong else misheard).append(line)
            if answer == "Gemini" and heard_right and len(asked) == asked_before:
                problems.append(f"{room}: „{text}“ hat Gemini nicht erreicht")
            if answer and len(heard[player]) == spoken_before:
                trace = next((t for t in reversed(house.coordinator.traces) if t.station == mic.id), None)
                notes = [e["title"] for e in house.events.recent(6)]
                problems.append(f"{room}: auf „{text}“ war nichts zu hören. {vars(trace) if trace else ''} {notes}")
            elif answer:
                first = next((at for (uuid, cmd), at in zip(sent[before:], sent_at[before:]) if f"{uuid} {cmd}" in commands), None)
                trace = next(t for t in reversed(house.coordinator.traces) if t.station == mic.id and any(s["stage"] == "playback_started" for s in t.stages))
                waits.append((heard[player][spoken_before][0] - speech_end, text, taken_apart(trace, speech_end, first)))
                if first is not None:
                    switched.append(first - speech_end)
            await asyncio.sleep(0.3)

    memory = []
    tasks = []
    for number in range(rounds):
        days = [room_day(room, player) for room, player in zip(SCENES, heard)]
        if clock:
            for day in days:
                await day
        else:
            await asyncio.gather(*days)
        for timer in house.timers.list():
            house.timers.cancel(bereich_id=None, timer_id=timer["id"])
        for rule in house.agenda.list(None):
            house.agenda.remove(rule.id)
        for area in house.areas.list():
            house.coordinator.session(area.id).reset()
        await asyncio.sleep(0.5)
        memory.append(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
        tasks.append(len(asyncio.all_tasks()))
        print(f"Runde {number + 1}: {count} Sätze, {len(problems)} Probleme, {memory[-1]} MiB, {tasks[-1]} Aufgaben", flush=True)
    idle = all(house.coordinator.session(a.id).phase in (Phase.IDLE, Phase.FOLLOWUP) for a in house.areas.list())
    if not idle:
        problems.append("Am Ende ist nicht jeder Bereich frei")
    problems += [f"Fehler im Protokoll ({n}x): {text}" for text, n in errors.items()]
    for line in problems:
        print("  -", line)
    print(f"Verhört, ohne Folgen: {len(misheard)} von {count}")
    for line in misheard:
        print("  ~", line)
    waits.sort(key=lambda w: w[0])
    if waits:
        slowest = waits[int(len(waits) * 0.8):]
        print(f"Satzende bis erster Ton: Median {waits[len(waits) // 2][0] * 1000:.0f} ms, 95 % unter {waits[int(len(waits) * 0.95) - 1][0] * 1000:.0f} ms")
        if switched:
            print(f"Satzende bis zum Schalten: Median {np.median(switched) * 1000:.0f} ms, höchstens {max(switched) * 1000:.0f} ms")
        print(f"{'Mittel in ms':32}{'alle':>7}{'langsamstes Fünftel':>21}")
        for step in STEPS.values():
            print(f"{step:32}{np.mean([w[2][step] for w in waits]):7.0f}{np.mean([w[2][step] for w in slowest]):21.0f}")
        for wait, text, steps in reversed(waits) if details else slowest[::-1]:
            print(f"  {wait * 1000:6.0f}  {text}  " + ", ".join(f"{k} {v:.0f}" for k, v in steps.items() if v >= 20))
    print("FEHLERFREI" if not problems else f"{len(problems)} PROBLEME")
    await house.stop()
    return bool(problems)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", type=Path, default=os.environ.get("JARVIS_STT_MODELS"), required="JARVIS_STT_MODELS" not in os.environ)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--uhr", action="store_true", help="count processor time instead of the time on the wall, one room at a time")
    parser.add_argument("--langsamer", type=float, default=1.0, help="with --uhr: how much slower the server is than this computer")
    parser.add_argument("--cache", type=Path, help="keep the spoken sentences here, so that two runs hear the same")
    parser.add_argument("--alle", action="store_true", help="show every sentence, not only the slowest")
    args = parser.parse_args()
    loop = uhr.install(args.langsamer) if args.uhr else asyncio.new_event_loop()
    sys.exit(loop.run_until_complete(run(args.models.resolve(), args.rounds, args.uhr, args.cache, args.alle)))
