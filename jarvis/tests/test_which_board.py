"""Two boards in one room heard "Jarvis": the one that hears the voice most clearly listens on, not the one with the most noise."""

import numpy as np
import pytest

from jarvis.voice.arbitration import Earshot, AreaSession

from .test_next_door import Voice

SIZE = 512


def board(voice, gain, noise, seed, seconds=0.4, start=0.3):
    """The decision window at one board: the voice this loud and a steady noise of its own."""
    rng = np.random.default_rng(seed)
    first, n = int(start * 16000), int(seconds * 16000) // SIZE * SIZE
    return voice.sound[first : first + n] * gain + rng.normal(0, noise, n)


def chosen(**boards):
    session = AreaSession("wohn")
    for name in boards:
        session.offer(name, True)
    for name, sound in boards.items():
        pcm = np.clip(sound, -32768, 32767).astype("<i2").tobytes()
        for i in range(0, len(pcm), SIZE * 2):
            session.feed(name, pcm[i : i + SIZE * 2])
    winner, losers = session.decide()
    assert sorted([winner, *losers]) == sorted(boards)
    return winner


def share(case):
    return sum(case(Voice(seed), seed) for seed in range(40)) / 40


@pytest.mark.parametrize("noise", [900, 2500, 6000])
def test_the_board_beside_a_fan_loses(noise):
    assert share(lambda v, s: chosen(far=board(v, 0.3, noise, s), near=board(v, 1.0, 30, s + 99)) == "near") >= 0.9


def test_a_more_sensitive_board_does_not_win_every_time():
    """Four times the gain lifts voice and noise alike. 0.4 s often hold no gap that shows the noise, so this is no
    certainty: by loudness alone the far board won all 40."""
    assert share(lambda v, s: chosen(far=4 * board(v, 0.3, 60, s), near=board(v, 1.0, 60, s + 99)) == "near") >= 0.6


def test_a_soft_voice_nearby_beats_the_noise_further_away():
    assert share(lambda v, s: chosen(far=board(v, 0.03, 1500, s), near=board(v, 0.1, 30, s + 99)) == "near") >= 0.9


def test_equally_clear_boards_are_told_apart_by_loudness():
    assert share(lambda v, s: chosen(far=0.4 * board(v, 1.0, 20, s), near=board(v, 1.0, 20, s)) == "near") >= 0.9


def test_a_board_that_sends_zeros_or_nothing_does_not_win():
    voice = Voice(3)
    late = board(voice, 0.3, 900, 1)
    late[: 6 * SIZE] = 0  # its microphone starts late
    assert chosen(late=late, near=board(voice, 1.0, 30, 2)) == "near"
    assert chosen(silent=np.zeros(0), near=board(voice, 1.0, 30, 2)) == "near"


def test_between_rooms_the_speaker_counts_and_not_the_clear_sound():
    """A fan beside the speaker: the quiet room next door hears more clearly and still must not take the sentence."""
    for seed in range(10):
        voice, here, there = Voice(seed), Earshot(), Earshot()
        here.feed(board(voice, 1.0, 1200, seed, 2.0, 0).astype("<i2").tobytes(), 2.0)
        there.feed(board(voice, 0.25, 30, seed, 2.0, 0).astype("<i2").tobytes(), 2.0)
        assert here.level() > there.level()


def test_a_board_that_has_sent_nothing_yet_is_no_match():
    heard = Earshot()
    heard.feed(board(Voice(1), 1.0, 30, 1, 1.0, 0).astype("<i2").tobytes(), 1.0)
    assert not heard.same_voice(Earshot()) and not Earshot().same_voice(heard) and heard.louder(Earshot()) == 1.0
