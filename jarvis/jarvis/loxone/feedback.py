"""Track physical feedback separately from successful command acknowledgements."""

import asyncio
import math


class DeviceFeedback:
    def __init__(self, server, events):
        self.server = server
        self.events = events
        self.pending = {}
        server.on_states(self.changed)

    def accepted(self, entry, action, value, sent_at):
        # Keep the latest order per device. Motion may take substantially longer than a switch.
        self.forget(entry.uuid)
        if entry.type in {"Switch", "Dimmer", "EIBDimmer"} and action in {"on", "off", "dim"}:
            key = "active" if entry.type == "Switch" else "position"
            target = None if action == "on" else float(value) if action == "dim" else 0
            timeout = 5
        elif entry.type in {"Window", "Jalousie", "Gate"} and action in {"up", "down", "open", "close", "position"}:
            key = "position"
            if action == "position":
                target = float(value) / 100
            elif entry.type == "Jalousie":
                target = 1 if action == "down" else 0
            else:
                target = 1 if action == "open" else 0
            timeout = 90
        else:
            return
        device = self.server.structure.controls.get(entry.uuid)
        state_id = device.states.get(key) if device else None
        if not state_id or not self.server.connected:
            return
        deadline = asyncio.get_running_loop().call_later(timeout, self.expired, entry.uuid)
        self.pending[entry.uuid] = (state_id, key, target, entry.name, sent_at, deadline)
        self.changed({state_id})

    def forget(self, uuid):
        previous = self.pending.pop(uuid, None)
        if previous:
            previous[-1].cancel()

    def expired(self, uuid):
        previous = self.pending.get(uuid)
        if previous:
            self.events.log("feedback", previous[3], "Zielzustand im Zeitfenster nicht bestätigt")
            self.forget(uuid)

    def changed(self, state_ids):
        for uuid, (state_id, key, target, name, sent_at, _) in tuple(self.pending.items()):
            if state_id not in state_ids:
                continue
            current = self.server.state(uuid, key)
            if not isinstance(current, (int, float)):
                continue
            reached = current > 0 if target is None else math.isclose(current, target, abs_tol=0.01)
            if reached:
                after_send = self.server.received_at.get(state_id, 0) >= sent_at
                detail = "Zielzustand vom Miniserver gemeldet" if after_send else "Letzter bekannter Zustand entsprach bereits dem Ziel"
                self.events.log("feedback", name, detail)
                self.forget(uuid)

    def close(self):
        for uuid in tuple(self.pending):
            self.forget(uuid)
