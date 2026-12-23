"""Conversation in the house: follow-ups, planned switches, combined orders and devices that do not react."""

import asyncio
import time

import pytest

from jarvis.brain import quick
from jarvis.brain.gemini import claims_state
from jarvis.brain.phrases import DEFAULT, fill
from jarvis.voice.arbitration import AreaSession

from .test_brain_flow import FakeClient, call, run, setup, text  # noqa: F401


def no_gemini(house):
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))


def allow(house, *names):
    for entry in house.catalog.entries():
        if entry.name in names:
            house.catalog.update(entry.short_id, allowed=True)
    return {e.name: e for e in house.catalog.entries()}


def test_a_follow_up_changes_the_device_just_switched(setup):
    house, area, dimmer, gate, sent = setup
    no_gemini(house)
    entries = allow(house, "Rollo Terrasse", "Raumregler Wohnzimmer")
    house.miniserver.structure = house.catalog.structure
    house.miniserver.values.update({"s-0003": 30, "s-0021": 21.0})
    session = AreaSession(area.id)

    def say(sentence):
        reply, done = run(house.coordinator.handle_text(session, area, sentence, "de", None))
        assert done, (sentence, reply)
        return reply

    say("Licht an")
    say("Mach es wieder aus")
    assert sent[-1] == (dimmer.uuid, "off")
    say("Und wieder an")
    assert sent[-1] == (dimmer.uuid, "on")
    assert "auf 45 Prozent" in say("Noch etwas heller")
    assert sent[-1] == (dimmer.uuid, "45")
    say("Auf 60 Prozent")
    assert sent[-1] == (dimmer.uuid, "60")
    say("Fahr die Rollos runter")
    say("Wieder hoch")
    assert sent[-1][0] == entries["Rollo Terrasse"].uuid and sent[-2][0] == entries["Rollo Terrasse"].uuid
    assert sent[-1][1] != sent[-2][1]
    say("Stell die Heizung auf 21 Grad")
    assert "auf 22 Grad" in say("Noch ein Grad wärmer")
    assert sent[-1][0] == entries["Raumregler Wohnzimmer"].uuid


def test_a_follow_up_needs_something_to_follow(setup):
    house, area, dimmer, gate, sent = setup
    house.secrets.delete("gemini.api_key")
    session = AreaSession(area.id)
    reply, done = run(house.coordinator.handle_text(session, area, "Wieder aus", "de", None))
    assert not done and sent == []
    # Another speaker does not inherit the device either.
    run(house.coordinator.handle_text(session, area, "Licht an", "de", "anna"))
    reply, done = run(house.coordinator.handle_text(session, area, "Wieder aus", "de", "ben"))
    assert not done and sent == [(dimmer.uuid, "on")]
    assert quick.followup("Licht aus", {"light"}) is None, "a full command is not a follow-up"
    assert quick.followup("Mach es nicht aus", {"light"}) is None
    assert quick.followup("Wieder aus", {"shading"}) is None


def test_an_unknown_device_is_asked_about_locally(setup):
    """A switching order for a device the house does not have is asked about, not sent to Gemini."""
    house, area, dimmer, gate, sent = setup
    client = FakeClient([])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach die Kaffeemaschine an", "de", None))
    assert "Kaffeemaschine" in reply and reply.endswith("?") and not client.models.calls and sent == []
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Alles aus", "de", None))
    assert done and sent == [(dimmer.uuid, "off")] and not client.models.calls, "every light of this area, locally"
    # Without Gemini the local answer stays.
    house.secrets.delete("gemini.api_key")
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach die Kaffeemaschine an", "de", None))
    assert "kein freigegebenes Gerät" in reply


def test_house_wide_light_question_is_answered_locally(setup):
    house, area, dimmer, gate, sent = setup
    no_gemini(house)
    house.miniserver.structure = house.catalog.structure
    house.miniserver.values["s-0003"] = 0
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Sind alle Lichter aus?", "de", None))
    assert "alle Lichter sind aus" in reply.replace("Alle", "alle") and sent == []
    house.miniserver.values["s-0003"] = 40
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Ist noch irgendwo Licht an?", "de", None))
    assert "Deckenlicht im Wohnzimmer" in reply and sent == []


