"""Standing orders: the engine, the German sentences, the tool for Gemini and the interface."""

import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from jarvis.agenda import GRACE_S, RUNAWAY, Agenda, RuleError
from jarvis.brain.tools import Turn
from jarvis.voice.arbitration import AreaSession

TZ = ZoneInfo("Europe/Berlin")
FLUR = {"uuid": "lc-flur", "action": "on"}


def say(house, area, text, session=None, person=None):
    return asyncio.run(house.coordinator.handle_text(session or AreaSession(area.id), area, text, "de", person))[0]


def only(house):
    rules = house.agenda.list()
    assert len(rules) == 1, [r.title for r in rules]
    return rules[0]


@pytest.fixture
def home(dry_house, monkeypatch):
    house, area, sent = dry_house
    house.settings.update({"house.lat": 48.14, "house.lon": 11.58})
    told = []

    async def tell(area_id, message, lang="de", origin=""):
        told.append(message)

    monkeypatch.setattr(house, "tell", tell)
    return house, area, sent, told


# ---------------------------------------------------------------------- engine
def run_engine(house, step):
    async def go():
        await step()
        for _ in range(20):
            await asyncio.sleep(0)
        await asyncio.sleep(0.05)

    asyncio.run(go())


def report(house, state_id, value):
    house.miniserver.values[state_id] = value
    house.agenda.changed({state_id})


def test_state_rule_fires_on_the_change_and_not_on_what_already_is(home):
    house, area, sent, _ = home
    house.agenda.add(area=area.id, trigger={"kind": "state", "uuid": "gate-gar", "is": "open"}, actions=[FLUR])

    async def step():
        report(house, "s-gar", 0)
        assert not sent
        report(house, "s-gar", 1)
        report(house, "s-gar", 1)

    run_engine(house, step)
    assert sent == [("lc-flur", "plus")] or len(sent) == 1 and sent[0][0].startswith("lc-flur")


def test_reconnect_is_not_an_event(home):
    house, area, sent, told = home
    house.agenda.add(area=area.id, trigger={"kind": "state", "uuid": "gate-gar", "is": "open"}, say="Tor offen.")

    async def step():
        house.miniserver.last_sync = time.time()  # New connection: every state arrives again.
        report(house, "s-gar", 1)

    run_engine(house, step)
    assert not told


def test_longer_than_waits_and_is_cancelled_when_it_closes(home):
    house, area, _, told = home
    rule = house.agenda.add(area=area.id, trigger={"kind": "state", "uuid": "gate-gar", "is": "open", "for": 600}, say="Das Tor ist offen.")

    async def step():
        report(house, "s-gar", 1)
        assert rule.id in house.agenda._waiting
        report(house, "s-gar", 0)
        assert rule.id not in house.agenda._waiting
        report(house, "s-gar", 1)
        house.agenda._elapsed(rule.id)

    run_engine(house, step)
    assert told == ["Das Tor ist offen."] and rule.holding


def test_value_near_the_limit_does_not_flutter(home):
    house, area, _, told = home
    house.agenda.add(area=area.id, trigger={"kind": "state", "uuid": "info-tout", "is": "below", "value": 3}, say="Frostgefahr.")

    async def step():
        for value in (2.9, 3.1, 2.9, 3.1, 2.9):
            report(house, "s-tout", value)

    run_engine(house, step)
    assert told == ["Frostgefahr."]


def test_rule_that_sets_itself_off_is_paused(home):
    house, area, _, told = home
    rule = house.agenda.add(area=area.id, trigger={"kind": "state", "uuid": "gate-gar", "is": "open"}, say="x")

    async def step():
        for _ in range(RUNAWAY[0] + 2):
            report(house, "s-gar", 1)
            report(house, "s-gar", 0)

    run_engine(house, step)
    assert len(told) == RUNAWAY[0] and not house.agenda.get(rule.id).enabled


def test_times_days_and_grace(home):
    house, area, _, _ = home
    rule = house.agenda.add(area=area.id, trigger={"kind": "time", "at": "06:30", "days": [0, 1, 2, 3, 4]}, actions=[FLUR])
    rule.created_at = 0
    friday = datetime(2026, 11, 13, 6, 30, tzinfo=TZ)
    rule.fired_at = friday.timestamp()
    assert datetime.fromtimestamp(house.agenda.next_due(rule, friday.timestamp() + 5), TZ) == datetime(2026, 11, 16, 6, 30, tzinfo=TZ)
    # Jarvis was off at the moment: made up for a few minutes, not for hours.
    monday = datetime(2026, 11, 16, 6, 30, tzinfo=TZ).timestamp()
    assert house.agenda.next_due(rule, monday + 60) == monday
    assert house.agenda.next_due(rule, monday + GRACE_S + 60) > monday


def test_change_to_summer_time_keeps_the_local_clock(home):
    house, area, _, _ = home
    rule = house.agenda.add(area=area.id, trigger={"kind": "time", "at": "07:00"}, actions=[FLUR])
    rule.created_at, rule.fired_at = 0, datetime(2027, 3, 27, 7, 0, tzinfo=TZ).timestamp()
    due = datetime.fromtimestamp(house.agenda.next_due(rule, rule.fired_at + 1), TZ)
    assert (due.day, due.hour) == (28, 7)


