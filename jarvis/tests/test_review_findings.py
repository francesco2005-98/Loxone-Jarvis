"""Sentences and states that an independent review found to be handled wrongly. Simulated house, nothing real is switched."""

import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from jarvis.brain.orders import words_of
from jarvis.voice.arbitration import AreaSession

TZ = ZoneInfo("Europe/Berlin")


@pytest.fixture
def home(dry_house):
    house, area, sent = dry_house
    house.settings.update({"house.lat": 48.1, "house.lon": 11.6})
    session = AreaSession(area.id)
    asked = []

    async def gemini(turn, history):
        asked.append(turn)
        return "Gemini", history

    house.brain.answer = gemini

    def say(text):
        reply, _ = asyncio.run(house.coordinator.handle_text(session, area, text, "de", None))
        return reply

    say.asked = asked
    return house, sent, say


def rule_of(house):
    assert len(house.agenda.list()) == 1
    return house.agenda.list()[0]


def test_decimal_comma_survives(home):
    house, sent, say = home
    say("Stell jeden Tag um 7 Uhr die Heizung im Bad auf 21,5 Grad")
    assert float(rule_of(house).actions[0]["value"]) == 21.5 and not sent
    say("Merk dir, mein Auto braucht 5,5 Liter")
    assert house.settings.get("house.notes") == "Mein Auto braucht 5,5 Liter"
    say("Setz 1,5 Liter Milch auf die Einkaufsliste")
    assert house.lists.items("Einkaufsliste")[0]["text"] == "1,5 Liter Milch"


@pytest.mark.parametrize("text, at", [
    ("mach heute um mitternacht das licht aus", datetime(2026, 5, 5, 0, 0)), ("mach heute um 24 uhr das licht aus", datetime(2026, 5, 5, 0, 0)),
    ("mach heute um 0 uhr das licht aus", datetime(2026, 5, 5, 0, 0)), ("mach morgen um 0 uhr das licht aus", datetime(2026, 5, 5, 0, 0)),
    ("mach heute nacht um 5 uhr das licht an", datetime(2026, 5, 5, 5, 0)), ("mach heute um acht das licht an", datetime(2026, 5, 4, 20, 0)),
])
@pytest.mark.parametrize("hour", [9, 15])
def test_midnight_and_night(home, text, at, hour):
    house, *_ = home
    moment = house.orders.moment(text, datetime(2026, 5, 4, hour, 0, tzinfo=TZ))
    assert datetime.fromtimestamp(moment.trigger["ts"], TZ).replace(tzinfo=None) == at


@pytest.mark.parametrize("text, at", [
    ("Weck mich jeden Tag um fünf vor halb acht", "07:25"), ("Weck mich jeden Tag um 10 nach halb sieben", "06:40"),
    ("Weck mich jeden Tag um Viertel nach sechs", "06:15"), ("Weck mich jeden Tag um zehn vor sieben", "06:50"),
])
def test_spoken_clock(home, text, at):
    house, _, say = home
    say(text)
    assert rule_of(house).trigger["at"] == at


def test_day_lists(home):
    house, _, say = home
    say("Erinnere mich jeden Montag, Mittwoch und Freitag um 8 Uhr an Sport")
    assert rule_of(house).trigger["days"] == [0, 2, 4] and rule_of(house).say == "Zur Erinnerung: Sport."


@pytest.mark.parametrize("text", [
    "Erinnere mich jeden Tag um 8 Uhr und um 20 Uhr an die Tabletten", "Erinnere mich werktags und samstags um 8 an Sport",
    "Erinnere mich alle zwei Wochen montags um 8 an die Tonne", "Erinnere mich am Freitag nächster Woche um 8 Uhr an den Arzt",
    "Weck mich jeden Tag um 7 Uhr und mach das Licht im Flur an",
])
def test_half_understood_moments_make_no_rule(home, text):
    house, sent, say = home
    assert say(text) == "Gemini"
    assert not house.agenda.list() and not house.timers.list() and not sent


def test_gemini_may_only_plan_when_a_moment_was_named(home):
    house, sent, say = home
    say("Mach jeden Tag um 7 Uhr und um 19 Uhr das Licht im Flur an")
    assert say.asked[-1].later and not sent


@pytest.mark.parametrize("text, command", [
    ("Dreh die Heizung im Bad um 2 Grad hoch", ("irc-bad", "setComfortTemperature")), ("Mach es im Bad um zwei Grad wärmer", ("irc-bad", "setComfortTemperature")),
    ("Mach das Licht in der Küche um 20 Prozent dunkler", ("lc-kue/masterValue", "")),
])
def test_an_amount_is_not_a_time(home, text, command):
    house, sent, say = home
    say(text)
    assert not house.agenda.list() and not house.timers.list()
    assert len(sent) == 1 and sent[0][0] == command[0] and sent[0][1].startswith(command[1])


def test_light_at_the_awning_never_moves_the_awning(home):
    _, sent, say = home
    say("Schalte das Licht an der Markise aus")
    assert not sent


def test_units_and_hysteresis(home):
    house, _, say = home
    assert "über 3 Kilowatt" in say("Sag immer Bescheid, wenn der Hausverbrauch über 3000 Watt steigt")
    rule = rule_of(house)
    assert rule.trigger["value"] == 3
    house.agenda.remove(rule.id)
    entry = house.catalog.find(rule.trigger["uuid"])
    key = house.miniserver.structure.controls[entry.uuid].states["actual"]
    house.miniserver.values[key] = 0.0
    house.agenda.changed({key})
    fired = []
    house.agenda.fire = lambda r, due=None: fired.append(r.id)
    house.agenda.add(area=None, trigger={"kind": "state", "uuid": entry.uuid, "is": "above", "value": 0.2}, say="läuft")
    house.agenda.changed({key})
    for value in (0.5, 0.0, 0.5, 0.0, 0.5):
        house.miniserver.values[key] = value
        house.agenda.changed({key})
    assert len(fired) == 3


