"""Conversation holds: the server decides the action, Gemini only the words."""

import asyncio
import json

from jarvis.brain.affair import reaction
from jarvis.brain.gemini import BrainUnavailable
from jarvis.loxone.protocol import Reply
from jarvis.loxone.structure import parse
from jarvis.voice.arbitration import AreaSession

STRUCTURE = {
    "lastModified": "2026-11-01 10:00:00",
    "msInfo": {"serialNr": "504F00000001", "msName": "Zuhause"},
    "rooms": {"r-wohn": {"name": "Wohnzimmer"}},
    "cats": {"c-licht": {"name": "Beleuchtung", "type": "lights"}},
    "controls": {
        "lc": {
            "name": "Licht Wohnzimmer",
            "type": "LightControllerV2",
            "uuidAction": "10000000-0000-0001-ffff000000000001",
            "room": "r-wohn",
            "cat": "c-licht",
            "states": {"activeMoods": "s-active", "moodList": "s-moods"},
        },
        "door": {
            "name": "Terrassentür",
            "type": "Window",
            "uuidAction": "10000000-0000-0002-ffff000000000001",
            "room": "r-wohn",
            "states": {"position": "s-door"},
        },
    },
}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def prepare(house, door_open=True):
    structure = parse(STRUCTURE)
    house.miniserver.structure = structure
    house.catalog.sync(structure)
    light = next(e for e in house.catalog.entries() if e.type == "LightControllerV2")
    door = next(e for e in house.catalog.entries() if e.name == "Terrassentür")
    house.catalog.update(light.short_id, allowed=True)
    house.catalog.update(door.short_id, allowed=True)
    light = house.catalog.get(light.short_id)
    house.miniserver.texts["s-moods"] = json.dumps([{"id": 0, "name": "Aus"}, {"id": 7, "name": "Gute Nacht"}])
    house.miniserver.values["s-door"] = 1.0 if door_open else 0.0
    area = house.areas.create("Wohnen")
    area = house.areas.update(area.id, rooms=["Wohnzimmer"])
    person = house.people.create("Luca", "sir", "")
    sent = []

    async def command(uuid, cmd):
        sent.append((uuid, cmd))
        return Reply("ok", "1", 200)

    house.miniserver.command = command
    house.miniserver.status = "verbunden"
    return area, person["id"], sent, light


def scripted(house, lines):
    spoken = []

    async def speak(turn, history, instruction):
        spoken.append((turn.text, instruction))
        for needle, line in lines:
            if needle in turn.text:
                return line
        return lines[-1][1]

    async def answer(turn, history):
        spoken.append((turn.text, "answer"))
        return "Bis neun, Sir.", history

    house.brain.speak = speak
    house.brain.answer = answer
    return spoken


def test_reaction_reads_the_hint_without_a_phrase_book():
    assert reaction("Ich weiß") == "ack"
    assert reaction("Die bleibt heute offen") == "ack"
    assert reaction("Ich weiß, wir sitzen noch draußen") == "ack"
    assert reaction("Welche Tür?") == "question"
    assert reaction("Regnet es denn heute Nacht?") == "question"
    assert reaction("Warte, ich mache sie noch zu") == "pause"
    assert reaction("Lass es für heute") == "cancel"
    assert reaction("Was würde ich nur ohne dich tun") == "unclear"


def test_good_night_waits_for_the_open_door_and_runs_once(house):
    area, person, sent, light = prepare(house)
    spoken = scripted(house, [("Gute Nacht", "Darf ich anmerken, dass die Terrassentür noch offen ist, Sir?"), ("Ich weiß", "Wie Sie wünschen. Gute Nacht.")])
    session = AreaSession(area.id)
    reply, done = run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, session.affair.line, True)
    assert sent == []
    assert session.affair is not None and not session.affair.executed
    assert "Terrassentür" in reply
    reply, done = run(house.coordinator.handle_text(session, area, "Ich weiß", "de", person))
    assert done and sent == [(light.uuid, "changeTo/7")]
    assert reply == "Wie Sie wünschen. Gute Nacht."
    assert "aktiviert" not in reply.lower()
    again, _ = run(house.coordinator.handle_text(session, area, "Ich weiß", "de", person))
    assert again == ""
    assert sent == [(light.uuid, "changeTo/7")]
    assert spoken[1][0] == "Ich weiß"


def test_the_same_words_do_not_close_a_door_that_was_explicitly_offered(house):
    area, person, sent, _light = prepare(house)
    scripted(house, [("Gute Nacht", "Soll ich die Tür schließen, Sir?")])
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, session.affair.line, True)
    reply, done = run(house.coordinator.handle_text(session, area, "Ich weiß", "de", person))
    assert sent == [] and done == []
    assert session.affair is not None and not session.affair.executed and session.affair.asks_to_close
    assert reply