def test_rules_survive_a_restart(home):
    house, area, _, _ = home
    house.agenda.add(area=area.id, trigger={"kind": "sun", "event": "down", "offset": -30}, actions=[FLUR], say="Es wird dunkel.")
    again = Agenda(house).list()
    assert [r.title for r in again] == [r.title for r in house.agenda.list()] and again[0].actions[0]["uuid"] == "lc-flur"


def test_gate_and_alarm_are_refused_when_made_and_when_run(home):
    house, area, sent, told = home
    with pytest.raises(RuleError, match="nie von allein"):
        house.agenda.add(area=area.id, trigger={"kind": "time", "at": "22:00"}, actions=[{"uuid": "gate-gar", "action": "close"}])
    rule = house.agenda.add(area=area.id, trigger={"kind": "time", "at": "22:00"}, actions=[FLUR])
    entry = house.catalog.find("lc-flur")
    house.catalog.update(entry.short_id, critical=True)

    async def step():
        house.agenda.fire(rule)

    run_engine(house, step)
    assert not sent and "nicht ganz geklappt" in told[0]


# ------------------------------------------------------------------- sentences
@pytest.mark.parametrize("text, trigger, once", [
    ("Fahr werktags um halb sieben die Rollos im Schlafzimmer hoch", {"kind": "time", "at": "06:30", "days": [0, 1, 2, 3, 4]}, False),
    ("Mach jeden Abend um acht das Licht im Flur an", {"kind": "time", "at": "20:00", "days": list(range(7))}, False),
    ("Mach täglich um viertel vor sieben Uhr morgens das Licht im Bad an", {"kind": "time", "at": "06:45", "days": list(range(7))}, False),
    ("Schalte samstags und sonntags um 9:15 Uhr das Licht in der Küche ein", {"kind": "time", "at": "09:15", "days": [5, 6]}, False),
    ("Mach eine halbe Stunde vor Sonnenuntergang das Licht im Flur an", {"kind": "sun", "event": "down", "offset": -30, "days": list(range(7))}, True),
    ("Wenn es dunkel wird, mach das Licht im Flur an", {"kind": "sun", "event": "down", "offset": 30, "days": list(range(7))}, False),
    ("Wenn das Garagentor aufgeht, mach das Licht im Flur an", {"kind": "state", "uuid": "gate-gar", "is": "open", "for": 0}, False),
    ("Mach das Licht im Bad an, wenn sich im Bad jemand bewegt", {"kind": "state", "uuid": "pres-bad", "is": "on", "for": 0}, False),
    ("Sag mir Bescheid, wenn das Garagentor länger als zehn Minuten offen ist", {"kind": "state", "uuid": "gate-gar", "is": "open", "for": 600}, True),
    ("Sag jedes Mal Bescheid, wenn das Hoftor zugeht", {"kind": "state", "uuid": "gate-hof", "is": "closed", "for": 0}, False),
    ("Sag Bescheid, wenn die Außentemperatur unter null Grad fällt", {"kind": "state", "uuid": "info-tout", "is": "below", "for": 0, "value": 0.0}, True),
])
def test_sentence_becomes_a_rule_and_switches_nothing(home, text, trigger, once):
    house, area, sent, _ = home
    reply = say(house, area, text)
    rule = only(house)
    assert rule.trigger == trigger and rule.once is once, reply
    assert reply.startswith("Sehr wohl") and not sent


def test_what_will_be_said_reads_like_a_sentence(home):
    house, area, _, _ = home
    say(house, area, "Sag mir Bescheid, wenn das Garagentor länger als zehn Minuten offen ist")
    assert only(house).say == "Hinweis: Das Garagentor ist seit mehr als 10 Minuten offen."


@pytest.mark.parametrize("text, day, clock", [
    ("Mach am Freitag um 18 Uhr das Licht im Büro aus", 4, (18, 0)),
    ("Mach morgen Abend um acht das Licht im Büro aus", None, (20, 0)),
])
def test_one_off_on_another_day(home, text, day, clock):
    house, area, sent, _ = home
    say(house, area, text)
    moment = datetime.fromtimestamp(only(house).trigger["ts"], house.settings.tz)
    assert (moment.hour, moment.minute) == clock and (day is None or moment.weekday() == day) and not sent


def test_reminder_on_another_day_is_a_timer_and_a_returning_one_a_rule(home):
    house, area, _, _ = home
    say(house, area, "Erinnere mich morgen um 8 Uhr an den Zahnarzt")
    assert [t["text"] for t in house.timers.list(area.id)] == ["den Zahnarzt"] and not house.agenda.list()
    say(house, area, "Erinnere mich jeden Abend um acht daran, die Blumen zu gießen")
    assert only(house).say == "Zur Erinnerung: die Blumen gießen."


