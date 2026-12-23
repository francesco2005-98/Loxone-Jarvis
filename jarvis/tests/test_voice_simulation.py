import asyncio
import os

import pytest

from .sim_boards import Sim

SEEDS = int(os.environ.get("JARVIS_SIM_SEEDS", "3"))
ROUGH = {"setup": 0.1, "listen": 0.15, "announce": 0.1, "silent": 0.05, "endless": 0.05, "stt_error": 0.05, "stt_hang": 0.02,
         "stt_empty": 0.1, "piper": 0.05, "brain_error": 0.05, "brain_hang": 0.02, "run_end_lost": 0.1, "half_open": 0.5}


async def storm(sim, steps, rng):
    areas = [a.id for a in sim.house.areas.list()]
    for step in range(steps):
        area = rng.choice(areas)
        kind = rng.choice(["command"] * 5 + ["bare", "followup", "followup", "false", "tv", "drop", "mute", "announce", "hello", "twice"])
        if kind == "command":
            sim.say(area, f"Befehl {step}")
        elif kind == "bare":
            sim.say(area, "Jarvis", length=0.4)
            sim.loop.call_later(rng.uniform(1, 4), lambda: sim.say(area, f"Nachsatz {step}", wake=False))
        elif kind == "followup":
            sim.say(area, rng.choice(["ja", f"und im Bad auch {step}"]), wake=False)
        elif kind == "false":
            rng.choice(sim.boards).hears_wake()
        elif kind == "tv":
            sim.say(area, f"Fernseher {step}", wake=False, length=rng.uniform(1, 12))
        elif kind == "drop":
            await sim.drop(rng.choice(sim.boards), rng.choice([0.1, 2, 20]))
        elif kind == "mute":
            board = rng.choice(sim.boards)
            board.sends = False
            sim.loop.call_later(rng.uniform(1, 8), setattr, board, "sends", True)
        elif kind == "announce":
            sim.house.background(sim.house.speech.say(f"Durchsage {step}.", "de", sim.house.areas.list()), "tell")
        elif kind == "hello":
            board = rng.choice(sim.boards)
            for _ in range(rng.choice([1, 2])):
                sim.house.background(sim.house.mics.hello(board.mic.name, board.mic.host, None), "hello")
        elif kind == "twice":
            sim.say(area, f"Befehl {step}")
            sim.loop.call_later(rng.uniform(0.3, 6), lambda: sim.say(area, f"Korrektur {step}"))
        await asyncio.sleep(rng.choice([0.1, 0.5, 1, 2, 4, 8, 15]))
        if step % 10 == 9:
            await sim.settle()
            assert not sim.failures, "\n".join(sim.failures + sim.history[-30:] + [str(p) for p in sim.player.played[-20:]])


@pytest.mark.parametrize("seed", range(SEEDS))
def test_storm(house, monkeypatch, seed):
    sim = Sim(house, monkeypatch, seed, ROUGH)
    sim.run(lambda: storm(sim, 100, sim.rng))


async def heard_request(sim, number, area):
    """One clear order at a good moment for trouble. It is carried out once, and the speaker hears something."""
    rng, loop, house = sim.rng, sim.loop, sim.house
    here = [b for b in sim.boards if b.mic.area_id == area]
    before = rng.choice(["calm", "tail", "over", "false", "announce", "reconnect", "timeout", "asked", "bare"])
    if before in ("tail", "over", "asked"):
        sim.say(area, f"Vorher {number}")
        while area not in house.coordinator.speaking:
            await asyncio.sleep(0.05)
        if before == "tail":
            while area in house.coordinator.speaking or house.coordinator._streams:
                await asyncio.sleep(0.05)
            await asyncio.sleep(rng.uniform(0, 1.2))
        elif before == "asked":
            await asyncio.sleep(rng.uniform(3, 9))
        else:
            await asyncio.sleep(rng.uniform(0, 1))
    elif before == "false":
        rng.choice(here).hears_wake()
        await asyncio.sleep(rng.uniform(1.8, 7))
    elif before == "announce":
        house.background(house.speech.say(f"Durchsage {number}.", "de", house.areas.list()), "tell")
        await asyncio.sleep(rng.uniform(0, 3))
    elif before == "reconnect":
        await sim.drop(rng.choice(here), 0.1)
        await asyncio.sleep(3)
    elif before == "timeout":
        rng.choice(here).hears_wake()
        await asyncio.sleep(rng.uniform(4, 6))
    text = f"Auftrag {number}"
    start = loop.time()
    count = len(sim.player.played)
    if before == "bare":
        sim.say(area, "Jarvis", length=0.4)
        await asyncio.sleep(rng.uniform(2.5, 6))
        sim.say(area, text, wake=False)
        woken = here
    else:
        woken = sim.say(area, text)
    await asyncio.sleep(30)
    if not woken:
        return before + " (kein Board bereit)"
    found = [t for a, t in sim.handled if a == area and text in t]
    player = int(sim.zones[area].details["playerid"])
    spoken = [t for at, p, t in sim.player.played[count:] if p == player and at > start + 1 and not t.startswith("Durchsage")]
    if len(found) != 1 or not spoken:
        sim.fail(f"{text} after {before}: handled {found}, heard {spoken}")
    await sim.settle(40)
    assert not sim.failures, "\n".join(sim.failures + sim.history[-25:] + [str(p) for p in sim.player.played[-5:]]
                                        + [str(e["notes"]) for e in house.voicelog.list(5)])
    return before


@pytest.mark.parametrize("seed", range(SEEDS))
def test_every_request(house, monkeypatch, seed):
    sim = Sim(house, monkeypatch, seed)
    areas = [a.id for a in house.areas.list()]
    seen = []

    async def go():
        for number in range(40):
            seen.append(await heard_request(sim, number, sim.rng.choice(areas)))

    sim.run(go)
    print(seen)