def test_a_personal_detail_changes_the_closing_not_the_action(house):
    area, person, sent, light = prepare(house)
    spoken = scripted(
        house,
        [
            ("Gute Nacht", "Darf ich anmerken, dass die Terrassentür noch offen ist, Sir?"),
            ("draußen", "Dann wünsche ich Ihnen noch einen schönen Abend, Sir."),
        ],
    )
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, session.affair.line, True)
    reply, done = run(house.coordinator.handle_text(session, area, "Ich weiß, wir sitzen noch draußen", "de", person))
    assert sent == [(light.uuid, "changeTo/7")]
    assert "Abend" in reply
    assert "draußen" in spoken[-1][0]


def test_a_question_keeps_the_scene_waiting(house):
    area, person, sent, _light = prepare(house)
    scripted(house, [("Gute Nacht", "Die Terrassentür ist noch offen, Sir.")])
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, session.affair.line, True)
    reply, done = run(house.coordinator.handle_text(session, area, "Welche Tür?", "de", person))
    assert sent == [] and done == []
    assert session.affair is not None and not session.affair.executed
    assert reply
    reply, done = run(house.coordinator.handle_text(session, area, "Regnet es denn heute Nacht?", "de", person))
    assert sent == [] and session.affair is not None


def test_cancel_and_another_person_do_not_run_the_scene(house):
    area, person, sent, _light = prepare(house)
    other = house.people.create("Gast", "mam", "")["id"]
    scripted(house, [("Gute Nacht", "Die Terrassentür ist noch offen."), ("heute", "Dann lasse ich es für heute.")])
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, session.affair.line, True)
    run(house.coordinator.handle_text(session, area, "Ich weiß", "de", other))
    assert sent == [] and session.affair is not None
    reply, done = run(house.coordinator.handle_text(session, area, "Lass es für heute", "de", person))
    assert sent == [] and done == []
    assert session.affair is None
    assert reply


def test_a_closed_door_starts_the_scene_immediately(house):
    area, person, sent, light = prepare(house, door_open=False)
    spoken = scripted(house, [("x", "sollte nicht drankommen")])
    session = AreaSession(area.id)
    reply, _done = run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    assert sent == [(light.uuid, "changeTo/7")]
    assert session.affair is None
    assert reply
    assert spoken == []


def test_gemini_failing_after_the_scene_still_confirms_once(house):
    area, person, sent, light = prepare(house)

    async def speak(turn, history, instruction):
        if "genau einmal" in instruction:
            raise BrainUnavailable("timeout")
        return "Die Terrassentür ist noch offen, Sir."

    house.brain.speak = speak
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, session.affair.line, True)
    reply, done = run(house.coordinator.handle_text(session, area, "Ich weiß", "de", person))
    assert sent == [(light.uuid, "changeTo/7")]
    assert done
    assert session.affair.scene in reply
    assert "Gemini" not in reply


def test_a_new_situation_is_not_scripted_in_the_prompt(house):
    area, person, _sent, _light = prepare(house, door_open=False)
    captured = {}

    async def answer(turn, history):
        captured["system"] = house.brain.system_for(turn, False)
        captured["user"] = turn.conversation + "\n" + turn.text
        return "Vermutlich selbst nachsehen, Sir.", history

    house.brain.answer = answer
    session = AreaSession(area.id)
    session.last_spoken = "Nur noch im Flur."
    session.last_playback = "gehört"
    reply, done = run(house.coordinator.handle_text(session, area, "Was würde ich nur ohne dich tun, Jarvis?", "de", person))
    assert reply.startswith("Vermutlich")
    assert done == []
    assert "Was würde ich nur ohne dich" not in captured["system"]
    assert "Formuliere aus diesem Gespräch" in captured["system"]
    assert "Nur noch im Flur" in captured["user"]


def test_unheard_hint_and_unknown_speaker_never_release_a_scene(house):
    area, person, sent, light = prepare(house)
    session = AreaSession(area.id)

    async def unavailable(*args):
        raise BrainUnavailable("offline")

    house.brain.speak = unavailable
    hint, done = run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    assert "Terrassentür" in hint and not done and not sent
    run(house.coordinator.handle_text(session, area, "Ich weiß", "de", person))
    assert not sent
    house.coordinator.note_playback(session, hint, True)
    run(house.coordinator.handle_text(session, area, "Ich weiß", "de", None))
    assert not sent
    run(house.coordinator.handle_text(session, area, "Ich weiß", "de", person))
    assert sent == [(light.uuid, "changeTo/7")]


