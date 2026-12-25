"""Is the sentence over? Sentences with pauses for thought, slow speakers and orders that go on after a breath.

Every sentence is streamed into a simulated board, on a clock that skips the waiting (uhr.py), and runs through the real
end of speech, recognition and routing against the simulated house. Counted: sentences that were cut off before their last
word, commands that the whole sentence would not have given, and the time from the last word to the end of the recording.

    cd jarvis
    python -m benchmarks.satzende --models /pfad/modelle                 # the part for tuning
    python -m benchmarks.satzende --models /pfad/modelle --teil halt     # other sentences, other voices
    python -m benchmarks.satzende --models /pfad/modelle --kurz          # short questions against coughs, clicks and scraps
    python -m benchmarks.satzende --models /pfad/modelle --lesung /pfad/fleurs/de_de   # people reading aloud

"…" marks the pause. It is cut out exactly: what a voice leaves silent at the edges of its words is removed first.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from benchmarks import uhr
from benchmarks.durchlauf import CHUNK, GAIN, Boardless, Voices

PAUSES = (350, 500, 650, 850, 1100)
SETS = {
    # dev: for tuning. halt: looked at once, two pauses were lengthened afterwards.
    "dev": (("thorsten", "kerstin"), {
        "ganz": ["Mach das Licht im Wohnzimmer aus.", "Licht an.", "Fahr die Jalousien runter.", "Stelle einen Timer auf zehn Minuten.",
                 "Wie warm ist es im Bad?", "Ist das Garagentor offen?", "Dimme das Licht auf dreißig Prozent.", "Wie spät ist es?",
                 "Wer hat das Telefon erfunden?", "Setze Milch auf die Einkaufsliste."],
        "Denkpause": ["Mach das Licht … im Wohnzimmer aus.", "Stell den Timer auf … zehn Minuten.", "Schalte bitte das Licht in der … Küche ein.",
                      "Dimme das Licht auf … dreißig Prozent.", "Wie warm ist es … im Schlafzimmer?", "Fahr die Rollos … im Schlafzimmer runter.",
                      "Stelle die Heizung im Bad auf … zweiundzwanzig Grad.", "Setze Milch, Butter und … Eier auf die Einkaufsliste.",
                      "Was ist die Hauptstadt von … Norwegen?", "Erinnere mich in zehn Minuten an … die Wäsche."],
        "geht weiter": ["Mach das Licht aus … und die Jalousien runter.", "Mach das Licht an … im Bad.", "Schalte das Licht in der Küche aus … und im Flur.",
                        "Licht im Bad an … und im Flur aus.", "Wie warm ist es im Bad … und im Schlafzimmer?"],
    }),
    "halt": (("eva", "ramona", "karlsson"), {
        "ganz": ["Schalte das Licht in der Küche an.", "Mach das Licht aus.", "Mach die Rollos im Schlafzimmer zu.", "Erinnere mich in fünf Minuten an den Herd.",
                 "Wie warm ist es im Schlafzimmer?", "Welche Fenster sind offen?", "Stell das Licht auf achtzig Prozent.", "Welcher Tag ist heute?",
                 "Warum ist der Himmel blau?", "Was steht auf der Einkaufsliste?"],
        "Denkpause": ["Schalte im … Bad das Licht an.", "Mach mal bitte … das Licht im Flur aus.", "Stelle einen Timer … auf fünf Minuten.",
                      "Fahr die Jalousie auf … fünfzig Prozent.", "Mach es im Schlafzimmer … etwas wärmer.", "Ist im Bad … noch ein Fenster offen?",
                      "Mach im Kinderzimmer das … Licht an.", "Weck mich morgen um … sieben Uhr.", "Wie wird morgen … das Wetter in Berlin?",
                      "Schreib Brot und … Käse auf die Einkaufsliste."],
        "geht weiter": ["Mach das Licht im Flur an … und im Bad auch.", "Fahr die Rollos runter … im Schlafzimmer.", "Mach das Licht aus … im Kinderzimmer.",
                        "Licht in der Küche an … und die Heizung auf einundzwanzig Grad.", "Mach das Licht an … aber nur in der Küche."],
    }),
    # Written and recorded after the pauses had been set with the help of the other two.
    "frisch": (("miro-high", "dii-high", "pavoque-low"), {
        "ganz": ["Schalte das Licht im Bad aus.", "Licht im Flur an.", "Mach die Jalousien im Wohnzimmer hoch.", "Stell einen Timer auf acht Minuten.",
                 "Wie warm ist es in der Küche?", "Ist noch ein Fenster offen?", "Mach das Licht auf fünfzig Prozent.", "Wie viel Uhr ist es?",
                 "Wer hat Amerika entdeckt?", "Stelle die Heizung im Bad auf zwanzig Grad."],
        "Denkpause": ["Schalte das Licht … in der Küche aus.", "Fahr die Rollos im Schlafzimmer auf … dreißig Prozent.", "Kannst du bitte im … Flur das Licht anmachen?",
                      "Stelle die Heizung im Wohnzimmer … auf einundzwanzig Grad.", "Dimme das Licht im Bad … auf zwanzig Prozent.",
                      "Erinnere mich morgen um neun an … den Zahnarzt.", "Wie hoch ist der … Eiffelturm?", "Setze Zucker und … Mehl auf die Einkaufsliste.",
                      "Mach im Schlafzimmer die … Jalousien runter.", "Wie lange läuft mein … Timer noch?"],
        "geht weiter": ["Mach das Licht im Bad aus … und im Flur an.", "Mach die Jalousien runter … und das Licht an.", "Schalte das Licht an … im Schlafzimmer.",
                        "Licht aus … in der Küche.", "Wie warm ist es in der Küche … und im Bad?"],
    }),
}


# Said quickly after "Jarvis", two and four metres away. Every one of them deserves an answer.
SHORT = {"dev": ["Wie alt ist Goethe?", "Wer ist der Papst?", "Was ist ein Quark?", "Wie hoch ist der Eiffelturm?", "Was kostet Gold?", "Wo liegt Oslo?",
                 "Wie geht es dir?", "Wann war Ostern?"],
         "halt": ["Wer war Mozart?", "Wie tief ist der Bodensee?", "Was heißt Danke auf Spanisch?", "Wo steht der Dom?", "Wie schnell ist Licht?", "Warum bellt ein Hund?",
                  "Was isst ein Igel?", "Wann blüht der Flieder?"]}
# What a television says while the board listens. Only a moment of it stands out from the room.
SCRAPS = {"dev": ["Und dann hat er gesagt, dass er morgen kommt.", "Das Wetter bleibt in den nächsten Tagen kühl.", "Sie hören die Nachrichten um acht.",
                  "Wissen Sie, was das für die Familie bedeutet, wenn er wiederkommt?", "Wie es weitergeht, ist noch offen."],
          "halt": ["Der Minister wollte sich dazu nicht äußern.", "Aber ich habe dir doch alles erzählt.", "In der zweiten Halbzeit fiel kein Tor mehr.",
                   "Was das kostet, wollte niemand sagen, aber wer zahlt am Ende die Rechnung?", "Wo er gerade ist, weiß keiner so genau."]}


def short(part: str, models: Path, cache: Path | None):
    """("Frage" or a kind of noise, words, voice, recording). A board that woke streams all of them."""
    from benchmarks.stt_eval import Room, degrade

    voices, names = Voices(models, cache), SETS[part][0]
    rooms = {"2 m": Room(0.4, 3, 25, level=-28), "4 m": Room(0.6, -3, 20, level=-33), "2 m, leise": Room(0.4, 3, 18, level=-42),
             "2 m, sehr leise": Room(0.4, 3, 18, level=-47)}
    rng = np.random.default_rng(5 if part == "dev" else 6)
    silence = np.zeros(1600)

    def heard(x, room):
        return degrade(x, rooms[room], rng, [], silence).tobytes()

    for n, text in enumerate(SHORT[part]):
        for voice in names:
            for first in ("", "Jarvis, "):
                x = bare(*voices.recorded(first + text, voice))
                for room in rooms:
                    for pace in (0.8, 0.6):
                        yield "Frage", first + text, voice, heard(slower(x, pace), room)
    for n in range(60):
        room = list(rooms)[n % len(rooms)]
        t = np.arange(int(rng.uniform(0.12, 0.35) * 16000)) / 16000
        burst = rng.standard_normal(t.size) * np.exp(-t / rng.uniform(0.03, 0.09))
        rough = np.convolve(burst, np.hanning(24), "same") * (1 + 0.6 * np.sin(2 * np.pi * rng.uniform(90, 180) * t))
        yield "Husten", "", "", heard(np.concatenate([rough, np.zeros(1500), rough * 0.7]), room)
        click = np.zeros(800)
        click[: 60] = rng.standard_normal(60)
        yield "Klicken", "", "", heard(np.concatenate([click] * int(rng.integers(1, 5))), room)
        name = bare(*voices.recorded("Jarvis.", names[n % len(names)]))
        yield "Rest von Jarvis", "", "", heard(name[-int(rng.uniform(0.12, 0.45) * 16000):], room)
        scrap = SCRAPS[part][n % len(SCRAPS[part])]
        x = bare(*voices.recorded(scrap, names[n % len(names)]))
        at = int(rng.integers(0, max(1, x.size - 14000)))
        yield "Fernsehfetzen", scrap, "", heard(x[at: at + int(rng.uniform(0.25, 0.85) * 16000)], room)


def bare(samples: np.ndarray, rate: int) -> np.ndarray:
    """Without the silence before the first and after the last sound, at 16 kHz."""
    n = round(samples.size * 16000 / rate)
    spectrum = np.fft.rfft(samples)[: n // 2 + 1]
    x = np.fft.irfft(np.pad(spectrum, (0, n // 2 + 1 - spectrum.size)), n) * (n / samples.size)
    loud = np.flatnonzero(np.abs(x) > 0.05 * np.abs(x).max())
    return x[loud[0]: loud[-1] + 1]


def slower(x: np.ndarray, by: float) -> np.ndarray:
    """The same voice, speaking more slowly: overlapping pieces laid further apart where they fit best."""
    size, hop = 640, 320
    window = np.hanning(size)
    out, weight = np.zeros(int(x.size * by) + 2 * size), np.zeros(int(x.size * by) + 2 * size)
    at, last = 0, None
    while (source := int(at / by)) + size + 160 < x.size:
        if last is not None:
            tries = range(max(0, source - 160), source + 160, 8)
            source = max(tries, key=lambda s: float(np.dot(x[s:s + hop], last)))
        out[at:at + size] += x[source:source + size] * window
        weight[at:at + size] += window
        last = x[source + hop:source + hop + hop]
        if last.size < hop:
            break
        at += hop
    return out[: at + size] / np.maximum(weight[: at + size], 0.1)


def stream(pieces: list[np.ndarray], pause_ms: int, rng: np.random.Generator) -> tuple[bytes, float, float]:
    """The recording, where its last word ends, and where the first pause begins, in seconds."""
    level = 0.072 / max(1e-6, float(np.sqrt(np.mean(np.concatenate(pieces) ** 2))))
    parts = [np.zeros(6400)]
    for n, piece in enumerate(pieces):
        parts += [np.zeros(pause_ms * 16)] * bool(n) + [piece * level]
    end = sum(p.size for p in parts) / 16000
    audio = np.concatenate([*parts, np.zeros(16000 * 3)])
    audio += rng.normal(0, 0.0025, audio.size)
    return (audio.clip(-1, 1) * 32767).astype("<i2").tobytes(), end, (parts[0].size + pieces[0].size) / 16000


def recording(path: Path) -> np.ndarray:
    """A 16 kHz recording. FLEURS stores floating point numbers, which the wave module does not read."""
    raw, at, kind = path.read_bytes(), 12, 1
    while at < len(raw):
        name, size = raw[at : at + 4], int.from_bytes(raw[at + 4 : at + 8], "little")
        if name == b"fmt ":
            kind = int.from_bytes(raw[at + 8 : at + 10], "little")
        elif name == b"data":
            x = raw[at + 8 : at + 8 + size]
            return np.frombuffer(x, "<f4").astype(np.float64) if kind == 3 else np.frombuffer(x, "<i2") / 32768
        at += 8 + size + size % 2
    raise ValueError(f"{path}: keine Aufnahme")


def cases(part: str, models: Path, cache: Path | None, reading: Path | None, count: int):
    """(kind, sentence, voice, recording, end in seconds)"""
    rng = np.random.default_rng(11)
    if reading is not None:
        with (reading / f"{'dev' if part == 'dev' else 'test'}.tsv").open(encoding="utf-8") as lines:
            rows = [r for r in csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE) if int(r[5]) < 16000 * 11]
        found = {p.name: p for p in reading.rglob("*.wav")}
        rows = [r for r in rows if r[1] in found]
        for row in rows[:: max(1, len(rows) // count)][:count]:
            yield ("vorgelesen", row[2], "Mensch", *stream([bare(recording(found[row[1]]), 16000)], 0, rng)[:2])
        return
    names, groups = SETS[part]
    voices = Voices(models, cache)
    turn = 0
    for kind, sentences in groups.items():
        for text in sentences:
            for number in range(len(names) if kind == "ganz" else 3):
                voice, turn = names[(turn + number) % len(names)], turn + 1
                pieces = [bare(*voices.recorded(p.strip() if p.strip()[-1] in ".?" else p.strip() + ",", voice)) for p in text.split("…")]
                if kind == "ganz":
                    yield (kind, text, voice, *stream(pieces, 0, rng)[:2])
                    yield ("langsam", text, voice, *stream([slower(p, 1.4) for p in pieces], 0, rng)[:2])
                    continue
                pause = PAUSES[turn % len(PAUSES)]
                yield (f"{kind} {pause}", text, voice, *stream(pieces, pause, rng)[:2])


async def run(args) -> int:
    from benchmarks import eval_house
    from jarvis.voice import ear
    from jarvis.voice.mics import Mic

    import os
    house, area, sent = eval_house.build()
    os.environ["JARVIS_MODELS_DIR"] = str(args.models)
    house.stt.models_dir = args.models
    house.stt._threads = lambda: 1
    house.stt.preload("kroko")
    house.stt.kroko.encode = uhr.shared(house.stt.kroko.encode, GAIN)
    await asyncio.to_thread(ear.prepare, house)
    for change in args.set:
        key, value = change.split("=")
        house.settings.update({key: int(value) if value.isdigit() else value == "true"})

    async def answer(turn, history):
        return "Das sagt Ihnen Gemini.", history

    async def say(text, lang, areas, linger=True):
        said.append(text)
        return True

    async def nothing(*_, **__):
        return None

    said: list[str] = []
    looks = [0]
    house.brain.answer, house.speech.say, house.audioserver.warm = answer, say, nothing
    house.brain.prewarm = lambda: None
    house.speech.prepare = lambda *_: None
    if args.kurz:
        return await answered(args, house, area, said, sent)
    look = house.stt.transcribe

    def counted(*a, **k):
        looks[0] += 1
        return look(*a, **k)

    house.stt.transcribe = counted
    mic = Mic("m", "jarvis-mic-m", "Mikrofon", "aa:bb:cc:dd:ee:ff", None, area.id, None, None)
    mic.client, mic.connected, mic.switch_key, mic.number_key = Boardless(), True, 1, 2
    house.mics.mics[mic.id] = mic
    ended: list[float] = []
    house.mics.send = lambda _mic, event, data=None: ended.append(time.monotonic()) if event == "RUN_END" else None
    session = house.coordinator.session(area.id)
    rows = defaultdict(list)
    start_values = dict(house.miniserver.values), dict(house.miniserver.texts)
    for kind, text, voice, pcm, end in list(cases(args.teil, args.models, args.cache, args.lesung, args.zahl))[args.ab::args.schritt]:
        house.miniserver.values.update(start_values[0])
        house.miniserver.texts.update(start_values[1])
        whole = text.replace("… ", "")
        meant = {} if args.lesung else set((await asyncio.to_thread(house.judge.ask, [whole.strip(" .?")], area))[0].orders)
        session.reset()
        session.last_order = None
        sent.clear(), ended.clear(), said.clear()
        looks[0] = 0
        await asyncio.to_thread(house.judge.prepare)
        assert await house.coordinator.on_start(mic, "g", "jarvis") == 0
        start = time.monotonic()
        for at in range(0, len(pcm), CHUNK):
            await asyncio.sleep(max(0.0, start + (at + CHUNK) / 32000 - time.monotonic()))
            house.coordinator.on_audio(mic, pcm[at:at + CHUNK])
            if ended:
                break
        for _ in range(200):
            if not session.busy:
                break
            await asyncio.sleep(0.05)
        after = ((ended[0] if ended else time.monotonic()) - start - end) * 1000
        wrong = [c for c in sent if c not in meant]
        rows[kind].append((after, bool(wrong), looks[0]))
        if after < 0 or wrong or args.alle:
            print(f"  {kind:18} {after:6.0f} ms {'ABGESCHNITTEN ' if after < 0 else ''}{'FALSCH ' + str(wrong) if wrong else ''} {voice}: „{text}“ -> „{session.route.get('text', '')}“ {said[-1:]}", flush=True)
    print(f"{'':20}{'Sätze':>6}{'abgeschnitten':>15}{'falsch geschaltet':>19}{'Ende nach (Median)':>20}{'p95':>7}{'Hinhören je Satz':>18}")
    for kind, found in [*sorted(rows.items()), ("zusammen", [r for found in rows.values() for r in found])]:
        kept = sorted(r[0] for r in found if r[0] >= 0) or [0]
        print(f"{kind:20}{len(found):6}{sum(r[0] < 0 for r in found):15}{sum(r[1] for r in found):19}{kept[len(kept) // 2]:20.0f}{kept[int(len(kept) * 0.95) if len(kept) > 20 else -1]:7.0f}{np.mean([r[2] for r in found]):18.1f}")
    await house.stop()
    return 0


def voiced_ms(pcm: bytes, level: int) -> int:
    from jarvis.voice.vad import FRAME_BYTES, Endpointer, VadConfig

    ep = Endpointer(VadConfig.for_noise_filter(level))
    for at in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES):
        if ep.feed(pcm[at:at + FRAME_BYTES]) != "continue":
            break
    return ep.speech_ms


async def answered(args, house, area, said, sent) -> int:
    """How many short questions get an answer, and how much noise does."""
    from jarvis.voice import ear
    from jarvis.voice.coordinator import MIN_COMMAND_MS
    from jarvis.voice.mics import Mic

    mic = Mic("m", "jarvis-mic-m", "Mikrofon", "aa:bb:cc:dd:ee:ff", None, area.id, None, None)
    mic.client, mic.connected, mic.switch_key, mic.number_key = Boardless(), True, 1, 2
    house.mics.mics[mic.id] = mic
    ended: list[bool] = []
    house.mics.send = lambda _mic, event, data=None: ended.append(True) if event == "RUN_END" else None
    session, found = house.coordinator.session(area.id), defaultdict(list)
    settle, plainly = ear.settle, []

    async def noted(house_, area_id, transcript, *rest, **more):
        plainly.append((transcript.text, round(transcript.confidence, 2)))
        return await settle(house_, area_id, transcript, *rest, **more)

    ear.settle = noted
    level = int(house.settings.get("mic.noise_filter"))
    everything = list(short(args.teil, args.models, args.cache))
    # Only what hardly stands out from the room is in question here. The detector alone tells quickly.
    lengths = [voiced_ms(case[3], level) for case in everything]
    quiet = [(kind + (" (0 ms)" if not ms else ""), *rest) for (kind, *rest), ms in zip(everything, lengths) if ms < MIN_COMMAND_MS]
    print(f"{len(quiet)} von {len(everything)} Aufnahmen haben weniger als {MIN_COMMAND_MS} ms Stimme")
    for kind, text, voice, pcm in quiet[args.ab::args.schritt]:
        session.reset()
        session.last_order = None
        house.coordinator._said.clear()
        said.clear(), ended.clear(), plainly.clear(), sent.clear()
        assert await house.coordinator.on_start(mic, "g", "jarvis") == 0
        run_ = house.coordinator.runs[mic.id]
        for at in range(0, len(pcm), CHUNK):
            await asyncio.sleep(CHUNK / 32000)
            house.coordinator.on_audio(mic, pcm[at:at + CHUNK])
            if ended:
                break
        await asyncio.sleep(3)
        real = [line for line in said if "nicht verstanden" not in line]
        found[kind].append((bool(real), bool(said), bool(sent)))
        if bool(real) != kind.startswith("Frage") or args.alle:
            print(f"  {kind:16} {run_.endpointer.speech_ms:5} ms Stimme, „{text}“ {voice} -> „{getattr(run_, 'heard', '')}“ {plainly[-1:]} {said} {sent or ''} {mic.diag.get('result')}", flush=True)
    print(f"{'':20}{'Zahl':>6}{'beantwortet':>13}{'nachgefragt':>13}{'geschaltet':>12}")
    for kind, rows in found.items():
        print(f"{kind:20}{len(rows):6}{sum(r[0] for r in rows):13}{sum(r[1] and not r[0] for r in rows):13}{sum(r[2] for r in rows):12}")
    await house.stop()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--teil", choices=sorted(SETS), default="dev")
    parser.add_argument("--lesung", type=Path, help="folder with read speech (FLEURS: dev.tsv, test.tsv and the recordings)")
    parser.add_argument("--kurz", action="store_true", help="short questions and noise after the wake word")
    parser.add_argument("--zahl", type=int, default=30, help="how many recordings of --lesung")
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--set", action="append", default=[], help="voice.end_silence_ms=700")
    parser.add_argument("--ab", type=int, default=0)
    parser.add_argument("--schritt", type=int, default=1, help="only every n-th recording, beginning with --ab")
    parser.add_argument("--alle", action="store_true")
    options = parser.parse_args()
    loop = uhr.install()
    sys.exit(loop.run_until_complete(run(options)))
