"""Commands and readings at their edges: ranges, number formats, moods that sound alike, renamed and vanished blocks."""

import copy
import json
import time

import pytest

from jarvis.db import Database
from jarvis.loxone.catalog import ActionError, Catalog, _format, _unit
from jarvis.loxone.protocol import LOX_EPOCH
from jarvis.loxone.structure import parse

from .conftest import SAMPLE_STRUCTURE


def block(kind, name="Gerät", details=None, states=(), **extra):
    """A catalog with one released block of this type, and the states it reports."""
    raw = {"name": name, "type": kind, "uuidAction": "u-1", "room": "r", "details": details or {},
           "states": {key: f"s-{key}" for key in states}, **extra}
    catalog = Catalog(Database(":memory:"))
    catalog.sync(parse({"rooms": {"r": {"name": "Wohnzimmer"}}, "controls": {"c": raw}}))
    return catalog, catalog.entries()[0]


def sent(kind, action, value=None, value2=None, reported=None, **kwargs):
    catalog, entry = block(kind, **kwargs)
    return [cmd for _, cmd in catalog.commands(entry, action, value, value2, lambda uuid, name: (reported or {}).get(name))]


@pytest.mark.parametrize("kind,action,value,expected", [
    ("Switch", "on", None, "on"), ("Switch", "ausschalten", None, "off"),
    ("Pushbutton", "press", None, "pulse"), ("TimedSwitch", "on", None, "pulse"), ("TimedSwitch", "off", None, "off"),
    ("Dimmer", "dim", "30%", "30"), ("Dimmer", "dim", "22,5", "22"), ("Dimmer", "dim", 0, "off"), ("Dimmer", "on", 40, "40"),
    ("EIBDimmer", "on", None, "On"), ("EIBDimmer", "dim", 55, "55"),
    ("Jalousie", "position", 30, "manualPosition/30"), ("Jalousie", "slat", "100", "manualLamelle/100"),
    ("Jalousie", "zu", None, "FullDown"), ("Jalousie", "stop", None, "stop"), ("Jalousie", "shade", None, "shade"),
    ("CentralJalousie", "up", None, "FullUp"),
    ("Window", "open", None, "fullopen"), ("Window", "position", 45, "moveToPosition/45"),
    ("Gate", "open", None, "open"), ("CentralGate", "close", None, "close"),
    ("Alarm", "arm", None, "delayedon/1"), ("Alarm", "quit", None, "quit"),
    ("ColorPickerV2", "color", 240, "hsv(240,100,100)"), ("ColorPickerV2", "white", "2700", "temp(100,2700)"),
    ("UpDownDigital", "up", None, "PulseUp"), ("IRoomControllerV2", "mode", 3, "setOperatingMode/3"),
    ("IRoomControllerV2", "temperature", "21,5", "setComfortTemperature/21.5"),
    ("CarCharger", "on", None, "charge/on"), ("Irrigation", "off", None, "stop"), ("CentralWindow", "open", None, "fullopen"),
])
def test_what_goes_to_the_miniserver(kind, action, value, expected):
    assert sent(kind, action, value) == [expected]


def test_large_and_fractional_values_are_written_out():
    limits = {"min": 0, "max": 5_000_000, "step": 1}
    assert sent("Slider", "set", 1234567, details=limits) == ["1234567"]
    assert sent("Slider", "set", "0,25", details=limits) == ["0.25"]
    assert sent("UpDownAnalog", "set", -40, details={"min": -20, "max": 20}) == ["-20"]
    assert sent("CarCharger", "limit", 11, reported={"minLimit": 1.4, "maxLimit": 22}) == ["limit/11"]


@pytest.mark.parametrize("value", [50, 2, "nan", float("inf"), None, "warm"])
def test_an_impossible_temperature_is_refused_and_never_cut_in_silence(value):
    with pytest.raises(ActionError):
        sent("IRoomControllerV2", "temperature", value)


