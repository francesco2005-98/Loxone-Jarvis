"""Opt-in spoken reminder from a Loxone rain contact and open window states."""

import asyncio
import time


class RainReminder:
    def __init__(self, house):
        self.house = house
        self.task = None
        self.next_check = 0.0
        self.dry = None
        house.miniserver.on_states(self.changed)

    def changed(self, _states):
        sensor = self.house.settings.get("house.rain_contact")
        if not sensor or (self.task and not self.task.done()):
            return
        entry = self.house.catalog.get(sensor)
        if not entry or not entry.allowed or entry.type != "InfoOnlyDigital":
            return
        rain = self.house.miniserver.state(entry.uuid, "active")
        if rain == 0 and self.dry == entry.uuid:
            return
        if rain == 1 and time.monotonic() < self.next_check:
            return
        self.task = self.house.background(self.check(), "rain-reminder")

    async def check(self):
        # Wait for the related state packets to arrive before reading the snapshot.
        await asyncio.sleep(0.2)
        house = self.house
        key = house.settings.get("house.rain_contact")
        entry = house.catalog.get(key)
        if not house.miniserver.connected or not entry or not entry.allowed or entry.type != "InfoOnlyDigital":
            return
        rain = house.miniserver.state(entry.uuid, "active")
        if rain == 0:
            self.dry = entry.uuid
            house.db.execute("DELETE FROM rain_notices WHERE sensor=?", (entry.uuid,))
            return
        if rain != 1:
            return
        self.dry = None
        for area in house.areas.list():
            if not house.notices_allowed(area):
                continue
            if not area.zone_uuid or house.db.one("SELECT 1 FROM rain_notices WHERE sensor=? AND area=?", (entry.uuid, area.id)):
                continue
            windows = [e for e in house.catalog.entries(only_allowed=True) if e.room in area.rooms and e.type == "Window"]
            names = [e.name for e in windows if (house.miniserver.state(e.uuid, "position") or 0) > 0.02]
            if not names:
                continue
            message = "Es regnet. Noch offen: " + ", ".join(names) + "."
            if await house.speech.say(message, "de", [area]):
                house.db.execute("INSERT OR IGNORE INTO rain_notices VALUES(?,?)", (entry.uuid, area.id))
                house.events.log("house", "Regenhinweis", area.name)
            else:
                self.next_check = time.monotonic() + 60
