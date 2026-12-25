"""When is a sentence over, and what is ready by then?"""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from jarvis.voice.arbitration import Phase
from jarvis.voice.coordinator import FAST_END_MS, KNOWN_END_MS, OPEN_END_MS, Run
from jarvis.voice.stt import Transcript
from jarvis.voice.vad import Endpointer
from tests.test_room_mics import board, record_events, tone


@pytest.fixture
def home(dry_house):
    house, area, sent = dry_house
    house.audioserver.warm = _nothing
    house.speech.prepare = lambda *_: None
    yield house, area, sent
    house.coordinator.ahead.close()
    house.judge.close()


async def _nothing(*_, **__):
    return None


def patience(house, area, text):
    coordinator = house.coordinator
    run = Run(board(house, area.id), area.id, "command", Endpointer())
    coordinator.session(area.id)

    async def go():
        run.ahead_of = text
        run.ahead = asyncio.ensure_future(coordinator._rehearse(run, 0, text))
        await run.ahead
        return coordinator._patience(run, text, 700)

    return asyncio.run(go())


@pytest.mark.parametrize("text, wait", [
    ("Mach das Licht aus.", KNOWN_END_MS), ("Wie spät ist es?", FAST_END_MS), ("Wie warm ist es im Bad?", FAST_END_MS),
    ("Wie warm ist es?", KNOWN_END_MS), ("Welche Fenster sind offen?", KNOWN_END_MS),
    ("Warum ist der Himmel blau?", 700), ("Fahr die Jalousie auf.", 700), ("Stelle einen Timer auf zehn Minuten.", 700),
    ("Stelle die Heizung im Wohnzimmer an", 700),
    ("Mach das Licht im", OPEN_END_MS), ("Erzähl mir etwas über", OPEN_END_MS), ("Welche", OPEN_END_MS),
    ("Stell den Timer auf", OPEN_END_MS), ("Mach das Licht", OPEN_END_MS), ("Mach das", OPEN_END_MS),
    ("Stelle die Heizung im Bad auf", OPEN_END_MS), ("Schalte bitte das Licht in der", OPEN_END_MS),
    ("Weck mich morgen", OPEN_END_MS), ("Setze Milch, Butter und", OPEN_END_MS), ("Erinnere mich in zehn Minuten an", OPEN_END_MS),
])
def test_how_long_a_pause_ends_the_sentence(home, text, wait):
    house, area, sent = home
    assert patience(house, area, text) == wait
    assert sent == [], "a rehearsal never switches anything"


def test_a_yes_to_an_open_question_keeps_the_full_pause(home):
    house, area, _ = home
    house.coordinator.session(area.id).pending = object()
    assert patience(house, area, "Mach das Licht aus") == 700


def stream(house, area, words, pieces, look_s=0.0):
    """Speak `pieces` (seconds of voice, seconds of silence, ...). `words(seconds)`: what the recognition writes by then."""
    coordinator, mic = house.coordinator, board(house, area.id)
    record_events(house)
    heard, prepared = [], []

    async def transcribe(audio, area_id=None):
        await asyncio.sleep(look_s)
        return audio, Transcript(words(len(audio) / 32000), "de", 0.0, 0.0)

    async def process(run, audio):
        heard.append((len(audio) / 32000, (await run.spec)[1].text, run))

    coordinator._transcribe, coordinator._process = transcribe, process
    house.speech.prepare = lambda text, lang, areas: prepared.append(text)

    async def go():
        await asyncio.to_thread(coordinator.ahead.prepare)
        await coordinator.on_start(mic, "conv", "jarvis")
        coordinator.on_audio(mic, tone(0.2, 30))
        for n, seconds in enumerate(pieces):
            for _ in range(round(seconds / 0.03)):
                coordinator.on_audio(mic, tone(0.03, 20 if n % 2 else 9000))
                await asyncio.sleep(0.01)
                if heard:
                    return
        await asyncio.sleep(0.1)

    asyncio.run(go())
    return heard, prepared


def test_a_pause_for_thought_does_not_cut_the_sentence(home):
    """"Stell den Timer auf … zehn Minuten": after 0.7 s of silence Jarvis answered to the first half."""
    house, area, _ = home
    heard, _ = stream(house, area, lambda s: "Stell den Timer auf zehn Minuten" if s > 2 else "Stell den Timer auf", [0.6, 1.1, 0.6, 1.2])
    assert [text for _, text, _ in heard] == ["Stell den Timer auf zehn Minuten"]
    assert heard[0][0] < 3.4, "and the finished sentence does not wait the long pause"


