"""Track physical feedback separately from successful command acknowledgements."""

import asyncio
import math
import json

from ..voice.timing import voice_trace
from .catalog import MOOD_OFF


class DeviceFeedback:
    def __init__(self, server, events):
        self.server = server
        self.events = events
        self.pending = {}
        self.observed = set()
        server.on_states(self.changed)

    def accepted(self, entry, action, value, sent_at, wire_command=None, on_silent=None):
        """on_silent(name) is called when a quick device neither reported anything nor is in the wanted state."""
        # Keep the latest order per device. Motion may take substantially longer than a switch.
        self.forget(entry.uuid)
        if entry.type in {"Switch", "Dimmer", "EIBDimmer"} and action in {"on", "off", "dim"}:
            key = "active" if entry.type == "Switch" else "position"
            target = None if action == "on" else _level(wire_command, value) if action == "dim" else 0
            timeout = 5
        elif entry.type in {"Window", "Jalousie", "Gate"} and action in {"up", "down", "open", "close", "position"}:
            key = "position"
            if action == "position":
                target = _level(wire_command, value) / 100
            elif entry.type == "Jalousie":
                target = 1 if action == "down" else 0
            else:
                target = 1 if action == "open" else 0
            timeout = 90
        elif entry.type == "CarCharger" and action in {"on", "off"}:
            key, target, timeout = "charging", int(action == "on"), 30
        elif entry.type == "LightControllerV2" and action in {"on", "off", "scene"}:
            key, timeout = "activeMoods", 5
            target = int(wire_command[9:]) if wire_command and wire_command.startswith("changeTo/") else None
        elif action == "bound" and value in entry.voice_feedback:
            mapping = entry.voice_feedback[value]
            if entry.voice_commands.get(value) != mapping["command"]:
                return
            key, target, timeout = mapping["state"], mapping["target"], 30
        else:
            return
        device = self.server.structure.controls.get(entry.uuid)
        state_id = device.states.get(key) if device else None
        if not state_id or not self.server.connected:
            return
        deadline = asyncio.get_running_loop().call_later(timeout, self.expired, entry.uuid)
        notify = on_silent if timeout <= 5 else None  # A blind may simply have been stopped by hand.
        self.pending[entry.uuid] = (state_id, key, target, entry.name, sent_at, voice_trace.get(), action, notify, deadline)
        self.changed({state_id})
        return entry.uuid not in self.pending

    def forget(self, uuid):
        self.observed.discard(uuid)
        previous = self.pending.pop(uuid, None)
        if previous:
            previous[-1].cancel()

    def expired(self, uuid):
        previous = self.pending.get(uuid)
        if previous:
            if previous[5]:
                previous[5].mark("feedback_timeout", uuid)
            self.events.log("feedback", previous[3], "Zielzustand im Zeitfenster nicht bestätigt")
            state_id, key, target, name, _sent, _trace, action, notify, _deadline = previous
            silent = uuid not in self.observed and self._reached(self.server.state(uuid, key), key, target, action) is False
            self.forget(uuid)
            if silent and notify:
                notify(name)

    @staticmethod
    def _reached(current, key, target, action):
        """True or False once the state can be judged, None while it cannot."""
        if key == "activeMoods":
            try:
                ids = json.loads(current) if isinstance(current, str) else current
                if not isinstance(ids, list):
                    return None
                ids = {int(i) for i in ids}
            except (TypeError, ValueError):
                return None
            if action == "off":
                return not ids or ids == {target}
            return target in ids if target is not None else bool(ids - {MOOD_OFF, 0})
        if isinstance(current, (int, float)):
            return current > 0 if target is None else math.isclose(current, target, abs_tol=0.01)
        return None

    def changed(self, state_ids):
        for uuid, (state_id, key, target, name, sent_at, trace, action, _notify, _) in tuple(self.pending.items()):
            if state_id not in state_ids:
                continue
            current = self.server.state(uuid, key)
            if self.server.received_at.get(state_id, 0) < sent_at:
                continue
            if uuid not in self.observed:
                self.observed.add(uuid)
                if trace:
                    trace.mark("state_event", uuid, moment=self.server.received_at[state_id])
            if self._reached(current, key, target, action):
                if trace:
                    trace.mark("feedback", uuid)
                detail = "Zielzustand vom Miniserver gemeldet"
                self.events.log("feedback", name, detail)
                self.forget(uuid)

    def close(self):
        for uuid in tuple(self.pending):
            self.forget(uuid)


def _level(wire_command, value):
    """The level that was really sent: "150" goes out as 100, and 49.6 as 50."""
    number = str(wire_command or "").rsplit("/", 1)[-1]
    try:
        return float(number)
    except ValueError:
        return float(str(value).replace(",", ".").rstrip("% "))
