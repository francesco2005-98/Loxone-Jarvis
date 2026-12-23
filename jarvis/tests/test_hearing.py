"""Hearing a sentence in a room: its start and end, the names the recogniser leans on, and near misses."""

import asyncio

import numpy as np
import pytest

from benchmarks.routing_eval import Case, evaluate
from jarvis.voice import ear, grammar, vad
from jarvis.voice.correct import correct
from jarvis.voice.stt import Transcript, polish
from jarvis.voice.vad import FRAME_BYTES, Endpointer, VadConfig

from . import test_misheard as misheard_cases


# ------------------------------------------------------------------ start and end of a sentence
def voice(seconds: float) -> np.ndarray:
    """Four syllables a second of a synthetic vowel: harmonics under three formants, moving pitch."""
    t = np.arange(int(seconds * 16000)) / 16000
    phase = 2 * np.pi * np.cumsum(120 * (1 + 0.12 * np.sin(2 * np.pi * 1.3 * t))) / 16000
    out = np.zeros(t.size)
    for k in range(1, 30):
        gain = 0.02 + sum(a * np.exp(-(((k * 120 - f) / 180) ** 2)) for f, a in ((700, 1.0), (1200, 0.6), (2600, 0.25)))
        out += gain * np.sin(k * phase)
    out *= np.clip(np.sin(2 * np.pi * 4 * t) * 1.4 + 0.5, 0, 1)
    return out / np.abs(out).max()


def fan(seconds: float, level: float, seed: int = 1) -> np.ndarray:
    noise = np.convolve(np.random.default_rng(seed).normal(size=int(seconds * 16000)), np.ones(24) / 24, mode="same")
    return noise * level / np.std(noise)


def listen(sound: np.ndarray) -> tuple[str, float, bool]:
    endpointer, pcm = Endpointer(VadConfig.for_noise_filter(2)), sound.astype("<i2").tobytes()
    for start in range(0, len(pcm), FRAME_BYTES):
        if (state := endpointer.feed(pcm[start:start + FRAME_BYTES])) != "continue":
            return state, start / 32000, endpointer.speech_started
    return "open", len(pcm) / 32000, endpointer.speech_started


@pytest.fixture(params=["level", "detector"])
def ears(request, monkeypatch):
    """Both ways to hear a voice: by level alone, and with the detector that is loaded at start."""
    monkeypatch.setattr(vad, "_detector", None)
    if request.param == "detector":
        pytest.importorskip("faster_whisper")
        assert vad.load_detector()
    return request.param


def test_an_even_start_of_a_loud_word_does_not_deafen_jarvis(ears):
    # 60 ms of a deep, even tone, as a voice makes it before the first vowel opens. It counted as the noise of the
    # room, the whole sentence lay below the threshold, and the board streamed until "Keine Sprache erkannt".
    t = np.arange(1600) / 16000
    said = np.concatenate([np.sin(2 * np.pi * 95 * t), voice(1.5)]) * 5000
    sound = np.concatenate([np.zeros(8000), said, np.zeros(24000)])
    state, at, heard = listen(sound + fan(sound.size / 16000, 450))
    assert (state, heard) == ("end", True)
    assert 2.6 < at < 3.1


def test_a_fan_alone_is_no_sentence_and_does_not_hide_the_end(ears):
    assert listen(fan(6, 900)) == ("timeout", pytest.approx(5, abs=0.1), False)
    said = np.concatenate([np.zeros(16000), voice(1.5) * 6000, np.zeros(32000)])
    state, at, heard = listen(said + fan(said.size / 16000, 400))
    assert (state, heard) == ("end", True) and 2.9 < at < 3.8


def test_a_missing_detector_falls_back_to_the_level(monkeypatch):
    def broken():
        raise FileNotFoundError("silero_vad_v6.onnx")

    monkeypatch.setattr(vad, "_detector", None)
    monkeypatch.setattr(vad, "_Detector", broken)
    assert vad.load_detector() is False
    assert Endpointer()._voice is None


def test_a_television_after_the_sentence_does_not_hold_the_microphone_open(monkeypatch):
    pytest.importorskip("faster_whisper")
    monkeypatch.setattr(vad, "_detector", None)
    assert vad.load_detector()
    sound = np.concatenate([np.zeros(4000), voice(1.5) * 9000, voice(4) * 1500])
    state, at, _ = listen(sound)
    assert state == "end" and at < 3.6