def test_the_heating_override_ends_three_hours_from_now():
    command, = sent("IRoomControllerV2", "temperature", 22, reported={"operatingMode": 0, "activeMode": 0})
    kind, mode, until, degrees = command.split("/")
    assert (kind, mode, degrees) == ("override", "3", "22.0")
    assert abs(LOX_EPOCH + int(until) - time.time() - 3 * 3600) < 5
    assert sent("IRoomControllerV2", "temperature", 22, reported={"operatingMode": 4}) == ["setManualTemperature/22.0"]


def test_a_gate_locked_in_loxone_is_said_and_not_confirmed():
    with pytest.raises(ActionError, match="gesperrt"):
        sent("Gate", "open", reported={"preventOpen": 1})
    assert sent("Gate", "close", reported={"preventOpen": 1}) == ["close"]


def test_a_choice_is_found_by_name_and_by_number():
    outputs = {"outputs": {"1": "Party", "2": "Ruhig"}}
    assert sent("Radio", "select", "ruhig", details=outputs) == ["2"]
    assert sent("Radio", "select", 2.0, details=outputs) == ["2"]
    with pytest.raises(ActionError, match="Party, Ruhig"):
        sent("Radio", "select", "laut", details=outputs)
    scenes = {"sceneList": {"3": "Sonnenuntergang", "4": "Meer"}}
    assert sent("LightsceneRGB", "scene", "meer", details=scenes) == ["4"]
    assert sent("LightsceneRGB", "scene", "3", details=scenes) == ["3"]


@pytest.mark.parametrize("said,expected", [
    ("Kino", 2), ("kino", 2), ("Stimmung Lesen", 3), ("Abend", 4), ("5", 5),
    ("Entspannen", None), ("", None), ("Lesenacht", None), ("Party", None), ("Fest", None), ("Fest leise bitte", 7),
])
def test_a_mood_is_matched_by_whole_words(said, expected):
    moods = json.dumps([{"id": 1, "name": "An"}, {"id": 2, "name": "Kino"}, {"id": 3, "name": "Lesen"}, {"id": 4, "name": "Abend hell"},
                        {"id": 5, "name": ""},
                        {"id": 6, "name": "Fest laut"}, {"id": 7, "name": "Fest leise"}, {"id": 778, "name": "Aus"}])
    if expected is None:
        with pytest.raises(ActionError):
            sent("LightControllerV2", "scene", said, reported={"moodList": moods})
    else:
        assert sent("LightControllerV2", "scene", said, reported={"moodList": moods}) == [f"changeTo/{expected}"]


@pytest.mark.parametrize("fmt,value,expected", [
    ("%.1f°C", 21.44, "21.4°C"), ("%.0f%%", 55, "55%"), ("%.2fkW", 1.8249, "1.82kW"), ("%d", 3.0, "3"), ("%5.1f°", -3.25, "-3.2°"),
    ("<v.1>°C", 21.44, "21.4°C"), ("<v> Lux", 1200, "1200 Lux"), ("<v.x>kWh", 5.5, "5.5kWh"),
    ("%.1f°C", -0.04, "0.0°C"), ("%.0fkWh", 12345678, "12345678kWh"), (None, 12345678, "12345678"), ("", 0.5, "0.5"),
    ("%.1f", float("nan"), ""), ("Lux", 4, "4 Lux"),
])
def test_readings_keep_their_number_and_unit(fmt, value, expected):
    assert _format(fmt, value) == expected


def test_units():
    assert (_unit("%.1f°C"), _unit("<v.1>°C"), _unit("%.0f%%"), _unit(None)) == ("°C", "°C", "%", "")


def test_a_triggered_alarm_is_not_off():
    catalog, entry = block("Alarm", states=("armed", "level"))
    state = lambda uuid, name: {"armed": 1, "level": 2}[name]  # noqa: E731
    assert catalog.describe_state(entry, state) == "ausgelöst"
    assert catalog.is_on(entry, state)


