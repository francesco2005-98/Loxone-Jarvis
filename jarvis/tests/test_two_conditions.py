"""Rules with two conditions, slow changes back again, and lights that were dimmed by hand."""

import asyncio
import time
from datetime import datetime

import pytest

from jarvis import agenda as agenda_module
from jarvis.agenda import RuleError, holds
from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def home(dry_house):
    house, area, sent = dry_house
    house.settings.update({"house.lat": 48.1, "house.lon": 11.6})
    session = AreaSession(area.id)

    def say(text):
        del sent[:]
        return asyncio.run(house.coordinator.handle_text(session, area, text, "de", None))[0]

    def report(**values):
        """New values from the Miniserver, and what the rules do about them."""
        async def go():
            keys = {k.replace("_", "-"): v for k, v in values.items()}
            house.miniserver.values.update(keys)
            house.agenda.changed(set(keys))
            for _ in range(20):
                await asyncio.sleep(0)
        del sent[:]
        asyncio.run(go())
        return list(sent)

    return house, say, report, sent


def test_dark_and_someone_there(home, monkeypatch):
    house, say, report, _ = home
    house.miniserver.values["s-pres"] = 0
    reply = say("Wenn es dunkel ist und jemand im Bad ist, mach das Licht im Bad an")
    assert reply == "Sehr wohl. Immer wenn im Bad jemand ist und es dunkel ist, schalte ich das Licht im Bad ein."
    rule = house.agenda.list()[0]
    assert rule.trigger["and"] == {"sun": "dark"}
    monkeypatch.setattr(house.agenda, "dark", lambda: False)
    assert report(s_pres=1) == []
    report(s_pres=0)
    monkeypatch.setattr(house.agenda, "dark", lambda: True)
    assert report(s_pres=1) == [("lc-bad", "plus")]


def test_the_order_of_the_halves_does_not_matter(home):
    house, say, _, _ = home
    say("Mach das Licht im Bad an, wenn jemand im Bad ist und es dunkel ist")
    assert house.agenda.list()[0].trigger["and"] == {"sun": "dark"}


def test_two_devices_have_to_agree(home):
    house, say, report, _ = home
    house.miniserver.values.update({"s-dach": 0, "s-hof": 0})
    reply = say("Immer wenn das Dachfenster offen ist und das Hoftor offen ist, mach das Licht im Flur an")
    assert reply == "Sehr wohl. Immer wenn das Dachfenster im Bad aufgeht und das Hoftor offen ist, schalte ich das Licht im Flur ein."
    assert report(s_dach=1) == []
    assert report(s_hof=1) == [("lc-flur", "plus")]  # The second half may come last.
    assert report(s_hof=1) == []


def test_the_report_names_the_first_and_mentions_the_second(home):
    house, say, _, _ = home
    say("Wenn das Dachfenster offen ist und das Hoftor offen ist, sag mir Bescheid")
    assert house.agenda.list()[0].say == "Hinweis: Das Dachfenster ist offen, während das Hoftor offen ist."


def test_a_gate_never_runs_from_two_conditions_either(home):
    house, say, _, sent = home
    reply = say("Wenn das Licht im Flur angeht und das Hoftor offen ist, mach das Garagentor zu")
    assert "nie von allein" in reply and not house.agenda.list() and not sent


def test_darkness_needs_a_location(home):
    house, _, _, _ = home
    house.settings.update({"house.lat": None, "house.lon": None})
    presence = next(e for e in house.catalog.entries() if e.type == "PresenceDetector")
    with pytest.raises(RuleError):
        house.agenda.add(area=None, trigger={"kind": "state", "uuid": presence.uuid, "is": "on", "and": {"sun": "dark"}}, say="Hallo")


def test_dark_follows_the_sun(home, monkeypatch):
    house, _, _, _ = home
    now = datetime.now(house.settings.tz)
    monkeypatch.setattr(agenda_module, "sun_times", lambda *a: (now.replace(hour=0, minute=0, second=0), now.replace(hour=23, minute=59, second=59)))
    assert house.agenda.dark() is False
    monkeypatch.setattr(agenda_module, "sun_times", lambda *a: (now.replace(year=now.year + 1), now.replace(year=now.year + 1)))
    assert house.agenda.dark() is True


def test_a_light_dimmed_by_hand_is_on(home):
    house, _, _, _ = home
    office = house.catalog.find("lc-buero")
    assert holds(house, office, "on") is True  # No active mood, but 30 percent.
    house.miniserver.values["s-buero-mv"] = 0
    assert holds(house, office, "on") is False


# ----------------------------------------------------------- only for a while
def test_heating_for_an_hour_goes_back_by_itself(home):
    house, say, _, sent = home
    assert say("Heizung im Bad für eine Stunde auf 24 Grad").endswith("In einer Stunde stelle ich auf 23 Grad zurück.")
    assert sent == [("irc-bad", "setManualTemperature/24.0")] or sent[0][0] == "irc-bad"
    rule = house.agenda.list()[0]
    assert rule.once and rule.actions[0]["value"] == "23" and 3500 < rule.trigger["ts"] - time.time() < 3700
    say("Mach das rückgängig")
    assert not house.agenda.list()


def test_only_what_was_on_comes_back(home):
    house, say, _, sent = home
    say("Für zehn Minuten alle Lichter im Haus aus")
    assert {u for u, _ in sent} == {"lc-kue", "lc-ess", "lc-buero"}
    assert {a["uuid"] for a in house.agenda.list()[0].actions} == {"lc-kue", "lc-ess", "lc-buero"}


def test_an_unknown_state_is_not_changed_for_a_while(home):
    house, say, _, sent = home
    del house.miniserver.values["s-irc-bad-t"]
    assert "nichts geändert" in say("Heizung im Bad für eine Stunde auf 24 Grad")
    assert not sent and not house.agenda.list()
