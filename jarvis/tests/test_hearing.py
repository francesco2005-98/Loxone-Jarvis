"""Hearing a sentence in a room: its start and end, the names the recogniser leans on, and near misses."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from benchmarks.routing_eval import Case, evaluate
from jarvis.voice import ear, grammar, vad
from jarvis.voice.correct import correct, respell
from jarvis.voice.kroko import Heard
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


# ------------------------------------------------------------------ sentences that were heard nearly right
@pytest.fixture
def eval_house():
    """The simulated house of the routing check."""
    from benchmarks.stt_eval import the_house

    house, area = the_house()
    yield house, area
    house.judge.close()


def settled(house, area, text, *, confidence=-0.4, addressed=True, look=ear._settle) -> str:
    said = Transcript(text, "de", confidence, 0.0)
    return asyncio.run(look(house, area.id, said, addressed)).text  # _settle: an error must show here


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


class Engine:
    """Stands for Kroko: a fixed list of readings of one recording."""

    def __init__(self, *readings: tuple[str, float]):
        self.readings = [Heard(text, score, len(text) // 3) for text, score in readings]
        self.asked = 0

    def listen(self, sound, wording=None, *, lean=None, paths=8):
        self.asked += 1
        return self.readings


def taken(eval_house, heard, *others, addressed=True, look=ear._settle, engine=None) -> str:
    """What becomes of a recording that reads as `heard`, with (text, how much worse it fits) as the other readings."""
    house, area = eval_house
    plainly = Heard(polish(heard), -5.0, len(heard) // 3)
    house.stt._models["kroko"] = engine or Engine(*((text, -5.0 - worse) for text, worse in others))
    said = Transcript(polish(heard), "de", -0.3, 0.0, np.zeros((1, 1, 512), np.float32), [plainly])
    return asyncio.run(look(house, area.id, said, addressed)).text


@pytest.mark.parametrize("heard, meant", [
    ("Schreibt Schemper aus", "Schreibtischlampe aus"),
    ("Kirche liegt aus", "Küche Licht aus"),
    ("Lass ein Flachzimmer die Holliken runter", "Lass im Schlafzimmer die Rollläden runter"),
    ("Jarvis, wie wann ist es im Bad", "Jarvis, wie warm ist es im Bad"),
])
def test_the_reading_that_makes_sense_in_this_house_is_taken(eval_house, heard, meant):
    assert taken(eval_house, heard, (meant, 4.0), ("Kirche leckt aus", 1.0)) == meant


@pytest.mark.parametrize("heard, other", [
    ("Schreibt Schemper aus", "Mach das Licht im Wohnzimmer aus"),  # an order, but not what was said
    ("Mach das Licht im Bad nicht an", "Mach das Licht im Bad an"),
    ("Mach keinen Lichtfleck im Bad an", "Mach Licht im Bad an"),
    ("Wer macht im Bad das Licht an", "Mach im Bad das Licht an"),
    ("Mach morgen im Bart das Licht an", "Mach im Bad das Licht an"),  # the time would be lost
    ("Was ist der Unterschied zwischen LED und Halogen", "Was ist der Unterschied zwischen Led und Hallo"),
    ("Mach mir den Schreibtisch lampen an", "Mach nur die Schreibtischlampe an"),
    ("Man mag zwei Grad wärmer bitte", "zwei Grad wärmer bitte"),
    ("Schaltet bitte alle Lichter aus meinem Flur nicht", "Schalte bitte alle Lichter aus meinem Flur Licht"),
    ("Anna machte das Licht im Bad aus", "na machte das Licht im Bad aus"),
    ("Als das Licht im Flur bitte an", "das Licht im Flur bitte an"),  # "Lass"
    ("Erzähl mir etwas über Rom", "Erzähl mir etwas über Strom"),
])
def test_a_reading_may_not_change_what_was_said(eval_house, heard, other):
    assert taken(eval_house, heard, (other, 1.0)) == heard


def test_an_order_that_was_understood_is_not_exchanged_for_another(eval_house):
    assert taken(eval_house, "Mach das Licht im Bad an", ("Mach das Licht im Flur an", 1.0), ("Mach das Licht im Bad aus", 0.5)) == "Mach das Licht im Bad an"


def test_no_closer_look_without_need(eval_house):
    house, area = eval_house
    engine = Engine(("Schreibtischlampe aus", -6.0))
    taken(eval_house, "Schreibt Schemper aus", addressed=False, engine=engine)
    house.coordinator.session(area.id).pending = object()
    assert taken(eval_house, "Schreibt Schemper aus", engine=engine) == "Schreibt Schemper aus"
    house.coordinator.session(area.id).pending = None
    assert engine.asked == 0, "not meant for Jarvis, or the answer to a question of Jarvis"


def test_a_failing_look_leaves_the_sentence_as_it_was(eval_house):
    engine = Engine()
    engine.listen = None
    assert taken(eval_house, "Schreibt Schemper aus", engine=engine, look=ear.settle) == "Schreibt Schemper aus"


def test_trying_the_readings_changes_nothing_in_the_house(eval_house):
    house, area = eval_house
    taken(eval_house, "Stelle einen Teimer auf zehn Minuten", ("Stelle einen Timer auf zehn Minuten", 1.0), ("Setz Milch auf die Einkaufsliste", 9.0))
    assert not house.timers.list() and not house.lists.items("Einkaufsliste")
    session = house.coordinator.sessions.get(area.id)
    assert session is None or not session.history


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


# ------------------------------------------------------------------------------ the first word went missing
@pytest.mark.parametrize("heard, longer, taken_as", [
    ("Licht an", "Außenlicht an", "Außenlicht an"),
    ("auf neunzehn Grad", "Schafzimmer auf neunzehn Grad", "Schafzimmer auf neunzehn Grad"),
    ("das Dachfenster zu", "Ist das Dachfenster zu", "Ist das Dachfenster zu"),
    ("alle Lichter aus", "Mach unten alle Lichter aus", "Mach unten alle Lichter aus"),
])
def test_a_lost_first_word_is_not_ignored(eval_house, heard, longer, taken_as):
    """Better to ask, or to do what was said, than to switch another light."""
    assert taken(eval_house, heard, (longer, 1.5)) == taken_as


@pytest.mark.parametrize("heard, longer, worse", [
    ("Licht an", "Außenlicht an", 9.0),  # it does not sound like that
    ("das Licht auf fünfzig Prozent", "Denn das Licht auf fünfzig Prozent", 1.0),  # only the verb is missing
    ("Mach die Musik leiser", "Ist mach die Musik leiser", 1.0),
    ("Licht aus", "Und Licht aus", 0.5),
])
def test_what_needs_no_first_word_stays(eval_house, heard, longer, worse):
    assert taken(eval_house, heard, (longer, worse)) == heard


# ------------------------------------------------------------------ a gate or the alarm is never guessed from another device
@pytest.mark.parametrize("said", ["Klimaanlage", "Gartentor", "Rolltor", "Solaranlage", "Kellertor", "Klima Anlage", "Doktor"])
def test_another_plant_or_gate_does_not_become_the_alarm_or_the_garage(eval_house, said):
    house, area = eval_house
    assert correct(said, house) == said
    for order in (f"{said} einschalten", f"{said} auf", f"Schalte die {said} scharf", f"Mach das {said} zu"):
        text = settled(house, area, order)
        assert text == order
        assert not house.judge.ask([text], area)[0].critical


def test_no_name_of_the_house_is_reached_through_another_first_part(eval_house):
    """Every compound of the simulated house with a foreign first part keeps its word."""
    house, _ = eval_house
    names = {word for e in house.catalog.entries(only_allowed=False) for word in e.name.split()}
    tails = [t for t in ("anlage", "tor", "fenster", "lampe") if any(n.lower().endswith(t) and n.lower() != t for n in names)]
    assert {"anlage", "tor", "fenster"} <= set(tails)
    for tail in tails:
        for head in ("Klima", "Garten", "Roll", "Keller", "Solar", "Haus", "Scheunen", "Carport", "Telefon", "Musik"):
            assert correct(head + tail, house) == head + tail


@pytest.mark.parametrize("heard, meant", [
    ("Garagntor", "Garagentor"), ("Garagendor", "Garagentor"), ("Karagentor", "Garagentor"), ("Garagetor", "Garagentor"), ("Garagen Tor", "Garagentor"),
    ("Alamanlage", "Alarmanlage"), ("Alarmanlache", "Alarmanlage"), ("Alarm Anlage", "Alarmanlage"), ("Hofdor", "Hoftor"), ("Dachfensta", "Dachfenster"),
])
def test_a_misheard_gate_or_alarm_is_still_found(eval_house, heard, meant):
    assert correct(heard, eval_house[0]) == meant


@pytest.mark.parametrize("heard, other", [
    ("Klimaanlage einschalten", "Alarmanlage einschalten"), ("Mach das Gartentor auf", "Mach das Garagentor auf"), ("Rolltor auf", "Rollo auf"),
])
def test_a_reading_with_another_gate_is_not_taken(eval_house, heard, other):
    assert taken(eval_house, heard, (other, 0.5)) == heard


# ------------------------------------------------------------------ when the second recogniser has to decide
def both(eval_house, heard, second, *others, confidence=-0.2, starts=0.0) -> Transcript:
    """What becomes of a recording the first recogniser reads as `heard` and the second one as `second`."""
    house, area = eval_house
    readings = [Heard(polish(heard), -5.0, len(heard) // 3, starts)]
    house.stt._models["kroko"] = Engine(*((text, -5.0 - worse) for text, worse in others))
    house.stt.second = SimpleNamespace(quick_enough=lambda seconds: True, listen=lambda audio: second)
    said = Transcript(polish(heard), "de", confidence, 0.0, np.zeros((1, 1, 512), np.float32), readings, (np.zeros(16000, np.float32),))
    return asyncio.run(ear._settle(house, area.id, said, True))


def test_a_lost_room_is_heard_by_the_second_one_or_nothing_is_switched(eval_house):
    """ "Im Bad zwei Grad wärmer" without its start heated the living room."""
    assert both(eval_house, "zwei Grad wärmer bitte", "Im Bad zwei Grad wärmer bitte.", starts=0.7).text == "Im Bad zwei Grad wärmer bitte."
    assert not both(eval_house, "zwei Grad wärmer bitte", "Und mart zwei Gerade wärmer bitte.", starts=0.7).usable
    assert both(eval_house, "zwei Grad wärmer bitte", "Zwei Grad wärmer, bitte.", starts=0.7).usable  # both agree: it was only a pause


def test_a_number_the_two_do_not_agree_on_is_not_set(eval_house):
    assert not both(eval_house, "Heizung im Bad auf fünfundzwanzig Grad", "Heizung im Bad auf 20 Grad.", confidence=-0.3).usable
    said = both(eval_house, "Heizung im Bad auf nundzwanzig Grad", "Heizung im Bad auf 25 Grad.", ("Heizung im Bad auf fünfundzwanzig Grad", 0.5))
    assert "fünfundzwanzig" not in said.text and "25" not in said.text


def test_opposite_directions_switch_nothing(eval_house):
    said = both(eval_house, "Rollo im Kinderzimmer ho", "Rollo im Kinderzimmer hoch.", ("Rollo im Kinderzimmer runter", 0.5))
    assert "runter" not in said.text


def test_an_order_both_have_heard_is_carried_out_however_unsure_the_first_one_was(eval_house):
    said = both(eval_house, "Licht im Bad an", "Licht im Bad an.", confidence=-1.4)
    assert said.usable and said.text == "Licht im Bad an"
    assert not both(eval_house, "Licht im Bad an", "Yeah, I think.", confidence=-1.4).usable


def test_a_condition_only_the_second_one_heard_is_not_ignored(eval_house):
    heard = "im Bad niemand mehr ist und das Licht im Flur an ist mach das Licht im Flur aus"
    assert both(eval_house, heard, f"Wenn {heard}.").text.startswith("Wenn")


def test_an_open_question_both_have_heard_is_no_question_about_the_house(eval_house):
    heard = "Warum geht das Licht in meinem Auto nicht aus?"
    assert both(eval_house, heard, heard, ("um geht das Licht in meinem Auto nicht aus", 0.1)).text == heard


def test_another_spelling_of_a_name_is_the_name(eval_house):
    house, _ = eval_house
    for heard, meant in (("Hofftor", "Hoftor"), ("Garagenthor", "Garagentor"), ("Stehlamppe", "Stehlampe"), ("offen", "offen"), ("Gartentor", "Gartentor")):
        assert respell(heard, house) == meant
    assert "Hoftor" in taken(eval_house, "Sag mir Bescheid, wenn das Hofftor offen ist")


def test_no_word_becomes_a_side_of_the_bed(eval_house):
    house, _ = eval_house
    for heard in ("reicht an", "Lichts an", "Recht an", "das reicht"):
        assert "rechts" not in correct(heard, house).lower(), heard
    assert correct("Nachttisch rechst an", house) == "Nachttisch rechts an"
    assert correct("Nachttisch lings an", house) == "Nachttisch links an"


def test_an_unknown_word_in_front_of_the_light_is_a_lost_room(eval_house):
    house, _ = eval_house
    for heard in ("öche licht aus", "Unzimmerlicht an"):
        assert not ear._sound(house, heard, True), heard
    for heard in ("Küche Licht aus", "bitte Licht aus", "mach das große Licht an", "Nachttischlampe an", "Wohnzimmerlicht an"):
        assert ear._sound(house, heard, True), heard


def test_what_the_second_one_heard_word_for_word_may_replace_a_misheard_start(eval_house):
    name = "könntest du bitte mal das Licht im Bad anmachen"
    assert both(eval_house, f"Ja, wies {name}", f"{name}.", (name, 2.0)).text.startswith("könntest")
    assert not both(eval_house, "Anna macht das Licht im Bad aus", "macht das Licht im Bad aus.", ("macht das Licht im Bad aus", 2.0)).text.startswith("macht")


def test_a_number_in_pieces_is_the_same_number(eval_house):
    heard = both(eval_house, "Heizung im Bad auf neun in zehn Grad", "Heizung im Bad auf 19 Grad.", ("Heizung im Bad auf neunzehn Grad", 1.0))
    assert "neunzehn" in heard.text and heard.usable


def test_a_copy_of_the_house_that_only_sent_something_is_used_again(eval_house):
    house, area = eval_house
    judge = house.judge
    judge.prepare()
    shadow = judge._shadow
    assert judge.ask(["Licht im Bad an"], area)[0].orders
    judge.prepare()
    assert judge._shadow is shadow
    judge.ask(["Stell einen Timer auf fünf Minuten"], area)
    judge.prepare()
    assert judge._shadow is not shadow


def test_a_sentence_of_the_house_heard_clearly_needs_no_second_look(eval_house, monkeypatch):
    def never(*_, **__):
        raise AssertionError("searched again")

    monkeypatch.setattr(ear, "_drafts", never)
    assert both(eval_house, "Badlicht an", "", confidence=-0.05).text == "Badlicht an"
    with pytest.raises(AssertionError):  # The start is missing, so it may have been another lamp.
        ear._listen(*eval_house, SimpleNamespace(text="Badlicht an", confidence=-0.05, readings=[Heard("", 0.0, 1, 0.9)], audio=()), None)


def test_a_question_of_the_world_heard_well_asks_nobody_else(eval_house):
    house, area = eval_house
    for heard, asked in (("Was ist die Hauptstadt von Australien", False), ("Wie viel Feste stehen denn noch offen", True)):
        found = ear._judged(house, area, [ear.Reading(heard, dict.fromkeys(ear._WEIGHTS, 0.0), ear._UNASKED, True)])
        heard_well = SimpleNamespace(confidence=-0.15, readings=[Heard(heard, -1.0, 9)])
        assert ear._for_gemini(house, found, heard_well, heard) is not asked, heard


def test_a_rescued_order_has_to_begin_like_the_recording_and_say_what_to_do():
    assert ear._fits("mach die garade auf was kann ich heute abend", "", "mach die garage auf")
    assert ear._fits("macht im wohnzimmer das licht angehen wer hat", "", "mach im wohnzimmer das licht an")
    assert not ear._fits("wo man nicht kann", "nur weil ich kann", "licht an")
    assert not ear._fits("nicht im arbeitszimmer", "", "licht im arbeitszimmer")
    assert not ear._fits("weizen das licht im büro entscheiden", "kannst hoch zum neunzehn uhr lass ich den büro entscheiden",
                         "kannst du mit etwas licht im büro einschalten")
    assert not ear._aimless("licht in der küche anknipsen")
