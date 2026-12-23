import asyncio

import pytest

from jarvis.brain.block_voice import resolve
from jarvis.loxone.catalog import ActionError
from jarvis.loxone.protocol import Reply
from jarvis.loxone.structure import parse
from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def project(house):
    controls = {}
    for key, name, kind, room in [
        ("water", "Bewässerung", "Irrigation", "a"), ("fan", "Lüftung", "Ventilation", "a"),
        ("one", "Wallbox", "CarCharger", "a"), ("two", "Wallbox", "CarCharger", "b"),
        ("slider", "Blumenmenge", "Slider", "a"), ("radio", "Betriebswahl", "Radio", "a"),
        ("key", "Abwesenheit", "Pushbutton", "a"), ("logic", "Sonderlogik", "ProjektX", "b"),
        ("sauna", "Sauna", "Sauna", "b"), ("pool", "Schwimmbad", "PoolController", "b"),
        ("seq", "Reihenfolge", "Sequential", "b"),
    ]:
        controls[key] = dict(uuidAction=key, type=kind, room=room, name=name,
                             details={"min": 5, "max": 80, "outputs": {"1": "Sommer", "4": "Winter"}})
    structure = parse({"controls": controls, "rooms": {"a": {"name": "Garage"}, "b": {"name": "Garten"}}})
    house.catalog.sync(structure)
    for entry in house.catalog.entries():
        house.catalog.update(entry.short_id, allowed=True)
    area = house.areas.create("Test")
    area = house.areas.update(area.id, rooms=["Garage"])
    session = AreaSession(area.id)
    sent = []

    async def send(uuid, cmd):
        sent.append((uuid, cmd))
        return Reply("ok", "1", 200)

    house.miniserver.command = send

    def say(text, person="test-person"):
        return asyncio.run(house.coordinator.handle_text(session, area, text, "de", person, origin="live"))[0]

    return house, area, say, sent


@pytest.mark.parametrize("text,expected", [
    ("Jarvis, starte die Bewässerung", ("water", "start")),
    ("Kannst du bitte die Wallbox im Garten abschalten?", ("two", "charge/off")),
    ("Schalte die Wallbox an", ("one", "charge/on")),
    ("Stelle die Lüftung auf Automatik", ("fan", "setTimer/0")),
    ("Stell Blumenmenge auf fünfundzwanzig", ("slider", "25")),
    ("Wähle Winter bei Betriebswahl", ("radio", "4")),
    ("Drück die Abwesenheit", ("key", "pulse")),
    ("Baustein Reihenfolge Aktion anhalten", ("seq", "triggerSequence/0")),
])
def test_local_commands(project, text, expected):
    _, _, say, sent = project
    assert say(text)
    assert sent == [expected]


def test_room_and_house_groups(project):
    _, _, say, sent = project
    say("Schalte alle Wallboxen aus")
    assert sent == [("one", "charge/off")]
    sent.clear()
    say("Schalte alle Wallboxen im ganzen Haus aus")
    assert sorted(sent) == [("one", "charge/off"), ("two", "charge/off")]


def test_ranges_and_choice_ids(project):
    _, _, say, sent = project
    assert "Bereich" in say("Stell Blumenmenge auf 1000")
    assert "Ausgang" in say("Baustein Betriebswahl Aktion auswählen 2")
    assert not sent


def test_project_phrase_revalidated_after_confirmation(project):
    house, _, say, sent = project
    item = house.catalog.by_uuid("logic")
    house.catalog.update(item.short_id, voice_commands={"Garten vorbereiten": "startCycle/3"})
    assert "Sonderlogik" in say("Jarvis, Garten vorbereiten")
    house.catalog.update(item.short_id, voice_commands={"Garten vorbereiten": "stop"})
    say("Ja")
    assert not sent
    say("Garten vorbereiten")
    say("Ja")
    assert sent == [("logic", "stop")]
    say("Garten vorbereiten")
    house.catalog.update(item.short_id, allowed=False)
    say("Ja")
    assert len(sent) == 1


