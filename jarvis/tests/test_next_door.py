"""One sentence through an open door: the boards of two rooms hear it, and only the room it was spoken in carries it out."""

import asyncio

import numpy as np
import pytest

from jarvis.voice.arbitration import Earshot

from .sim_boards import CHUNK_S, Sim


class Voice:
    """Syllables of changing colour and strength, one course per seed."""

    def __init__(self, seed: int, seconds: float = 2.2):
        rng = np.random.default_rng(seed)
        n = int(16000 * seconds)
        t, self.sound, at = np.arange(n) / 16000, np.zeros(n), 0.0
        while at < seconds - 0.1:
            length = rng.uniform(0.09, 0.26)
            part = (t >= at) & (t < at + length)
            shape = np.sin(np.pi * (t[part] - at) / length)
            for f in (rng.uniform(130, 220), rng.uniform(300, 800), rng.uniform(900, 2400), rng.uniform(2500, 3500)):
                self.sound[part] += shape * rng.uniform(0.1, 1) * np.sin(2 * np.pi * f * t[part])
            at += length + rng.choice([0.0, 0.03, 0.09])
        self.sound *= 6000

    def piece(self, start: float, gain: float, rng) -> bytes:
        n = int(16000 * CHUNK_S)
        out, begin = rng.normal(0, 25, n), round(start * 16000)
        a, b = max(0, begin), min(self.sound.size, begin + n)
        if b > a:
            out[a - begin : b - begin] += self.sound[a:b] * gain
        return np.clip(out, -32768, 32767).astype("<i2").tobytes()


def house_of(house, monkeypatch, seed, areas):
    sim = Sim(house, monkeypatch, seed, areas=areas)
    noise = np.random.default_rng(seed)
    sim.speakers = []  # (when, voice, {area: how loud it is there})

    def sound_at(board):
        now, total = sim.loop.time(), np.zeros(int(16000 * CHUNK_S))
        for start, voice, gains in sim.speakers:
            total += np.frombuffer(voice.piece(now - start, gains.get(board.mic.area_id, 0) * (1 if board.loud else 0.8), noise), dtype="<i2")
        return np.clip(total, -32768, 32767).astype("<i2").tobytes()

    monkeypatch.setattr(sim, "sound_at", sound_at)
    return sim


def call(sim, voice, text, gains):
    sim.speakers.append((sim.loop.time() + 0.15, voice, gains))
    for area in gains:
        sim.say(area, text, length=voice.sound.size / 16000)


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("areas", [(1, 1), (1, 2), (2, 1), (2, 2)])
def test_the_room_next_door_stays_silent(house, monkeypatch, seed, areas):
    sim = house_of(house, monkeypatch, seed, areas)
    here, there = [a.id for a in house.areas.list()]
    if seed % 2:
        here, there = there, here

    async def go():
        call(sim, Voice(seed), "Licht aus", {here: 1.0, there: 0.35})
        await asyncio.sleep(20)
        assert sim.handled == [(here, "Licht aus")]
        await sim.settle()

    sim.run(go)
    assert not sim.failures, sim.failures


@pytest.mark.parametrize("seed", range(6))
def test_two_people_in_two_rooms_are_both_heard(house, monkeypatch, seed):
    sim = house_of(house, monkeypatch, seed, (1, 2))
    here, there = [a.id for a in house.areas.list()]

    async def go():
        call(sim, Voice(100 + seed), "Licht aus", {here: 1.0})
        call(sim, Voice(200 + seed), "Rollo zu", {there: 0.6})
        await asyncio.sleep(20)
        assert sorted(sim.handled) == sorted([(here, "Licht aus"), (there, "Rollo zu")])
        await sim.settle()

    sim.run(go)
    assert not sim.failures, sim.failures


def test_a_television_next_door_does_not_make_that_room_the_louder_one():
    rng = np.random.default_rng(1)
    voice, near, far = Voice(5), Earshot(), Earshot()
    for number in range(18):
        near.feed(voice.piece(number * CHUNK_S, 0.5, rng), number * CHUNK_S)
        loud = np.frombuffer(voice.piece(number * CHUNK_S, 0.15, rng), dtype="<i2") + rng.normal(0, 1500, int(16000 * CHUNK_S))
        far.feed(loud.astype("<i2").tobytes(), number * CHUNK_S)
    assert near.level() > far.level()