def test_reenabled_rule_waits_for_its_next_time(home):
    house, *_ = home
    now = datetime.now(house.settings.tz)
    rule = house.agenda.add(area=None, trigger={"kind": "time", "at": now.strftime("%H:%M"), "days": list(range(7))}, say="Test")
    rule.created_at = 0
    house.agenda.set_enabled(rule.id, False)
    house.agenda.set_enabled(rule.id, True)
    assert house.agenda.next_due(rule, time.time()) > time.time() + 3600


def test_list_patterns(home):
    house, sent, say = home
    say("Setz Butter auf die Einkaufsliste")
    say("Nimm Butter auf die Einkaufsliste")
    assert [i["text"] for i in house.lists.items("Einkaufsliste")] == ["Butter"]
    say("Nimm Butter von der Einkaufsliste")
    assert not house.lists.items("Einkaufsliste")
    for text in ("Mach das Licht im Flur an und setz Milch auf die Einkaufsliste", "Wer steht auf der Forbes Liste?", "Wie lang ist Schindlers Liste?",
                 "Ist der Eisbär auf der roten Liste?", "Welche Regeln gibt es beim Schach?", "Nenn mir die Regeln für Monopoly", "Was ist in Berlin geplant?"):
        assert say(text) == "Gemini", text
    assert house.lists.names() == ["Einkaufsliste", "To-do-Liste"] and not house.lists.items("Einkaufsliste") and not sent


def test_rules_are_deleted_by_what_was_named(home):
    house, _, say = home
    say("Mach jeden Tag um 7 Uhr das Licht im Bad an")
    say("Fahr jeden Tag um 8 Uhr die Rollos im Schlafzimmer hoch")
    say("Mach das Licht im Flur in zehn Minuten aus")
    say("Beende die Automatik im Bad")
    assert len(house.agenda.list()) == 2
    assert "Drittens" in say("Welche Abläufe gibt es?")
    say("Lösche alle Regeln für die Rollos")
    say("Ja")
    assert [r.trigger["at"] for r in house.agenda.list()] == ["07:00"]
    say("Lösche Ablauf 2")
    assert not house.timers.list() and len(house.agenda.list()) == 1
    say("Lösche Ablauf 1")
    assert not house.agenda.list()
    say("Mach das rückgängig")
    assert [r.trigger["at"] for r in house.agenda.list()] == ["07:00"]


def test_undo_takes_back_the_last_change_whatever_it_was(home):
    house, sent, say = home
    say("Mach das Licht im Flur an")
    say("Setz Kaffee auf die Einkaufsliste")
    sent.clear()
    say("Mach das rückgängig")
    assert not sent and not house.lists.items("Einkaufsliste")
    say("Merk dir, dass die Mülltonne donnerstags geholt wird")
    say("Rückgängig")
    assert not house.settings.get("house.notes")
    say("Mach das Licht im Flur in zehn Minuten aus")
    house.timers.cancel(bereich_id=None, timer_id=house.timers.list()[0]["id"])  # As if it had run.
    assert say("Mach das rückgängig")


def test_colour_comes_back_exactly(home):
    house, *_ = home
    entry = next(e for e in house.catalog.entries() if e.type == "LightControllerV2")
    colour = type(entry)(**{**entry.__dict__, "type": "ColorPickerV2"})
    assert house.catalog.commands(colour, "color", "hsv(200,20,80)", 80, lambda u, k: "hsv(1,2,3)") == [(colour.uuid, "hsv(200,20,80)")]


@pytest.mark.parametrize("text, offset", [
    ("Mach jeden Tag 30 Minuten vor Sonnenuntergang das Licht im Flur an", -30), ("Mach jeden Tag fünfzehn Minuten nach Sonnenuntergang das Licht im Flur an", 15),
    ("Mach jeden Tag bei Sonnenuntergang das Licht im Flur an", 0), ("Mach jeden Tag kurz vor Sonnenuntergang das Licht im Flur an", -15),
])
def test_offsets_to_the_sun(home, text, offset):
    house, _, say = home
    say(text)
    assert rule_of(house).trigger["offset"] == offset


def test_a_blind_halfway_is_not_closed(home):
    house, *_ = home
    key = house.miniserver.structure.controls["jal-schlaf"].states["position"]
    for value in (0.0, 0.1, 1.0):
        house.miniserver.values[key] = value
        house.history.changed({key})
    assert [c.value for c in house.history.changes("jal-schlaf")] == ["open", "partly", "closed"]


def test_history_respects_the_day_and_current_values_stay_current(home):
    house, _, say = home
    now = time.time()
    house.db.execute("INSERT INTO state_log(uuid, ts, value, number) VALUES('gate-gar', ?, 'open', NULL)", (now - 30,))
    assert "nicht aufgezeichnet" in say("Wann wurde das Garagentor gestern geöffnet?")
    assert "aufgezeichnet" not in say("Wie warm ist es heute im Bad?")
    assert "zeichne ich nicht auf" in say("Wann war der Hausverbrauch zuletzt an?")


def test_a_named_window_is_not_any_window(home):
    house, _, say = home
    assert say("Sag Bescheid, wenn das Kellerfenster aufgeht") == "Gemini" and not house.agenda.list()
    say("Sag Bescheid, wenn ein Fenster aufgeht")
    assert rule_of(house).trigger["uuid"] == "wm"


def test_words_of_keeps_numbers():
    assert words_of("Auf 21,5 Grad, bitte.") == "auf 21.5 grad"
    assert words_of("Am 24.12. um 18:30 Uhr") == "am 24.12 um 18:30 uhr"