def test_native_logic_via_button_and_unknown_type_change(project):
    house, area, say, sent = project
    button = house.catalog.by_uuid("key")
    house.catalog.update(button.short_id, voice_commands={"Wir verlassen das Haus": "press"})
    say("Wir verlassen das Haus")
    assert sent == [("key", "pulse")]
    with pytest.raises(ActionError):
        house.catalog.update(button.short_id, voice_commands={"Falsches Ziel": "foreign/path"})
    item = house.catalog.by_uuid("logic")
    with pytest.raises(ActionError):
        house.catalog.update(item.short_id, voice_commands={"Sonderfall": "../anderes"})
    house.catalog.update(item.short_id, voice_commands={"Garten vorbereiten": "startCycle/3"})
    structure = house.catalog.structure
    structure.controls["logic"].type = "ChangedProjectType"
    house.catalog.sync(structure)
    assert resolve(house.catalog, area, "Garten vorbereiten") is None
    assert not house.catalog.by_uuid("logic").allowed


def test_profile_reads_and_critical_actions(project):
    house, _, say, sent = project
    house.miniserver.state = lambda uuid, key: 4.5 if key == "power" else None
    assert "4,5" in say("Status von der Wallbox im Garten")
    assert "Schwimmbad" in say("Schwimmbad filtern")
    assert not sent
    say("Ja")
    assert sent == [("pool", "filter")]
    assert "Sauna" in say("Schalte die Sauna ein")
    say("Nein")
    assert len(sent) == 1


def test_project_profiles_and_charge_limit(project):
    house, _, say, sent = project
    structure = house.catalog.structure
    structure.controls["seq"].details["sequences"] = [{"name": "Abend", "id": 8}]
    structure.controls["fan"].details["timerProfiles"] = [
        {"name": "Stoßlüften", "interval": 900, "speed": {"value": 85}, "defaultMode": 2, "modes": [2]}]
    house.catalog.sync(structure)
    house.miniserver.state = lambda _, key: {"minLimit": 2, "maxLimit": 11}.get(key)
    say("Wähle Abend bei Reihenfolge")
    say("Stell die Lüftung auf Stoßlüften")
    say("Stelle die Wallbox auf 7,5 Kilowatt")
    assert sent == [("seq", "triggerSequence/8"), ("fan", "setTimer/900/85/2/0"), ("one", "limit/7.5")]
    say("Stelle die Wallbox auf 20 Kilowatt")
    assert len(sent) == 3


def test_climate_and_central_profiles(project):
    house, _, say, sent = project
    structure = house.catalog.structure
    from dataclasses import replace
    template = structure.controls["one"]
    for typ, name in {"ClimateController": "Klimazentrale", "CentralWindow": "Fensterzentrale",
                      "CentralAudioZone": "Musikzentrale", "CentralLightController": "Lichtzentrale",
                      "CentralAlarm": "Alarmzentrale"}.items():
        structure.controls[typ] = replace(template, uuid=typ, name=name, type=typ, details={"capabilities": 1})
    house.catalog.sync(structure)
    for entry in house.catalog.entries():
        house.catalog.update(entry.short_id, allowed=True)
    say("Stell die Klimazentrale auf Heizen")
    say("Stell die Klimazentrale auf Kühlen")
    say("Öffne die Fensterzentrale")
    say("Baustein Musikzentrale Aktion Wiedergabe")
    say("Lichtzentrale aus")
    assert [cmd for _, cmd in sent] == ["autoMode/1", "fullopen", "play", "reset"]
    say("Baustein Alarmzentrale Aktion scharf")
    assert len(sent) == 4
    say("Ja")
    assert sent[-1] == ("CentralAlarm", "on")


def test_scoped_custom_phrase_and_inherited_visualization_password(project):
    house, _, say, sent = project
    structure = house.catalog.structure
    from dataclasses import replace
    template = structure.controls["logic"]
    structure.controls["garden2"] = replace(template, uuid="garden2", room="Garage", name="Sonderlogik Garage")
    house.catalog.sync(structure)
    for uuid in ("logic", "garden2"):
        entry = house.catalog.by_uuid(uuid)
        house.catalog.update(entry.short_id, allowed=True, critical=False, voice_commands={"Abend starten": "start"})
    say("Abend starten im Garten")
    assert sent == [("logic", "start")]
    nested = parse({"controls": {"parent": {"type": "Special", "name": "Parent", "uuidAction": "parent",
        "isSecured": True, "subControls": {"child": {"type": "Pushbutton", "name": "Child", "uuidAction": "child"}}}}})
    house.catalog.sync(nested)
    with pytest.raises(ActionError):
        house.catalog.update(house.catalog.by_uuid("child").short_id, allowed=True)


