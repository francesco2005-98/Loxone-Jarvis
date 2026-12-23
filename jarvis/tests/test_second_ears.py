"""The second look at a sentence that led to nothing: without the television, and with a second recogniser."""

from types import SimpleNamespace

import numpy as np
import pytest

from jarvis.voice import ear, second
from jarvis.voice.stt import Recognizer, Transcript, foreground


@pytest.fixture
def heard(monkeypatch):
    """rescue() in the simulated house. Kroko heard `first`, the second recogniser hears `other`."""
    from benchmarks.stt_eval import the_house

    house, area = the_house()
    asked = []

    def run(first: str, other: str | None, confidence: float = -0.4, slow: bool = False):
        engine = SimpleNamespace(quick_enough=lambda seconds: not slow, listen=lambda audio: asked.append(audio.size) or other)
        house.stt = SimpleNamespace(kroko=SimpleNamespace(), second=None if other is None else engine)
        asked.clear()
        return ear.rescue(house, area, Transcript(first, "de", confidence, 0.0, audio=(np.zeros(16000, dtype=np.float32),)))

    run.asked = asked
    yield run
    house.judge.close()


def test_the_second_recogniser_saves_an_order(heard):
    assert heard("als aus.", "Alles aus.") == "Alles aus."
    assert heard("Krab.", "Im Kinderzimmer reichen 19 Grad.") == "Im Kinderzimmer reichen 19 Grad."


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
