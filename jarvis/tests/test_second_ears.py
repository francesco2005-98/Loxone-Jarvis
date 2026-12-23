"""The second look at a sentence that led to nothing: without the television, and with a second recogniser."""

from types import SimpleNamespace

import numpy as np
import pytest

from jarvis.voice import ear, isolate, second, vad
from jarvis.voice.stt import Recognizer, Transcript, foreground, step


@pytest.fixture
def heard(monkeypatch):
    """rescue() in the simulated house. Kroko heard `first`, the second recogniser hears `other`."""
    from benchmarks.stt_eval import the_house

    house, area = the_house()
    asked = []

    def run(first: str, other: str | None, confidence: float = -0.4, slow: bool = False):
        engine = SimpleNamespace(quick_enough=lambda seconds: not slow, listen=lambda audio: asked.append(audio.size) or other)
        house.stt = SimpleNamespace(kroko=SimpleNamespace(), second=None if other is None else engine, isolator=None)
        asked.clear()
        return ear.rescue(house, area, Transcript(first, "de", confidence, 0.0, audio=(np.zeros(16000, dtype=np.float32),)))

    run.asked = asked
    yield run
    house.judge.close()


def test_the_second_recogniser_saves_an_order(heard):
    assert heard("als aus.", "Alles aus.") == "Alles aus."
    assert heard("Krab.", "Im Kinderzimmer reichen 19 Grad.") == "Im Kinderzimmer reichen 19 Grad."


def test_its_hyphens_do_not_hide_a_device(heard):
    assert heard("Hör von das Garagen vor.", "Öffne das Garagen-Tor.") == "Öffne das Garagentor."


def test_without_it_or_when_it_is_too_slow_everything_stays(heard):
    assert heard("als aus.", None) is None
    assert heard("als aus.", "Alles aus.", slow=True) is None and not heard.asked


def test_the_rest_of_the_wake_word_is_dropped(heard):
    assert heard("ist Licht in der Küche an", None) == "Licht in der Küche an"


def test_a_value_without_its_device_switches_nothing(heard):
    assert heard("ung auf einundzwanzig komma fünf Grad.", "auf einundzwanzig, fünf Grad") is None
    assert heard("Zimmerlich ausschalten, bitte.", "Zimmer Licht ausschalten bitte.") is None


def test_no_gate_for_words_that_only_sound_like_it(heard):
    assert heard("Agentur bitte zu machen.", "Garagendor bitte zumachen.") != "Garagentor bitte zumachen"


def test_an_open_question_takes_the_better_words(heard):
    first, better = "Ist es in Hamburg Kenter als in München?", "Ist es in Hamburg kälter als in München?"
    assert heard(first, better) == better
    assert heard(first, better, confidence=-0.05) is None and not heard.asked


def test_an_order_nobody_knows_keeps_its_words(heard):
    assert heard("Fahre die Rollläden im Keller runter.", "Fahr diese Rollaten im Keller unter.") is None


@pytest.mark.parametrize("first, other", [
    ("Wer hat die Glügel erfunden?", "Hvær har de gløgere er fundet."),
    ("Wer hat Glühbirne erfunden?", "She would be so kind to come"),
    ("", "Das ist ein Satz aus Rauschen."),
])
def test_other_languages_and_invented_sentences_are_ignored(heard, first, other):
    assert heard(first, other) is None


def speech(seconds: float, level: float) -> np.ndarray:
    t = np.arange(int(seconds * 16000)) / 16000
    return (level * np.sin(2 * np.pi * 200 * t) * np.clip(np.sin(2 * np.pi * 4 * t) + 0.4, 0, 1)).astype(np.float32)


def test_the_television_behind_the_order_is_cut_off():
    end = foreground(np.concatenate([speech(1.5, 0.5), speech(2.0, 0.12)]))
    assert end is not None and 1.3 < end / 16000 < 1.9


def test_nothing_is_cut_without_another_voice():
    assert foreground(speech(3.0, 0.5)) is None
    assert foreground(np.concatenate([speech(1.5, 0.5), np.zeros(32000, dtype=np.float32)])) is None
    assert foreground(speech(0.5, 0.5)) is None


def test_missing_files_or_little_memory_leave_it_off(tmp_path, monkeypatch):
    assert second.SecondEars.load(tmp_path, 1) is None
    for name in second.FILES:
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(second, "free_mb", lambda: 500)
    assert second.SecondEars.load(tmp_path, 1) is None


