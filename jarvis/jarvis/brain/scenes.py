"""Explicitly taught names for existing Loxone scenes, scoped to the listening area."""

from __future__ import annotations

import re

from . import quick, saying
from .tools import Pending

TEACH = re.compile(r"merk(?:e)? dir[,: ]+(.{2,60}?) bedeutet (?:die )?(?:szene|stimmung) (.{1,60})", re.I)
FORGET = re.compile(r"vergiss (?:den )?szenennamen (.{2,60})", re.I)


class SceneNames:
    def __init__(self, house):
        self.house = house
        self.names = {(r["area"], r["name"]): r for r in house.db.all("SELECT * FROM scene_names")}

    def lesson(self, text, area, person_id):
        words = text.strip(" .!?")
        forget = FORGET.fullmatch(words)
        if forget:
            name = forget[1].casefold()
            previous = self.names.pop((area.id, name), None)
            self.house.db.execute("DELETE FROM scene_names WHERE area=? AND name=?", (area.id, name))
            return ("Den Szenennamen habe ich vergessen." if previous else "Diesen Szenennamen kenne ich hier nicht."), None
        teach = TEACH.fullmatch(words)
        if not teach:
            return None
        name, scene = teach[1].strip().casefold(), teach[2].strip()
        if not re.fullmatch(r"[\w -]{2,60}", name) or quick.parse(name) or name in {"ja", "nein", "stopp", "jarvis", "friday", "okay", "danke"}:
            return "Wählen Sie bitte einen eigenen Namen für die Szene.", None
        command = quick.parse("Szene " + scene)
        if not command or command.kind != "mood":
            return "Wie heißt die Szene in Loxone?", None
        entries, _ = quick.targets(self.house, area, command)
        if len(entries) != 1:
            return "Ich finde dafür keine eindeutige freigegebene Szene.", None
        entry = entries[0]
        question = f"Soll ich mir „{name}“ hier für die Szene {command.scene} {saying.room_phrase(entry.room) if entry.room else "in " + area.name} merken?"
        state = dict(area=area.id, name=name, uuid=entry.uuid, scene=command.scene)
        return question, Pending("learn_scene", question, state=state, person_id=person_id)

    def confirm(self, state):
        if not self.resolve(state):
            return "Die Szene ist nicht mehr verfügbar."
        self.house.db.execute("INSERT OR REPLACE INTO scene_names(area,name,uuid,scene) VALUES(?,?,?,?)",
                              (state["area"], state["name"], state["uuid"], state["scene"]))
        self.names[state["area"], state["name"]] = state
        return f"Ich habe mir „{state['name']}“ gemerkt."

    def resolve(self, row):
        entry = self.house.catalog.by_uuid(row["uuid"])
        if entry is None or not entry.allowed or entry.critical:
            return None
        if any(m.get("name") == row["scene"] for m in self.house.catalog.moods(entry.uuid, self.house.miniserver.state)):
            return entry
        return None