@pytest.mark.parametrize("text", [
    "Mach morgen das Licht im Bad an", "Mach jeden Abend um 22 Uhr das Garagentor zu", "Mach das Hoftor auf, wenn das Garagentor aufgeht",
])
def test_unclear_or_unsafe_orders_set_nothing_up(home, text):
    house, area, sent, _ = home
    assert say(house, area, text)
    assert not house.agenda.list() and not house.timers.list() and not sent


def test_unknown_condition_may_be_planned_by_gemini_but_never_switched(home):
    house, area, sent, _ = home
    seen = {}

    async def answer(turn, history):
        seen["later"] = turn.later
        seen["result"] = await house.brain.runner.run("control", {"actions": [{"device": house.catalog.find("lc-flur").short_id, "action": "on"}]}, turn)
        return "Das kann ich nicht erkennen.", history

    house.brain.answer = answer
    say(house, area, "Wenn wir gehen, mach das Licht aus")
    assert seen["later"] and "error" in seen["result"] and not sent


def test_unknown_condition_is_refused_when_gemini_is_silent(home):
    from jarvis.brain.gemini import BrainUnavailable

    house, area, sent, _ = home

    async def answer(turn, history):
        raise BrainUnavailable("weg")

    house.brain.answer = answer
    assert "nichts geschaltet" in say(house, area, "Wenn wir gehen, mach das Licht aus") and not sent


def test_list_pause_and_delete_by_voice(home):
    house, area, _, _ = home
    say(house, area, "Mach jeden Tag um neun das Licht im Bad an")
    say(house, area, "Schalte jeden Sonntag um 21 Uhr das Licht im Büro aus")
    overview = say(house, area, "Welche Abläufe gibt es?")
    assert overview.startswith("2 Abläufe") and "Zweitens" in overview
    say(house, area, "Pausiere die Regel Nummer 1")
    assert [r.enabled for r in house.agenda.list()] == [False, True]
    say(house, area, "Lösch die Regel für das Büro")
    assert len(house.agenda.list()) == 1 and "Bad" in only(house).title
    session = AreaSession(area.id)
    assert say(house, area, "Lösche alle Regeln", session).endswith("?") and house.agenda.list()
    say(house, area, "Ja", session)
    assert not house.agenda.list()


# --------------------------------------------------------------- Gemini and API
def test_tool_stores_a_checked_rule_and_confirms_what_was_stored(home):
    house, area, sent, _ = home
    light = house.catalog.find("lc-flur").short_id
    gate = house.catalog.find("gate-gar").short_id
    turn = Turn(area=area, lang="de", text="x")

    def call(**args):
        return asyncio.run(house.brain.runner.run("automation", args, turn))

    assert call(action="create", when={"kind": "state", "device": gate, "state": "open", "for_minutes": 5},
                actions=[{"device": light, "action": "on"}])["ok"]
    assert only(house).trigger["for"] == 300 and "Garagentor" in turn.final_text and not sent
    assert "nie von allein" in call(action="create", when={"kind": "time", "at": "22:00"}, actions=[{"device": gate, "action": "close"}])["error"]
    assert "error" in call(action="create", when={"kind": "time", "at": "25:00"}, say="x")
    assert "error" in call(action="create", when={"kind": "date", "at": "bald"}, say="x")
    listed = call(action="list")["rules"]
    assert call(action="delete", id=listed[0]["id"])["ok"] and not house.agenda.list()


def test_interface_lists_creates_pauses_and_deletes(home, monkeypatch):
    from jarvis.main import create_app

    from .test_api import H, login

    house, *_ = home
    client = TestClient(create_app(house), client=("192.168.1.5", 50000), base_url="https://jarvis.local")
    assert client.get("/api/agenda").status_code == 401
    login(client)
    res = client.post("/api/agenda", json={"text": "Mach jeden Tag um neun das Licht im Bad an"}, headers=H).json()
    assert res["created"] and "Jeden Tag um 9 Uhr" in res["reply"]
    assert client.post("/api/agenda", json={"text": "Hallo Welt"}, headers=H).status_code == 400
    row = client.get("/api/agenda").json()["rules"][0]
    assert row["next"] > time.time()
    assert client.put(f"/api/agenda/{row['id']}", json={"enabled": False}, headers=H).status_code == 200
    assert client.get("/api/agenda").json()["rules"][0]["enabled"] is False
    assert client.delete(f"/api/agenda/{row['id']}", headers=H).status_code == 200
    assert client.delete(f"/api/agenda/{row['id']}", headers=H).status_code == 404


def test_exceptions_are_kept_and_a_first_monday_is_not_every_monday(home):
    house, area, sent, _ = home
    say(house, area, "Wecke mich jeden Tag um 7, aber nicht am Sonntag")
    assert only(house).trigger["days"] == [0, 1, 2, 3, 4, 5]
    house.agenda.remove(only(house).id)
    assert asyncio.run(house.orders.handle(Turn(area=area, lang="de", text="Mach jeden ersten Montag im Monat um 9 Uhr das Licht im Flur an"))) is None


def test_all_blinds_of_the_house_and_own_blocks_can_be_planned(home):
    house, area, sent, _ = home
    say(house, area, "Fahr jeden Abend um 22 Uhr alle Rollos im Haus runter")
    assert len(only(house).actions) == 6 and not sent
