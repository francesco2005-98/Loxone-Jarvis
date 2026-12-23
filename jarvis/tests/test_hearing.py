"""Hearing a sentence in a room: its start and end, the names the recogniser leans on, and near misses."""

import numpy as np
import pytest

from jarvis.voice import vad
from jarvis.voice.vad import FRAME_BYTES, Endpointer, VadConfig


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