def test_room_repeat_uses_the_most_recent_device(project):
    house, _, say, sent = project
    from dataclasses import replace
    structure = house.catalog.structure
    for uuid in ("one", "two"):
        light = replace(structure.controls[uuid], uuid="light-" + uuid, type="Dimmer", name="Deckenlicht")
        structure.controls[light.uuid] = light
    house.catalog.sync(structure)
    for entry in house.catalog.entries():
        house.catalog.update(entry.short_id, allowed=True)
    say("Licht im Garten aus")
    say("Schalte die Wallbox in der Garage aus")
    say("Jarvis, und im Garten auch?")
    assert sent == [("light-two", "off"), ("one", "charge/off"), ("two", "charge/off")]
    say("Und im Keller auch?")
    assert len(sent) == 3
    assert "Gerät" in say("Und im Garten auch?")
    assert len(sent) == 3


def test_room_repeat_after_revocation_or_unrelated_turn(project):
    house, _, say, sent = project
    say("Wallbox in der Garage aus")
    house.catalog.update(house.catalog.by_uuid("two").short_id, allowed=False)
    assert "Gerät" in say("Und im Garten auch?")
    assert sent == [("one", "charge/off")]
    house.catalog.update(house.catalog.by_uuid("two").short_id, allowed=True)
    say("Wallbox in der Garage aus")
    say("Wie spät ist es?")
    assert "Gerät" in say("Und im Garten auch?")
    assert len(sent) == 2


def test_room_repeat_with_two_matching_wallboxes_requests_clarification(project):
    from dataclasses import replace
    house, _, say, sent = project
    structure = house.catalog.structure
    structure.controls["extra"] = replace(structure.controls["two"], uuid="extra")
    house.catalog.sync(structure)
    house.catalog.update(house.catalog.by_uuid("extra").short_id, allowed=True)
    say("Wallbox in der Garage aus")
    assert "Gerät" in say("Und im Garten auch?")
    assert sent == [("one", "charge/off")]


def test_confirmation_is_consumed_by_the_next_turn(project):
    house, area, say, sent = project
    for interruption in ("Wie spät ist es?", "Stopp"):
        say("Schalte die Sauna ein")
        say(interruption)
        say("Ja")
    say("Schalte die Sauna ein", None)
    say("Ja", None)
    say("Schalte die Sauna ein")
    say("Ja", "other-person")
    say("Ja")
    assert sent == []
    say("Schalte die Sauna ein")
    say("Ja")
    say("Ja")
    assert sent == [("sauna", "on")]


def test_station_room_and_expiry_invalidate_confirmation(project):
    from jarvis.voice.timing import measure_switch
    house, area, _, sent = project
    session = house.coordinator.session(area.id)
    other = house.areas.create("Nebenraum")

    def speak(text, where, station):
        with measure_switch() as trace:
            trace.station = station
            return asyncio.run(house.coordinator.handle_text(session, where, text, "de", "person"))

    for case in ("station", "room", "expiry"):
        speak("Schalte die Sauna ein", area, "m1")
        assert session.pending
        if case == "expiry":
            session.pending.created -= 31
        speak("Ja", other if case == "room" else area, "m2" if case == "station" else "m1")
        speak("Ja", area, "m1")
        assert sent == []


def test_partial_group_names_unconfirmed_room(project):
    house, _, say, _ = project

    async def send(uuid, cmd):
        return Reply("ack", "1", 200 if uuid == "one" else 400)

    house.miniserver.command = send
    reply = say("Schalte alle Wallboxen im ganzen Haus aus")
    assert "Bei Wallbox (Garage) hat es geklappt" in reply and "Wallbox (Garten) reagiert nicht" in reply


def test_unspecified_device_needs_a_question(project):
    house, _, say, sent = project
    house.brain._genai = lambda: pytest.fail("Ambiguous target must be clarified locally")
    assert "Was genau meinen Sie" in say("Mach das da aus")
    assert not sent