# ------------------------------------------------------------------ the names the recogniser leans on
def test_a_house_name_is_split_into_the_pieces_the_model_writes(tmp_path):
    """The pieces compete by score. With equal steps "Rollos" became "R-ol-lo-s" and was never recognised as a name."""
    from jarvis.voice.stt import _bpe_vocab

    places = {"▁R": 187, "oll": 222, "o": 13, "s": 7, "ol": 153, "lo": 218}
    tokens = tmp_path / "tokens.txt"
    tokens.write_text("<blk> 0\n" + "".join(f"{piece} {place}\n" for piece, place in places.items()), encoding="utf-8")
    score = {p: float(v) for p, v in (line.split("\t") for line in _bpe_vocab(tokens).read_text(encoding="utf-8").splitlines())}
    assert sum(score[p] for p in ("▁R", "oll", "o", "s")) > sum(score[p] for p in ("▁R", "ol", "lo", "s"))


# ------------------------------------------------------------------ sentences that were heard nearly right
@pytest.fixture
def eval_house(monkeypatch):
    """The simulated house of the routing check, without a second look at the recording."""
    from benchmarks.stt_eval import the_house

    house, area = the_house()
    looks = []
    monkeypatch.setattr(house.stt, "again", lambda pcm, words, score: looks.append(words) or "", raising=False)
    house.looks = looks
    return house, area


def settled(house, area, text, *, confidence=-0.4, addressed=True, look=ear._settle) -> str:
    said = Transcript(text, "de", confidence, 0.0)
    return asyncio.run(look(house, area.id, b"", said, addressed)).text  # _settle: an error must show here


@pytest.mark.parametrize("heard, meant", [
    ("Kirche liegt aus.", "küche licht aus"),
    ("Mach die Jalousien im Büro ruter", "mach die jalousien im büro runter"),
    ("Heizung im Bad auf einundzwanzig Gramm", "heizung im bad auf einundzwanzig grad"),
    ("Wie wann ist es hier?", "wie warm ist es hier"),
    ("Rollo süt runter", "jalousie süd runter"),  # with the name the house knows
    ("Jarvis, Köchenlicht an", "Jarvis, Küchenlicht an"),
])
def test_an_order_heard_nearly_right_becomes_the_order_of_this_house(eval_house, heard, meant):
    house, area = eval_house
    assert not ear.understood(house, area, heard.removeprefix("Jarvis, "))
    assert settled(house, area, heard) == meant


@pytest.mark.parametrize("heard", [
    "Schalte mal einen Gang runter", "Warum ist der Himmel blau", "Was ist ein Raffstore", "Ich gehe jetzt nach Hause",
    "Mach nicht im Wohnzimmer an", "Mach das Nicht wieder an", "Ich will nicht im Wohnzimmer an",  # refusals
    "Mach alle Lichter aus außer der Stehlampe", "Nur die Stehlampe an", "Mach morgen das Licht im Bad ahn",
    "Licht im Keller an",  # a room this house does not have
    "Leselicht im Schlafzimmer an", "Das Zimmerlicht auf fünfzig", "Fardi Jalousienhundert",
    "Rollo Ost runter",  # one blind that does not exist, not all of them
])
def test_what_is_no_clear_order_stays_as_it_was_heard(eval_house, heard):
    house, area = eval_house
    assert settled(house, area, heard) == heard


def test_reports_and_refusals_never_become_an_order(eval_house):
    """The sentences of test_misheard.py that must not switch, now before they reach the router."""
    house, area = eval_house
    said = [f"{word} {order}" for word in misheard_cases.WORDS for order in misheard_cases.ORDERS
            if (word, order[-10:]) != ("Halte", "50 Prozent")] + misheard_cases.TOLD
    outcomes = evaluate([Case("bericht", "say", settled(house, area, polish(text))) for text in said])
    switched = [f"{text!r} -> {o.text!r}: {o.done}" for text, o in zip(said, outcomes, strict=True) if o.sent]
    assert len(said) > 300 and not switched, switched


