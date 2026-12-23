"""Commands that depend on the mode a device is in, midnight, and planned orders around a restart."""

import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from jarvis.brain import when
from jarvis.loxone.protocol import LOX_EPOCH
from tests.test_devices import cmds, home  # noqa: F401

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("Europe/Berlin"))


@pytest.mark.parametrize("mode", [3, 4, 5])
def test_heating_in_manual_mode_sets_the_manual_temperature(home, mode):  # noqa: F811
    house, _, e = home
    house.miniserver.values["s-om"] = mode
    assert cmds(house, e["Raumregler Bad"], "temperature", "23") == [("irc", "setManualTemperature/23.0")]


def test_heating_in_eco_holds_the_wish_for_a_while(home):  # noqa: F811
    house, _, e = home
    house.miniserver.structure.controls["irc"].states["activeMode"] = "s-am"
    house.miniserver.values.update({"s-om": 0, "s-am": 0})
    (_, command), = cmds(house, e["Raumregler Bad"], "temperature", "23")
    head, kind, until, degrees = command.split("/")
    assert (head, kind, degrees) == ("override", "3", "23.0")
    assert 2 * 3600 < int(until) + LOX_EPOCH - time.time() < 4 * 3600
    house.miniserver.values["s-am"] = 1
    assert cmds(house, e["Raumregler Bad"], "temperature", "23") == [("irc", "setComfortTemperature/23.0")]


@pytest.mark.parametrize("said,expected", [
    ("0 uhr", "2026-12-24T00:00"), ("0 uhr 30", "2026-12-24T00:30"), ("null uhr", "2026-12-24T00:00"),
    ("mitternacht", "2026-12-24T00:00"), ("24 uhr", "2026-12-24T00:00"), ("7 uhr", "2026-12-23T19:00"),
    ("12 uhr", "2026-12-23T12:00"),
])
def test_midnight_is_midnight(said, expected):
    assert when.parse_clock(said, NOW).strftime("%Y-%m-%dT%H:%M") == expected


def test_a_planned_order_waits_for_the_house_after_a_restart(dry_house):
    house, area, sent = dry_house
    house.settings.update({"loxone.host": "127.0.0.1"})
    house.miniserver.status = "verbinde"
    timer = {"id": "t", "kind": "action", "bereich_id": area.id, "lang": "de", "text": "licht in der küche aus", "label": "x"}

    async def go():
        task = asyncio.create_task(house._timer_due(timer))
        await asyncio.sleep(0.2)
        assert not sent
        house.miniserver.status = "verbunden"
        await asyncio.wait_for(task, 5)
        assert sent

    asyncio.run(go())


def test_a_partly_refused_planned_order_is_reported(dry_house):
    house, area, sent = dry_house
    said = []

    async def say(text, *args, **kwargs):
        said.append(text)

    house.speech.say = say
    area = house.areas.update(area.id, zone_uuid="zone")
    ordinary = house.miniserver.command
    refused = []

    async def command(uuid, cmd):
        if not refused or uuid in refused:
            refused.append(uuid)
            raise RuntimeError("refused")
        return await ordinary(uuid, cmd)

    house.miniserver.command = command
    asyncio.run(house.coordinator.run_scheduled(
        {"id": "t", "bereich_id": area.id, "lang": "de", "text": "alle rollos im ganzen haus runter", "label": "Rollos"}))
    titles = [e["title"] for e in house.events.recent()]
    assert any("nur teilweise" in t for t in titles) and said, titles


def test_stopping_the_timer_leaves_planned_switching_alone(house):
    due = time.time() + 500
    for kind in ("timer", "action"):
        house.timers.add(kind=kind, due_at=due, label=kind, text="", bereich_id="a", lang="de")
    assert house.timers.cancel(bereich_id="a", planned=False) == 1
    assert [t["kind"] for t in house.timers.list()] == ["action"]