def test_a_broken_second_model_does_not_stop_the_first(tmp_path, monkeypatch):
    def broken(*_):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(second.SecondEars, "load", broken)
    monkeypatch.setattr("jarvis.voice.stt.load_detector", lambda: True)  # It would stay loaded for all other tests.
    recognizer = Recognizer(tmp_path)
    monkeypatch.setattr(recognizer, "_kroko_installed", lambda: True)
    monkeypatch.setattr(recognizer, "_model", lambda name: None)
    recognizer.preload("kroko")
    assert recognizer.second is None


def test_a_slow_moment_does_not_switch_it_off_for_good():
    ears = object.__new__(second.SecondEars)
    ears._pace = 0.6
    assert not ears.quick_enough(3.0)
    assert any(ears.quick_enough(3.0) for _ in range(20))


def test_a_lamp_nobody_has_does_not_switch_the_room(heard):
    assert heard("machte lichter Aussicht.", "Mach die Heidelichte aus.") is None


def test_the_speaker_alone_is_heard_when_the_television_talks_over_the_order(heard, monkeypatch):
    """The second recogniser understands nothing in the mixture and everything in the isolated voice."""
    from benchmarks.stt_eval import the_house

    house, area = the_house()
    voice = np.ones(16000, dtype=np.float32)
    isolator = SimpleNamespace(quick_enough=lambda seconds: True, only=lambda audio: voice)
    recogniser = SimpleNamespace(quick_enough=lambda seconds: True, listen=lambda audio: "Alles aus." if audio is voice else "Haus es.")
    house.stt = SimpleNamespace(kroko=SimpleNamespace(encode=lambda versions: None, listen=lambda sound: []), second=recogniser, isolator=isolator)
    sound = (np.zeros(16000, dtype=np.float32),)
    try:
        assert ear.rescue(house, area, Transcript("Haus es.", "de", -0.6, 0.0, audio=sound)) == "Alles aus."
        assert ear.rescue(house, area, Transcript("Haus es.", "de", -0.15, 0.0, audio=sound)) is None, "no sign of another voice"
        monkeypatch.setattr(ear, "_PATIENCE_S", -1)
        assert ear.rescue(house, area, Transcript("Haus es.", "de", -0.6, 0.0, audio=sound)) is None, "it took too long already"
    finally:
        house.judge.close()


def test_a_question_that_fades_out_without_another_voice_is_not_cut(heard, monkeypatch):
    monkeypatch.setattr(ear, "foreground", lambda audio: 8000)
    monkeypatch.setattr(ear, "step", lambda audio: 8000)
    monkeypatch.setattr(ear, "talks", lambda audio: False)
    monkeypatch.setattr(ear, "_once_more", lambda *_: pytest.fail("cut although nobody else talks"))
    assert heard("Welche Regeln gibt es beim Schafen?", None) is None


def test_a_step_in_loudness_is_found():
    at = step(np.concatenate([speech(1.5, 0.5), speech(1.5, 0.25)]))
    assert at is not None and 1.3 < at / 16000 < 1.8
    assert step(speech(3.0, 0.5)) is None
    assert step(np.concatenate([speech(1.5, 0.2), speech(1.5, 0.5)])) is None, "louder is not the end"


def test_the_voice_sample_is_the_start_of_the_order_repeated():
    order = np.concatenate([np.zeros(8000, dtype=np.float32), speech(1.0, 0.5)])
    sample = isolate.own_voice(order)
    assert sample.size == 48000 and np.max(np.abs(sample[:4000])) > 0.3
    assert isolate.own_voice(np.zeros(500, dtype=np.float32)).size == 48000


def test_isolation_stays_off_without_files_or_memory(tmp_path, monkeypatch):
    assert isolate.Isolator.load(tmp_path, 1) is None
    for name in isolate.FILES:
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(isolate, "free_mb", lambda: 500)
    assert isolate.Isolator.load(tmp_path, 1) is None


def test_a_loud_television_ends_the_recording_and_a_talking_speaker_does_not(monkeypatch):
    monkeypatch.setattr(vad, "_detector", None)
    monkeypatch.setattr(vad, "_VoiceProbability", lambda detector: SimpleNamespace(feed=lambda frame: 0.9))
    monkeypatch.setattr(vad, "_detector", object())

    def ends(sound: np.ndarray) -> float | None:
        ep = vad.Endpointer(vad.VadConfig())
        pcm = (sound * 32767).astype("<i2").tobytes()
        for at in range(0, len(pcm) - vad.FRAME_BYTES + 1, vad.FRAME_BYTES):
            if ep.feed(pcm[at : at + vad.FRAME_BYTES]) != "continue":
                return at / 32000
        return None

    end = ends(np.concatenate([speech(2.0, 0.5), speech(12.0, 0.22)]))
    assert end is not None and 4.0 < end < 5.5
    assert ends(speech(10.0, 0.5)) is None