def test_the_answer_is_voiced_before_the_sentence_is_over(home):
    house, area, sent = home
    coordinator = house.coordinator
    heard, prepared = stream(house, area, lambda s: "Stelle die Heizung im Bad auf zweiundzwanzig Grad", [0.6, 1.0])
    assert len(prepared) == 1 and sent == []
    run = heard[0][2]
    said = []

    async def say(text, lang, areas, linger=True):
        said.append(text)
        return True

    house.speech.say = say
    del coordinator._process
    asyncio.run(coordinator._process(run, bytes(run.audio)))
    assert said == prepared, "the very sentence that was prepared is the one that is spoken"
    assert len(sent) == 1


def test_a_busy_recognition_is_waited_for_with_the_microphone_open(home):
    """The answer needs the words anyway. Ending the recording meanwhile only cut off who went on speaking."""
    house, area, _ = home
    heard, _ = stream(house, area, lambda s: "Mach das Licht im Bad und im Flur aus" if s > 2 else "Mach das Licht im Bad und",
                      [0.6, 0.9, 0.6, 1.4], look_s=0.28)  # 28 of these packets, 0.84 s of the stream
    assert [text for _, text, _ in heard] == ["Mach das Licht im Bad und im Flur aus"]


def ask(house, area, text, speech_ms, faint=False, second=None):
    coordinator, said = house.coordinator, []
    mic = board(house, area.id)

    async def say(line, lang, areas, **kwargs):
        said.append(line)
        return True

    async def answer(turn, history):
        return "Das sagt Ihnen Gemini.", history

    class Ears:
        kroko = None

        def transcribe(self, *args, **kwargs):
            return Transcript(text, "de", 0.0, 0.0)

    async def settle(house_, area_id, transcript, *rest):
        return Transcript(second or text, "de", 0.0, 0.0)

    from jarvis.voice import coordinator as module

    house.speech.say, house.brain.answer, house.stt = say, answer, Ears()
    ep = Endpointer()
    ep.speech_started, ep._speech_from, ep._elapsed_ms, ep._silence_ms = not faint, 0, speech_ms, 0
    before, module.ear.settle = module.ear.settle, settle
    try:
        asyncio.run(coordinator._process(Run(mic, area.id, "command", ep, gen=0, faint=faint), bytes(40000)))
    finally:
        module.ear.settle = before
    return said


@pytest.mark.parametrize("text", ["Wer war Mozart?", "Jarvis, wie alt ist Goethe?", "Was kostet Gold?", "Erzähl mir etwas."])
def test_a_short_question_is_answered_although_little_of_it_stood_out(home, text):
    house, area, _ = home
    assert ask(house, area, text, 360) == ["Das sagt Ihnen Gemini."]


@pytest.mark.parametrize("text", ["hm na", "Ja.", "arvis", "Nachrichten um", "der gesagt", "in den nächsten Tagen", "wie es in der",
                                  "wer weiß", "aber ich habe dir"])
def test_scraps_and_noise_stay_unanswered(home, text):
    house, area, sent = home
    assert ask(house, area, text, 360) == [] and sent == []
    assert house.coordinator.session(area.id).phase == Phase.IDLE


def test_what_nobody_could_hear_only_switches_when_it_was_understood_plainly(home):
    """The end of "Jarvis" alone, no voice above the room: the second look made "alles aus" of it and the light went off."""
    house, area, sent = home
    assert ask(house, area, "arvis", 0, faint=True, second="alles aus") == [] and sent == []
    ask(house, area, "Alles aus.", 0, faint=True)
    assert sent


def test_a_crackle_in_the_pause_does_not_move_the_end_of_the_speech():
    """The prepared recognition is kept by this position. It moved, and the same pause was recognised twice."""
    ep = Endpointer()
    ep._voice = None  # by the level alone, the same in every environment
    for _ in range(20):
        ep.feed(tone(0.03, 9000))
    end = ep.last_speech_ms
    for n in range(20):
        ep.feed(tone(0.03, 9000 if n in (5, 11) else 20))
        assert ep.last_speech_ms == end, n
    ep.feed(tone(0.06, 9000))
    assert ep.last_speech_ms > end


