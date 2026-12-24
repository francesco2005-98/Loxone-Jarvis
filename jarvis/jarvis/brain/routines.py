"""Sentences of the household that stand for a few plain commands, taught by voice and scoped to the listening area.

"Merke dir: Guten Morgen bedeutet Rollos hoch und Licht an." After a yes, "Guten Morgen" runs those commands
at once, without Gemini. Only commands the quick path may plan are accepted, so never gate, alarm or window.
"""

from __future__ import annotations

import re

from ..db import dumps, loads
from ..voice.wake import WAKE_WORD, split_wake
from . import quick
from .tools import Pending, spoken_action

TEACH = re.compile(r"merk(?:e)? dir[,: ]+(.{2,60}?) (?:bedeutet|heißt|heisst)[,: ]+(.{3,240})", re.I)
FORGET = re.compile(r"vergiss (?:den satz|die routine|den befehl|den ablauf) (.{2,60})", re.I)
_SCENE = re.compile(r"(?:die )?(?:szene|stimmung)\b", re.I)
_RESERVED = {"ja", "nein", "stopp", "stop", "jarvis", "friday", "okay", "ok", "danke", "bitte", "hallo"}
SPLIT = re.compile(r"(?<!\d)\s*,\s*(?:und\s+)?(?!\d)|\s+und(?: dann| auch| danach)?\s+", re.I)


def key(text: str) -> str:
    """How a sentence is compared: without the name, punctuation and case."""
    woke, rest = split_wake(text or "")
    words = re.sub(r"[^\wäöüß ]", " ", (rest if woke else text or "").casefold())
    words = re.sub(rf"\b(?:bitte )?{WAKE_WORD}$", "", re.sub(r"\s+", " ", words).strip()).strip()
    return re.sub(r"^bitte | bitte$", "", words).strip()


class Routines:
    def __init__(self, house):
        self.house = house
        self.names = {(r["area"], r["name"]): loads(r["commands"], []) for r in house.db.all("SELECT * FROM routines")}

    def get(self, area_id: str, text: str) -> list[str] | None:
        return self.names.get((area_id, key(text)))

    def lesson(self, text, area, person_id, plan):
        """(reply, pending) for a sentence that teaches or forgets a routine, else None."""
        words = text.strip(" .!?")
        woke, rest = split_wake(words)
        words = rest.strip(" .!?") if woke else words
        forget = FORGET.fullmatch(words)
        if forget:
            name = key(forget[1])
            known = self.names.pop((area.id, name), None)
            self.house.db.execute("DELETE FROM routines WHERE area=? AND name=?", (area.id, name))
            if not known and "ablauf" in words.casefold() and self.house.agenda.list():
                return None  # "Vergiss den Ablauf für das Büro" means a standing order, see orders.py.
            return ("Den Satz habe ich vergessen." if known else "Diesen Satz kenne ich hier nicht."), None
        teach = TEACH.fullmatch(words)
        if not teach or _SCENE.match(teach[2].strip()):
            return None  # A name for a scene is taught in scenes.py.
        name = key(teach[1])
        if not re.fullmatch(r"[\wäöüß -]{2,60}", name) or name in _RESERVED or quick.parse(name) is not None:
            return "Dafür brauche ich einen eigenen Satz, der noch kein Befehl ist.", None
        parts = [p.strip() for p in SPLIT.split(teach[2].strip(" .!?")) if p and p.strip()]
        planned = plan(area, parts) if parts else None
        if not planned:
            return ("Das kann ich mir so nicht merken. Jeder Teil muss ein eindeutiger Befehl für freigegebenes "
                    "Licht, Rollos oder die Heizung sein."), None
        actions = ", ".join(
            spoken_action(entry.name, command.action, command.scene if command.kind == "mood" else command.value, "de")
            for command, entries in planned for entry in entries
        )
        question = f"Soll ich mir merken, dass „{name}“ hier bedeutet: {actions}?"
        state = dict(area=area.id, name=name, commands=parts)
        return question, Pending("learn_routine", question, state=state, person_id=person_id)

    def confirm(self, state) -> str:
        self.house.db.execute("INSERT OR REPLACE INTO routines(area,name,commands) VALUES(?,?,?)",
                              (state["area"], state["name"], dumps(state["commands"])))
        self.names[state["area"], state["name"]] = list(state["commands"])
        return f"Ich habe mir „{state['name']}“ gemerkt."
