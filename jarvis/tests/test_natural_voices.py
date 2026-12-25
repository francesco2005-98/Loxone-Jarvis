"""Supertonic: plain words instead of phonemes, figures written out."""

import asyncio
import importlib.util
import io
import re
import sys
import threading
import types
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import aiohttp
import numpy as np
import pytest

from jarvis.audio import tts, wav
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


@pytest.fixture
def server(monkeypatch, tmp_path):
    piper = types.ModuleType("piper")
    piper.PiperVoice = piper.SynthesisConfig = object
    monkeypatch.setitem(sys.modules, "piper", piper)
    monkeypatch.setenv("PIPER_VOICES", str(tmp_path))
    (tmp_path / "supertonic").mkdir()
    (tmp_path / "supertonic" / "voice.bin").write_bytes(b"")
    spec = importlib.util.spec_from_file_location("piper_server_natural", Path(__file__).parents[2] / "piper" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_german_is_spoken_with_german_sounds(server):
    """The real library hands out a copy of "extra": a language put into it is lost without a word."""
    import sherpa_onnx

    asked = []

    def generate(text, config):
        assert isinstance(config, sherpa_onnx.GenerationConfig)
        asked.append((config.sid, dict(config.extra)))
        return types.SimpleNamespace(samples=[0.0, 0.1], sample_rate=44100)

    server._natural = types.SimpleNamespace(generate=generate)
    server.synthesize("Guten Abend.", "de_DE-supertonic_f4-high", 1.0)
    server.synthesize("Good evening.", "en_GB-supertonic_m1-high", 1.0)
    assert asked == [(3, {"lang": "de"}), (5, {"lang": "en"})]


def test_a_natural_sentence_starts_at_once_and_is_as_loud_as_piper(server):
    """Supertonic wraps every sentence in half a second of silence and speaks 7 dB below the Piper voices."""
    rate = 44100
    speech = 0.1 * np.sin(np.arange(rate) * 0.05)
    sound = np.concatenate([np.zeros(rate // 2), speech, np.zeros(rate // 2)])
    server._natural = types.SimpleNamespace(generate=lambda text, config: types.SimpleNamespace(samples=sound, sample_rate=rate))
    with wave.open(io.BytesIO(server.synthesize("Guten Abend.", "de_DE-supertonic_f4-high", 1.0))) as clip:
        heard = np.frombuffer(clip.readframes(clip.getnframes()), "<i2") / 32768
    assert 1.05 < heard.size / rate < 1.15
    assert np.flatnonzero(np.abs(heard) > 0.01)[0] / rate < 0.04
    assert 0.14 < np.sqrt(np.mean(heard[np.abs(heard) > 0.02] ** 2)) < 0.18
    assert np.abs(server.levelled(np.array([0.02, -0.5, 0.02]))).max() <= 0.95


def test_only_silence_is_an_error_and_no_empty_file(server):
    server._natural = types.SimpleNamespace(generate=lambda text, config: types.SimpleNamespace(samples=[0.0] * 100, sample_rate=44100))
    with pytest.raises(ValueError):
        server.synthesize("Guten Abend.", "de_DE-supertonic_f4-high", 1.0)


def _client(house, tmp_path, voice):
    house.settings.update({"voice.de": voice})
    client, asked = tts.Piper("http://piper", house.settings, cache_dir=tmp_path / "kept"), []

    async def post(payload):
        asked.append(payload["text"])
        return wav.encode(wav.Pcm(np.full(1000, 500, dtype="<i2"), 22050))

    client._post = post
    return client, asked


def test_an_opening_that_was_said_before_is_not_made_again(house, tmp_path):
    client, asked = _client(house, tmp_path, "de_DE-supertonic_f4-high")

    async def scenario():
        await client.synthesize("Wird gemacht. Das Licht im Bad ist an.", "de")
        assert client.has("Das Licht im Bad ist an. Wird gemacht.", "de")
        return await client.synthesize("Wird gemacht. Das Licht im Flur ist an.", "de")

    audio = asyncio.run(scenario())
    assert sorted(asked) == ["Das Licht im Bad ist an.", "Das Licht im Flur ist an.", "Wird gemacht."]
    assert abs(wav.decode(audio).samples.size - 2000 - round(22050 * tts.NATURAL_GAP_MS / 1000)) <= 1


def test_a_text_is_not_cut_at_an_abbreviation_and_marks_alone_are_not_voiced(house, tmp_path):
    client, asked = _client(house, tmp_path, "de_DE-supertonic_f4-high")
    asyncio.run(client.synthesize("Morgen in St. Pölten, z. B. bei Dr. Meier. … Bis dann!", "de"))
    assert sorted(asked, reverse=True) == ["Morgen in Sankt Pölten, zum Beispiel bei Doktor Meier.", "Bis dann!"]


@pytest.mark.parametrize("voice", ["de_DE-supertonic_f4-high", "de_DE-dii-high"])
def test_an_endless_sentence_goes_in_pieces_and_loses_nothing(house, tmp_path, voice):
    client, asked = _client(house, tmp_path, voice)
    text = ", ".join(f"das Sir Licht im Raum {name}" for name in "abcdefghijklmnopqrstuvwxyzäöüABCDEFGHIJKLMNOPQRSTUVWXYZ")
    asyncio.run(client.synthesize(text, "de"))
    whole = (plain if "supertonic" in voice else tts.pronounce)(text, "de")
    assert len(asked) > 3 and all(len(part) <= tts.PART_CHARS for part in asked)
    assert " ".join(sorted(asked, key=whole.index)) == whole, "also beyond 1500 characters"
    assert all(part.count("[[") == part.count("]]") for part in asked)


def test_a_full_disk_costs_only_the_copy(house, tmp_path, monkeypatch):
    client, asked = _client(house, tmp_path, "de_DE-supertonic_f4-high")

    def full(self, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full)

    async def scenario():
        for _ in range(2):
            assert (await client.synthesize("Das Licht ist an.", "de")).startswith(b"RIFF")
            await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert len(asked) == 1 and not list((tmp_path / "kept").glob("*"))


@pytest.mark.parametrize("text, said", [
    ("Die LED ist an, das WLAN auch.", "Die L-E-D ist an, das Weh-Lan auch."),
    ("Alle Jalousien und die Badjalousie im WC.", "Alle Schalusien und die Badschalusie im Weh-Zeh."),
    ("Unter 0664 1234567.", "Unter null sechs sechs vier, eins zwei drei vier fünf sechs sieben."),
    ("Ich bin 192.168.1.77.", "Ich bin einhundertzweiundneunzig Punkt einhundertachtundsechzig Punkt eins Punkt siebenundsiebzig."),
])
def test_letters_and_long_numbers_are_told_one_by_one(text, said):
    assert plain(text, "de") == said


def test_a_container_that_is_away_for_a_second_costs_no_answer(house, tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "RETRY_AFTER_S", 0.01)
    client, asked = _client(house, tmp_path, "de_DE-supertonic_f4-high")
    speak, refusals = client._post, [aiohttp.ClientConnectionError()] * 2

    async def post(payload):
        if refusals:
            raise refusals.pop()
        return await speak(payload)

    client._post = post
    asyncio.run(client.synthesize("Das Licht ist an.", "de"))
    assert asked == ["Das Licht ist an."]
    refusals.extend([aiohttp.ClientConnectionError()] * 3)
    with pytest.raises(aiohttp.ClientConnectionError):
        asyncio.run(client.synthesize("Das Licht ist aus.", "de"))


def test_two_rooms_are_voiced_side_by_side(server):
    """One after the other, the second room waited for the first one's whole answer."""
    both = threading.Barrier(2, timeout=5)

    def generate(text, config):
        both.wait()
        return types.SimpleNamespace(samples=[0.0, 0.1], sample_rate=44100)

    server._natural = types.SimpleNamespace(generate=generate)
    with ThreadPoolExecutor(2) as pool:
        said = list(pool.map(lambda text: server.synthesize(text, "de_DE-supertonic_f4-high", 1.0), ("Guten Abend.", "Gute Nacht.")))
    assert all(audio.startswith(b"RIFF") for audio in said)