@pytest.mark.parametrize("kind,details", [
    ("Radio", {"outputs": ["a"]}), ("Slider", {"min": "x", "max": None}), ("LightsceneRGB", {"sceneList": "x"}), ("InfoOnlyDigital", {"text": "x"}),
])
def test_odd_details_do_not_take_the_device_list_down(kind, details):
    catalog, entry = block(kind, details=details)
    state = lambda uuid, name: 1  # noqa: E731
    assert isinstance(catalog.describe_state(entry, state), str) and isinstance(catalog.extras(entry, state), str)


@pytest.mark.parametrize("name,critical", [
    ("Hoftor", True), ("Garten-Tor", True), ("Haustür", True), ("Schranke", True), ("Rolltor Impuls", True),
    ("Motor Pumpe", False), ("Ventilator", False), ("Taster 4", False), ("Außenlicht Haustür", False),
])
def test_a_button_named_after_a_gate_asks_first(name, critical):
    assert block("Pushbutton", name)[1].critical is critical


def test_a_block_renamed_to_a_gate_asks_first_from_then_on():
    raw = {"controls": {"c": {"name": "Taster 4", "type": "Pushbutton", "uuidAction": "u-1"}}}
    catalog = Catalog(Database(":memory:"))
    catalog.sync(parse(raw))
    catalog.update("X1", allowed=True)
    renamed = copy.deepcopy(raw)
    renamed["controls"]["c"]["name"] = "Hoftor"
    catalog.sync(parse(renamed))
    assert catalog.get("X1").critical
    catalog.update("X1", critical=False)
    catalog.sync(parse(renamed))
    assert not catalog.get("X1").critical, "the owner's own choice stays"


def test_a_gate_button_released_long_ago_is_checked_once():
    raw = parse({"controls": {"c": {"name": "Hoftor", "type": "Pushbutton", "uuidAction": "u-1"}, "d": {"name": "Pumpe", "type": "Pushbutton", "uuidAction": "u-2"}}})
    db = Database(":memory:")
    Catalog(db).sync(raw)
    db.execute("UPDATE controls SET allowed=1, critical=0, access_checked=0")  # as an older version left it
    catalog = Catalog(db)
    catalog.sync(raw)
    assert {e.name: e.critical for e in catalog.entries()} == {"Hoftor": True, "Pumpe": False}
    gate = next(e for e in catalog.entries() if e.name == "Hoftor")
    catalog.update(gate.short_id, critical=False)
    catalog.sync(raw)
    assert not catalog.get(gate.short_id).critical, "the owner's own choice stays"


def test_releases_survive_an_empty_project_but_not_a_removed_block():
    catalog = Catalog(Database(":memory:"))
    catalog.sync(parse(SAMPLE_STRUCTURE))
    dimmer = next(e for e in catalog.entries() if e.name == "Deckenlicht")
    rollo = next(e for e in catalog.entries() if e.name == "Rollo Terrasse")
    for entry in (dimmer, rollo):
        catalog.update(entry.short_id, allowed=True)
    catalog.sync(parse({"controls": {}}))
    assert catalog.entries() == []
    catalog.sync(parse(SAMPLE_STRUCTURE))
    assert catalog.get(dimmer.short_id).allowed and catalog.get(rollo.short_id).allowed
    smaller = copy.deepcopy(SAMPLE_STRUCTURE)
    del smaller["controls"]["jal-wohn"]
    catalog.sync(parse(smaller))
    catalog.sync(parse(SAMPLE_STRUCTURE))
    assert catalog.get(dimmer.short_id).allowed and not catalog.get(rollo.short_id).allowed


def test_the_feedback_waits_for_the_level_that_was_sent(dry_house):
    house, _area, _sent = dry_house
    from jarvis.loxone.feedback import _level

    assert _level("100", 150) == 100 and _level("manualPosition/30", "30,4") == 30 and _level(None, "49,6 %") == 49.6