def test_the_second_look_at_half_a_sentence_does_not_hold_up_the_whole_one(home):
    """"Mach das Licht an … im Bad": the first half went to the larger model for two seconds, the order waited behind it."""
    from jarvis.voice import coordinator as module

    house, area, _ = home
    coordinator, mic = house.coordinator, board(house, area.id)
    record_events(house)
    texts, heard = iter(["Mach", "Mach das Licht im Bad an"]), []

    class Ears:
        kroko = None

        def transcribe(self, *args, **kwargs):
            return Transcript(next(texts), "de", 0.0, 0.0)

    async def settle(house_, area_id, transcript, *rest):
        if transcript.text == "Mach":
            await asyncio.sleep(3)
        return transcript

    async def process(run, audio):
        heard.append((await run.spec)[1].text)

    house.stt, coordinator._process = Ears(), process
    before, module.ear.settle = module.ear.settle, settle

    async def go():
        await coordinator.on_start(mic, "conv", "jarvis")
        for seconds, loud in ((0.2, 30), (0.6, 9000), (0.5, 20), (0.6, 9000), (1.0, 20)):
            for _ in range(round(seconds / 0.03)):
                coordinator.on_audio(mic, tone(0.03, loud))
                await asyncio.sleep(0.015)
        await asyncio.sleep(0.1)

    try:
        asyncio.run(go())
    finally:
        module.ear.settle = before
    assert heard == ["Mach das Licht im Bad an"]


def test_rehearsals_do_not_take_the_threads_of_the_recognition(home):
    """Several rooms at once: the rehearsals waited for each other in the shared threads until none was left."""
    house, area, _ = home
    coordinator, held = house.coordinator, threading.Event()
    coordinator.ahead.rehearse = lambda *args: held.wait(5) and None

    async def go():
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(2))
        runs = [Run(board(house, area.id), area.id, "command", Endpointer()) for _ in range(4)]
        coordinator.session(area.id)
        for run in runs:
            run.ahead_of = "Licht an"
        waiting = [asyncio.ensure_future(coordinator._rehearse(run, 0, "Licht an")) for run in runs]
        await asyncio.sleep(0.05)
        try:
            return await asyncio.wait_for(asyncio.to_thread(lambda: "recognised"), 1)
        finally:
            held.set()
            await asyncio.gather(*waiting)

    assert asyncio.run(go()) == "recognised"


def test_a_sentence_does_not_end_at_the_moment_the_next_word_begins():
    """"Licht an … im Flur": the answer was ready just when "im" began, one frame too early to count as speech."""
    ep = Endpointer()
    ep._voice = None
    for n in range(40):
        ep.feed(tone(0.03, 9000 if n < 20 else 20))
    assert ep.silence_ms >= 500
    ep.feed(tone(0.03, 9000))
    assert ep.silence_ms == 0, "perhaps the next word"
    ep.feed(tone(0.03, 20))
    assert ep.silence_ms >= 500, "it was only a crackle"


def test_abandoned_second_looks_do_not_queue_up_before_the_whole_sentence(home):
    """Several pauses in one sentence: the larger model worked through every abandoned piece before the whole sentence."""
    from types import SimpleNamespace

    from jarvis.voice import coordinator as module
    from jarvis.voice.second import SecondEars

    house, area, _ = home
    coordinator, busy, release, worked = house.coordinator, threading.Event(), threading.Event(), []

    class Engine:
        def create_stream(self):
            return SimpleNamespace(accept_waveform=lambda rate, audio: worked.append(len(audio)), result=SimpleNamespace(text="Licht an"))

        def decode_stream(self, stream):
            busy.set()
            release.wait(5)

    second = object.__new__(SecondEars)
    second._engine, second._lock, second._pace = Engine(), threading.Lock(), 0.0

    class Ears:
        kroko = None

        def transcribe(self, pcm, **kwargs):
            return Transcript(str(len(pcm)), "de", 0.0, 0.0)

    async def settle(house_, area_id, transcript, *rest):
        await asyncio.to_thread(second.listen, np.zeros(int(transcript.text), np.float32))
        return transcript

    house.stt = Ears()
    before, module.ear.settle = module.ear.settle, settle

    async def go():
        first = asyncio.ensure_future(coordinator._transcribe(bytes(1000), area.id))
        await asyncio.to_thread(busy.wait, 5)
        first.cancel()
        for size in (2000, 3000):
            piece = asyncio.ensure_future(coordinator._transcribe(bytes(size), area.id))
            await asyncio.sleep(0.1)  # its second look waits for the model
            piece.cancel()
        whole = asyncio.ensure_future(coordinator._transcribe(bytes(4000), area.id))
        await asyncio.sleep(0.1)
        release.set()
        return (await asyncio.wait_for(whole, 5))[1].text

    try:
        assert asyncio.run(go()) == "4000"
    finally:
        release.set()
        module.ear.settle = before
    assert worked == [1000, 4000]
