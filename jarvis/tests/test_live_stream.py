"""Live mode with real sound timing: every order that begins with "Jarvis" is carried out once and whole, whenever it is
spoken. JARVIS_SIM_SEEDS=20 runs it longer."""

import asyncio
import os

import pytest

from .sim_live import LiveSim

SEEDS = int(os.environ.get("JARVIS_SIM_SEEDS", "2"))
MOMENTS = ("calm", "tv", "thinking", "speaking", "over the end", "after", "bare", "room", "twice")


async def order_at(sim, moment, order):
    rng = sim.rng

    async def passed(end, low, high):
        await asyncio.sleep(end - sim.loop.time() + rng.uniform(low, high))

    if moment == "tv":
        await passed(sim.say("Heute gab es Regen im Norden"), 0.75, 1.6)
    elif moment == "room":
        await passed(sim.say("Jarvis Vorher Rollo zu"), 4, 7)
        await passed(sim.say("Heute gab es Regen im Norden"), 0.75, 1.2)
    elif moment == "over the end":
        sim.say("Jarvis Vorher Rollo zu")
        while sim.session.phase != "speaking":
            await asyncio.sleep(0.02)
        await asyncio.sleep(max(0, sim.speak_s(sim.replies()[-1]) + rng.uniform(-0.5, 0.3)))
    elif moment in ("thinking", "speaking", "after"):
        await passed(sim.say("Jarvis Vorher Rollo zu"), *{"thinking": (0.8, 1.5), "speaking": (1.5, 3.5), "after": (3.5, 6.5)}[moment])
    if moment == "bare":
        await passed(sim.say("Jarvis"), 1, 6)
        sim.say(order)
    else:
        sim.say(f"Jarvis Jarvis {order}" if moment == "twice" else f"Jarvis {order}")


@pytest.mark.parametrize("detector", [True, False])
@pytest.mark.parametrize("seed", range(SEEDS))
def test_every_order_is_heard_whole(house, monkeypatch, seed, detector):
    sim = LiveSim(house, monkeypatch, seed, detector)
    wrong = []

    async def go():
        for number, moment in enumerate(MOMENTS * 2):
            order, start = f"Auftrag{number % 9} Licht an", sim.loop.time()
            await order_at(sim, moment, order)
            await asyncio.sleep(12)
            got = [text for at, text in sim.handled if at >= start and "Vorher" not in text]
            said = [m["text"] for at, m in sim.sent if at >= start and m["type"] == "reply" and order in m["text"]]
            if got != [order] or len(said) != 1 or sim.session.phase != "idle":
                wrong.append((number, moment, got, said, sim.session.phase))

    sim.run(go)
    assert not wrong


def test_the_loudspeaker_after_an_answer_is_no_reply(house, monkeypatch):
    """In a follow-up window its ringing would be taken for a sentence, and one nobody said ends the conversation."""
    house.settings.update({"voice.free_followup": True})
    sim = LiveSim(house, monkeypatch, 1)

    listened = []
    enqueue = sim.session._enqueue
    sim.session._enqueue = lambda item: listened.append(item) or enqueue(item)

    async def go():
        sim.say("Jarvis Licht an")
        while sim.session.phase != "followup":
            if "tail" not in sim.words and sim.session.phase == "speaking" and sim.session.segmenter.speaking is False:
                sim.words.append("tail")
                end = sim.speak_s(sim.replies()[-1])
                sim.say("Hall", delay=end, gap=0.0, only_s=0.18)
            await asyncio.sleep(0.01)
        before = len(listened)
        await asyncio.sleep(1.5)
        assert sim.session.phase == "followup" and len(sim.session.segmenter.speech_ends) == 2 and len(listened) == before == 1
        sim.say("und im Flur auch")
        await asyncio.sleep(6)
        assert [t for _, t in sim.handled] == ["Licht an", "und im Flur auch"]

    sim.run(go)


def test_the_name_twice_is_one_call():
    from jarvis.voice.wake import split_wake

    assert split_wake("Jarvis. Jarvis.") == (True, "")
    assert split_wake("Jarvis, äh Jarvis, Licht aus") == (True, "Licht aus")
    assert split_wake("Hey Jarvis, jarvisähnlich") == (True, "jarvisähnlich")


def test_a_whole_order_needs_only_a_short_pause(house, monkeypatch):
    """As at the boards. A pause in the middle of a sentence that is not whole yet still waits."""
    house.settings.update({"voice.fast_end": True})
    monkeypatch.setattr(house.coordinator, "_fast_order", lambda text, session, area: text.endswith("Licht an"))
    sim = LiveSim(house, monkeypatch, 1)
    sim.stt_s = lambda: 0.1
    waited = {}

    async def go():
        for order in ("Licht an", "Rollo zu"):
            end = sim.say(f"Jarvis {order}")
            await asyncio.sleep(10)
            waited[order] = sim.handled[-1][0] - end
        sim.say("Jarvis Licht an")
        sim.say("im Flur", delay=4 * 0.36 + 0.1)  # goes on after a breath
        await asyncio.sleep(10)

    sim.run(go)
    assert waited["Licht an"] < 0.68 and waited["Rollo zu"] > waited["Licht an"] + 0.1
    assert [text for _, text in sim.handled] == ["Licht an", "Rollo zu", "Licht an im Flur"]


def test_large_sound_is_announced_to_the_browser(house):
    from jarvis.voice.live import LiveSession

    sent = []

    async def go():
        async def send(message):
            sent.append(message)

        live = LiveSession(house, send)
        await live.send({"type": "reply", "audio": "A" * 50_000})
        await live.send({"type": "reply", "audio": "A" * 100})

    asyncio.run(go())
    assert [m["type"] for m in sent] == ["sending", "reply", "reply"] and sent[0]["bytes"] == 50_000