def test_a_question_never_becomes_an_order(eval_house):
    house, area = eval_house
    net = ear.network(house)
    for heard in ("Ist das Licht im Bad aus", "Wie Licht im Bad aus", "Wer macht das Licht an", "Was, Küche Licht aus"):
        found = grammar.guess(net, [heard])
        assert found is None or found.kind == "ask", (heard, found)


def test_the_second_look_only_happens_when_it_can_help(eval_house):
    house, area = eval_house
    settled(house, area, "Mach das Licht im Bad an")
    settled(house, area, "Schreibt Schemper aus", addressed=False)
    settled(house, area, "Schreibt Schemper aus", confidence=-1.6)
    house.coordinator.session(area.id).pending = object()
    settled(house, area, "Schreibt Schemper aus")
    house.coordinator.session(area.id).pending = None
    assert not house.looks, "understood, not meant for Jarvis, unusable, or the answer to a question"
    settled(house, area, "Schreibt Schemper aus")
    assert len(house.looks) == 1 and {"Küche", "Licht", "runter"} <= set(house.looks[0])


def test_the_second_look_is_only_believed_when_it_is_the_same_sentence(eval_house, monkeypatch):
    house, area = eval_house
    monkeypatch.setattr(house.stt, "again", lambda *a: "Schreibtischlampe aus")
    assert settled(house, area, "Schreibt Schemper aus") == "Schreibtischlampe aus"
    monkeypatch.setattr(house.stt, "again", lambda *a: "Mach das Licht im Wohnzimmer aus")
    assert settled(house, area, "Schreibt Schemper aus") == "Schreibt Schemper aus"

    # Half a sentence: "an" or "aus" was not heard, so the second version must not make it up.
    monkeypatch.setattr(house.stt, "again", lambda *a: "macht die Beleuchtung im Schlafzimmer aus.")
    assert settled(house, area, "macht die Beleuchtung im Schlafzimmer.") == "macht die Beleuchtung im Schlafzimmer."

    def broken(*a):
        raise RuntimeError("decoder")

    monkeypatch.setattr(house.stt, "again", broken)
    assert settled(house, area, "Schreibt Schemper aus", look=ear.settle) == "Schreibt Schemper aus"


def test_the_first_word_of_a_reminder_is_mended():
    assert polish("Weg mich um sieben Uhr.") == "Weck mich um sieben Uhr."
    assert polish("Jarvis, deck mich morgen um acht") == "Jarvis, Weck mich morgen um acht"
    assert polish("Sagt Bescheid, wenn es regnet") == "Sag Bescheid, wenn es regnet"
    assert polish("Merkt ihr, dass der Müll morgen geholt wird") == "Merk dir, dass der Müll morgen geholt wird"
    for meant in ("Bitte mich morgen um sieben wecken", "Deck mich zu", "Sie sagt Bescheid, wenn es regnet", "Sag mir Bescheid, wenn es regnet"):
        assert polish(meant) == meant


def test_a_name_is_not_replaced_by_one_that_only_ends_alike(eval_house):
    house, _ = eval_house
    assert correct("Kuchenlicht an", house) == "Küchenlicht an"
    assert correct("Mach alle Lichter aus außer der Stehlampe", house) == "Mach alle Lichter aus außer der Stehlampe"
    assert correct("Mach das Licht im Bad nicht aus", house) == "Mach das Licht im Bad nicht aus"
    assert correct("Welche Fenster sind offener", house) == "Welche Fenster sind offener"
    assert correct("Licht im Schafzimmer an", house) == "Licht im Schlafzimmer an"


@pytest.mark.parametrize("source", ["board", "browser"])
def test_boards_and_tablets_use_the_second_look(eval_house, monkeypatch, source):
    house, area = eval_house
    monkeypatch.setattr(house.stt, "transcribe", lambda pcm, **kw: Transcript("Jarvis, Kirche liegt aus.", "de", -0.4, 0.0))

    async def go():
        if source == "board":
            return (await house.coordinator._transcribe(bytes(32000), area.id))[1]
        from jarvis.voice.live import LiveSession

        async def send(*_):
            pass

        session = LiveSession(house, send)
        session.area = area
        return await session._transcribe(bytes(32000))

    assert asyncio.run(go()).text == "Jarvis, küche licht aus"
