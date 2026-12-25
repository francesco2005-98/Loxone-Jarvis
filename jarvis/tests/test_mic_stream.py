"""The sound of the boards as the radio delivers it: jitter, gaps, a reboot in the middle of a sentence."""

import asyncio
import os

import pytest

from jarvis.brain.tools import Pending
from jarvis.voice import mics as mics_module

from .sim_boards import CHUNK_S, Sim
from .test_voice_simulation import ROUGH, storm

SEEDS = int(os.environ.get("JARVIS_SIM_SEEDS", "3"))
AGAIN = mics_module.TORN


def one_sentence(house, monkeypatch, at, gap, *, seed=1, **sentence):
    """A sentence of two seconds; `at` seconds after its start the board has no radio for `gap` seconds."""
    sim = Sim(house, monkeypatch, seed, areas=(1,))
    area = house.areas.list()[0].id

    async def go():
        sim.say(area, "Licht in der Küche aus", length=2.0, **sentence)
        await asyncio.sleep(at)
        sim.boards[0].gap_until = sim.loop.time() + gap
        await sim.settle(60)

    sim.run(go)
    assert not sim.failures, sim.failures
    return [text for _, text in sim.handled], [text for _, _, text in sim.player.played]


@pytest.mark.parametrize("at, gap", [(0.5, 1.5), (1.4, 1.2), (0.9, 2.0), (0.9, 3.0), (1.5, 5.0)])
def test_an_order_with_a_hole_is_not_carried_out(house, monkeypatch, at, gap):
    """Without its middle "Licht in der Küche aus" is "Licht aus", in another room."""
    handled, spoken = one_sentence(house, monkeypatch, at, gap)
    assert handled == [] and spoken == [AGAIN]


@pytest.mark.parametrize("at, gap", [(0.5, 0.3), (0.9, 0.6), (1.5, 0.5)])
def test_a_late_packet_costs_nothing(house, monkeypatch, at, gap):
    """What the board could keep arrives in one go, and the sentence is whole."""
    handled, spoken = one_sentence(house, monkeypatch, at, gap)
    assert handled == ["Licht in der Küche aus"] and AGAIN not in spoken


def test_a_gap_after_the_last_word_costs_nothing(house, monkeypatch):
    handled, spoken = one_sentence(house, monkeypatch, 2.8, 1.5)
    assert handled == ["Licht in der Küche aus"] and AGAIN not in spoken


def test_a_reboot_in_the_middle_of_a_sentence_is_not_the_end_of_it(house, monkeypatch):
    """The dead link still looks open. The sound simply stops."""
    sim = Sim(house, monkeypatch, 1, areas=(1,))
    area = house.areas.list()[0].id

    async def go():
        sim.say(area, "Rollos in der Küche runter", length=2.0)
        await asyncio.sleep(1.0)
        sim.boards[0].sends = False
        await asyncio.sleep(10)
        assert sim.handled == [] and [text for _, _, text in sim.player.played] == [AGAIN]
        sim.boards[0].sends = True
        sim.say(area, "Und jetzt ganz")
        await asyncio.sleep(20)
        assert [text for _, text in sim.handled] == ["Und jetzt ganz"]
        await sim.settle()

    sim.run(go)
    assert not sim.failures, sim.failures


def test_television_with_a_gap_gets_no_answer(house, monkeypatch):
    """In a follow-up window nobody has to be speaking to him."""
    sim = Sim(house, monkeypatch, 1, areas=(1,))
    house.settings.update({"voice.free_followup": True})
    area = house.areas.list()[0].id

    async def answer(session, area, text, lang, *a, **k):
        return "Erledigt.", []

    house.coordinator.handle_text = answer

    async def go():
        sim.say(area, "Licht an")
        while "Erledigt." not in [text for _, _, text in sim.player.played]:
            await asyncio.sleep(0.1)
        while sim.boards[0].state != "streaming":
            await asyncio.sleep(0.1)
        sim.say(area, "Fernseher", wake=False, length=4)
        await asyncio.sleep(2)
        sim.boards[0].gap_until = sim.loop.time() + 1.5
        await sim.settle()

    sim.run(go)
    assert not sim.failures, sim.failures
    assert [text for _, _, text in sim.player.played] == ["Erledigt."]


@pytest.mark.parametrize("seed", range(SEEDS))
def test_storm_over_bad_radio(house, monkeypatch, seed):
    """The long random run with gaps in the radio on top: afterwards every room is free and every board hears."""
    sim = Sim(house, monkeypatch, 1000 + seed, ROUGH)
    clear = []

    async def radio():
        while True:
            await asyncio.sleep(sim.rng.uniform(0.2, 3))
            sim.rng.choice(sim.boards).gap_until = sim.loop.time() + sim.rng.choice([CHUNK_S, 0.3, 0.8, 1.5, 3, 5])

    async def go():
        settle = sim.settle

        async def calm(seconds=200.0):
            task.cancel()
            await settle(seconds)
            clear.append(True)

        sim.settle = calm
        for _ in range(6):
            task = asyncio.ensure_future(radio())
            await storm(sim, 10, sim.rng)

    sim.run(go)
    assert len(clear) == 6 and not sim.failures


@pytest.mark.parametrize("gap", [1.5, 3.0])
@pytest.mark.parametrize("late", [False, True])
def test_a_question_survives_a_torn_answer(house, monkeypatch, gap, late):
    """The yes to the gate had a hole: it is not taken for a yes, and the one said again is heard without "Jarvis".
    The question does not live longer for it."""
    sim = Sim(house, monkeypatch, 1, areas=(1,))
    house.settings.update({"voice.followup_s": 20})
    area, coordinator, heard = house.areas.list()[0].id, house.coordinator, []

    async def answer(session, where, text, *args, **kwargs):
        heard.append((text, session.pending is not None))
        if len(heard) > 1:
            return "Gut.", []
        session.pending = Pending("control", "Soll ich das Garagentor öffnen?", [], lang="de", created=sim.loop.time())
        return session.pending.question, []

    coordinator.handle_text = answer

    async def go():
        sim.say(area, "Garagentor auf")
        while not (run := coordinator.runs.get("m1")) or run.kind != "followup":
            await asyncio.sleep(0.05)
        asked = coordinator.session(area).pending.created
        await asyncio.sleep(7 if late else 0)
        sim.say(area, "Ja bitte", wake=False, length=1.5)
        await asyncio.sleep(0.9)
        sim.boards[0].gap_until = sim.loop.time() + gap
        await asyncio.sleep(8)
        assert heard == [("Garagentor auf", False)] and sim.player.played[-1][2] == AGAIN
        assert sim.loop.time() < coordinator.session(area).followup_until <= asked + 30
        await asyncio.sleep(max(0, asked + 30.5 - sim.loop.time()) if late else 0)
        sim.say(area, "Ja bitte", wake=False)
        await asyncio.sleep(5)
        await sim.settle(60)

    sim.run(go)
    assert heard[1:] == ([] if late else [("Ja bitte", True)])
    assert not sim.failures, sim.failures
