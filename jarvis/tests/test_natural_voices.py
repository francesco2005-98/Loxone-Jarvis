"""Supertonic: plain words instead of phonemes, figures written out."""

import importlib.util
import re
import sys
import types
from pathlib import Path

import pytest

from jarvis.audio import tts
from jarvis.audio.pronounce import plain
from jarvis.audio.spoken import figures, whole


@pytest.mark.parametrize("text, said", [
    ("Die Heizung steht auf 21,5 °C.", "Die Heizung steht auf einundzwanzig Komma fünf Grad."),
    ("Es ist 10:30 Uhr.", "Es ist zehn Uhr dreißig."),
    ("Es ist 1 Uhr.", "Es ist ein Uhr."),
    ("Das Licht steht auf 45 %.", "Das Licht steht auf fünfundvierzig Prozent."),
    ("Noch 3.500 Watt.", "Noch dreitausendfünfhundert Watt."),
    ("Wir haben 2026.", "Wir haben zweitausendsechsundzwanzig."),
    ("Es sind 0,05 Liter.", "Es sind null Komma null fünf Liter."),
    ("Code 007", "Code null null sieben"),
    ("Okay, Jarvis.", "Okay, Jarvis."),
])
def test_figures_are_written_out(text, said):
    assert plain(text, "de") == said


def test_nothing_unspeakable_is_left():
    said = plain("Am 24.12.2026 um 8:05 Uhr: 1.234.567 €, 99,9 % und [[dʒˈɑːvɪs]] A7", "de")
    assert not re.search(r"\d|%|€|\[\[", said)


@pytest.mark.parametrize("number, said", [(100, "einhundert"), (101, "einhunderteins"), (1001, "eintausendeins"), (21000, "einundzwanzigtausend"),
                                          (101000, "einhunderteintausend"), (1000000, "eine Million"), (2000003, "zwei Millionen drei")])
def test_whole_numbers(number, said):
    assert whole(number) == said and figures(str(number)) == said


def test_only_the_natural_voices_get_plain_text(house):
    piper = tts.PiperClient if hasattr(tts, "PiperClient") else type(house.piper)
    payload = lambda voice: piper._payload(house.piper, "Okay, 21 Grad.", "de", voice)["text"]
    assert payload("de_DE-supertonic_f4-high") == "Okay, einundzwanzig Grad."
    assert "[[" in payload("de_DE-dii-high")


def test_german_is_spoken_with_german_sounds(monkeypatch, tmp_path):
    """The real library hands out a copy of "extra": a language put into it is lost without a word."""
    import sherpa_onnx

    piper = types.ModuleType("piper")
    piper.PiperVoice = piper.SynthesisConfig = object
    monkeypatch.setitem(sys.modules, "piper", piper)
    monkeypatch.setenv("PIPER_VOICES", str(tmp_path))
    (tmp_path / "supertonic").mkdir()
    (tmp_path / "supertonic" / "voice.bin").write_bytes(b"")
    spec = importlib.util.spec_from_file_location("piper_server_natural", Path(__file__).parents[2] / "piper" / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    asked = []

    def generate(text, config):
        assert isinstance(config, sherpa_onnx.GenerationConfig)
        asked.append((config.sid, dict(config.extra)))
        return types.SimpleNamespace(samples=[0.0, 0.1], sample_rate=44100)

    server._natural = types.SimpleNamespace(generate=generate)
    server.synthesize("Guten Abend.", "de_DE-supertonic_f4-high", 1.0)
    server.synthesize("Good evening.", "en_GB-supertonic_m1-high", 1.0)
    assert asked == [(3, {"lang": "de"}), (5, {"lang": "en"})]