def test_a_switch_can_be_planned_and_runs_quietly(setup):
    house, area, dimmer, gate, sent = setup
    no_gemini(house)
    spoken = []

    async def say(line, lang, targets, **kwargs):
        spoken.append(line)
        return True

    house.speech.say = say
    session = AreaSession(area.id)
    reply, done = run(house.coordinator.handle_text(session, area, "Mach das Licht in fünf Minuten aus", "de", None))
    assert "In 5 Minuten schalte ich das Deckenlicht aus" in reply and done and sent == [], "nothing is switched yet"
    planned = house.timers.list(area.id)
    assert [t["kind"] for t in planned] == ["action"] and abs(planned[0]["due_at"] - time.time() - 300) < 5
    reply, _ = run(house.coordinator.handle_text(session, area, "Fahr die Rollos um 22 Uhr runter", "de", None))
    assert "nichts vorgemerkt" in reply and sent == [], "blinds are not enabled here: not planned and never switched at once"
    # A planned switch is neither listed nor cancelled as a timer.
    reply, _ = run(house.coordinator.handle_text(session, area, "Wie lange läuft der Timer noch?", "de", None))
    assert reply in [fill(t, anrede="Sir") for t in DEFAULT["de"]["timer_none"]]
    run(house.coordinator.handle_text(session, area, "Brich den Timer ab", "de", None))
    assert len(house.timers.list(area.id)) == 1
    run(house._timer_due(planned[0]))
    assert sent == [(dimmer.uuid, "off")] and spoken == []
    reply, _ = run(house.coordinator.handle_text(session, area, "Vergiss das Vorgemerkte", "de", None))
    assert reply == "Das Vorgemerkte ist gestrichen." and house.timers.list(area.id) == []


def test_time_words_are_only_a_delay_with_a_plain_command():
    assert quick.split_delay("Mach das Licht in fünf Minuten aus") == ("mach das licht aus", 300, None)
    assert quick.split_delay("Mach das Licht erst um halb acht an") == ("mach das licht an", None, "halb acht")
    assert quick.split_delay("Licht in der Küche aus") is None
    assert quick.split_delay("Stell einen Timer in 5 Minuten") is None
    assert quick.split_delay("Erinnere mich um 18 Uhr an den Müll") is None
    assert quick.split_delay("Mach das Licht in 10 Minuten aus wenn es dunkel ist") is None


def test_a_planned_switch_that_fails_is_spoken(setup):
    house, area, dimmer, gate, sent = setup
    zone = next(z for z in house.catalog.zones())
    area = house.areas.update(area.id, zone_uuid=zone["uuid"])
    spoken = []

    async def say(line, lang, targets, **kwargs):
        spoken.append(line)
        return True

    house.speech.say = say
    run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach das Licht in fünf Minuten aus", "de", None))
    house.catalog.update(dimmer.short_id, allowed=False)
    run(house._timer_due(house.timers.list(area.id)[0]))
    assert sent == [] and len(spoken) == 1 and "ließ sich nicht ausführen" in spoken[0]


def test_two_orders_in_one_sentence_run_without_gemini(setup):
    house, area, dimmer, gate, sent = setup
    no_gemini(house)
    entries = allow(house, "Rollo Terrasse")
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht an und Rollos runter", "de", None))
    assert [uuid for uuid, _ in sent] == [dimmer.uuid, entries["Rollo Terrasse"].uuid] and len(done) == 2
    assert "Ich schalte das Deckenlicht ein und das Rollo Terrasse fährt herunter" in reply