def test_short_followup_and_original_words_reach_the_brain(house, monkeypatch):
    area, person, sent, _ = prepare(house)
    session = AreaSession(area.id)
    observed = []

    async def answer(turn, history):
        observed.append(turn.text)
        return "Eine Erklärung.", history

    house.brain.answer = answer
    monkeypatch.setattr("jarvis.voice.coordinator.correct", lambda text, house: "Fehlkorrektur")
    run(house.coordinator.handle_text(session, area, "Warum?", "de", person, followup=True))
    assert observed == ["Warum?"] and not sent


def test_novel_acknowledgement_uses_model_and_runs_only_the_pending_scene(house):
    area, person, sent, light = prepare(house)
    house.secrets.set("gemini.api_key", "test")
    session = AreaSession(area.id)
    scripted(house, [("Gute Nacht", "Die Tür ist offen."), ("Absicht", "Wie Sie wünschen.")])
    hint, _ = run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, hint, True)

    async def classify(turn, hint):
        assert turn.text == "Das ist Absicht." and "Terrassentür" in hint
        return "ack"

    house.brain.scene_reaction = classify
    run(house.coordinator.handle_text(session, area, "Das ist Absicht.", "de", person))
    assert sent == [(light.uuid, "changeTo/7")]


def test_scene_name_is_learned_only_after_yes_and_rechecks_permission(house):
    from jarvis.brain.scenes import SceneNames

    area, person, sent, light = prepare(house, door_open=False)
    session = AreaSession(area.id)
    def ask(text):
        return run(house.coordinator.handle_text(session, area, text, "de", person))
    reply, done = ask("Merke dir: Feierabend bedeutet Szene Gute Nacht")
    assert not done and "Feierabend".lower() in reply.lower() and not sent
    ask("Ja")
    house.coordinator.scene_names = SceneNames(house)
    assert not sent
    assert ask("Feierabend")[1] and len(sent) == 1
    house.catalog.update(light.short_id, allowed=False)
    assert not ask("Feierabend")[1] and len(sent) == 1


def test_a_gate_asked_about_during_an_open_scene_hears_the_yes(house):
    """The question came from Gemini while "Gute Nacht" was waiting. The "Ja" belongs to the gate, not to the scene."""
    from jarvis.brain.tools import Pending

    area, person, sent, light = prepare(house)
    scripted(house, [("Gute Nacht", "Darf ich anmerken, dass die Terrassentür noch offen ist, Sir?")])
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Gute Nacht", "de", person))
    house.coordinator.note_playback(session, session.affair.line, True)

    async def answer(turn, history):
        turn.pending = Pending("control", "Soll ich das öffnen, Sir?", [(light, "off", None, None)], person_id=turn.person_id)
        return "Soll ich das öffnen, Sir?", history

    house.brain.answer = answer
    run(house.coordinator.handle_text(session, area, "Welche Tür ist das?", "de", person))
    assert session.pending is not None and sent == []
    run(house.coordinator.handle_text(session, area, "Ja", "de", person))
    assert len(sent) == 1 and "changeTo/7" not in sent[0][1]
    assert session.affair is not None and not session.affair.executed


def test_a_yes_of_an_unknown_voice_keeps_the_question_open(dry_house):
    """A single "Ja" is often too short for the speaker recognition. It switches nothing and costs nothing."""
    house, area, sent = dry_house
    session = AreaSession(area.id)
    luca, eva = (house.people.create(name, "sir", "")["id"] for name in ("Luca", "Eva"))
    say = lambda text, who: run(house.coordinator.handle_text(session, area, text, "de", who))[0]  # noqa: E731
    assert "?" in say("Öffne das Garagentor", luca)
    assert "nicht erkannt" in say("Ja", None) and sent == []
    say("Ja", luca)
    assert len(sent) == 1 and "gate" in sent[0][0]
    sent.clear()
    say("Öffne das Garagentor", luca)
    say("Ja", eva)  # Somebody else who was recognised ends the question.
    say("Ja", luca)
    assert sent == []


def test_a_light_dimmed_by_hand_is_on(dry_house):
    house, _area, _sent = dry_house
    entry = next(e for e in house.catalog.entries() if e.name == "Lichtsteuerung Wohnzimmer")
    assert house.catalog.describe_state(entry, house.miniserver.state) == "aus"
    house.miniserver.values["s-wz-mv"] = 35
    assert house.catalog.describe_state(entry, house.miniserver.state) == "an, 35 %"