def test_a_combined_order_with_an_unclear_part_stays_with_gemini(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([text("Rollos gibt es hier nicht, Sir.")])
    house.brain._genai = lambda: client
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht an und Rollos runter", "de", None))
    assert sent == [] and not done, "nothing is switched before every part is clear"
    assert len(client.models.calls) == 1


def test_after_a_switch_by_gemini_jarvis_says_what_was_sent(setup):
    house, area, dimmer, gate, sent = setup
    house.settings.update({"brain.quick": False})
    assert claims_state("Das Licht ist an.") and claims_state("Gedimmt auf 30 Prozent.") and claims_state("Erledigt, Sir.")
    assert not claims_state("Ich dimme auf 30 Prozent, Sir.") and not claims_state("Gern, etwas gemütlicher.")
    client = FakeClient([call("control", actions=[{"device": dimmer.short_id, "action": "dim", "value": "30"}], reply="Gern, Sir, etwas gemütlicher.")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach es gemütlich", "de", None))
    assert "Ich dimme das Deckenlicht auf 30 Prozent" in reply, "a weak model's wording never reaches the loudspeaker"
    client = FakeClient([call("control", actions=[{"device": dimmer.short_id, "action": "dim", "value": "30"}], reply="Das Licht ist jetzt gedimmt.")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach es gemütlich", "de", None))
    assert "Ich dimme das Deckenlicht auf 30 Prozent" in reply and "gedimmt" not in reply


def test_gemini_repeating_a_switch_sends_it_once(setup):
    """flash-lite called control without a reply, was asked again and switched seven times."""
    house, area, dimmer, gate, sent = setup
    house.settings.update({"brain.quick": False})
    tv = next(e for e in house.catalog.entries() if e.name == "Indirekte Beleuchtung TV")
    house.catalog.update(tv.short_id, allowed=True)
    again = call("control", actions=[{"device": tv.short_id, "action": "on"}, {"device": tv.short_id, "action": "on"}])
    client = FakeClient([again] * 6)
    house.brain._genai = lambda: client
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach das Licht am Fernseher an", "de", None))
    assert sent == [(tv.uuid, "on")], "one order, one pulse"
    assert len(client.models.calls) == 1, "a successful switch is not followed by another question to the model"
    assert done == ["Indirekte Beleuchtung TV: on"]
    assert reply.count("Beleuchtung TV") == 1 and "Erledigt:" not in reply


def test_a_light_that_does_not_react_is_mentioned_once(setup):
    house, area, dimmer, gate, sent = setup
    no_gemini(house)
    zone = next(z for z in house.catalog.zones())
    area = house.areas.update(area.id, zone_uuid=zone["uuid"])
    house.miniserver.structure = house.catalog.structure
    house.miniserver.status = "verbunden"
    house.miniserver.values["s-0003"] = 0
    spoken = []

    async def say(line, lang, targets, **kwargs):
        spoken.append(line)
        return True

    house.speech.say = say

    async def scenario():
        await house.coordinator.handle_text(AreaSession(area.id), area, "Licht an", "de", None)
        assert dimmer.uuid in house.feedback.pending
        house.feedback.expired(dimmer.uuid)  # The five seconds are over and nothing came back.
        await asyncio.sleep(0.8)
        assert len(spoken) == 1 and "Deckenlicht" in spoken[0] and "nicht reagiert" in spoken[0]
        # Already in the wanted state: no report follows, and that is fine.
        house.miniserver.values["s-0003"] = 100
        await house.coordinator.handle_text(AreaSession(area.id), area, "Licht an", "de", None)
        house.feedback.expired(dimmer.uuid)
        await asyncio.sleep(0.8)
        assert len(spoken) == 1
        # It reacted, only differently than asked: that is not "no reaction".
        house.miniserver.values["s-0003"] = 0
        await house.coordinator.handle_text(AreaSession(area.id), area, "Licht an", "de", None)
        house.miniserver._apply(values={"s-0003": 0})
        house.feedback.expired(dimmer.uuid)
        await asyncio.sleep(0.8)
        assert len(spoken) == 1

    run(scenario())


@pytest.mark.parametrize("question", ["Ist das Caraganto offen", "Ist das Dachfenster offen", "Sind die Fenster zu"])
def test_a_new_question_is_no_answer_to_which_device(question):
    """It was taken for the missing device, and the reply told about a lamp nobody had asked for."""
    from jarvis.brain import dialog

    state = {"wants": "device", "text": "{} in der küche an", "noun": "licht"}
    assert dialog.fill(state, question, {}, str) is None
    assert dialog.fill(state, "Die Stehlampe", {}, str) == "stehlampe in der küche an"
