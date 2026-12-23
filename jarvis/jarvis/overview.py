"""What is open and what is lit, by name: for "Ist alles zu?", the rain reminder and the report on the house."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from .agenda import holds
from .brain import saying

if TYPE_CHECKING:
    from .house import House
    from .loxone.catalog import Entry

# WindowMonitor reports one number per window: 1 closed, 2 tilted, 4 open, 8 locked, 16 unlocked.
_TILTED, _OPEN = 2, 4


def windows_of(house: "House", monitor: "Entry") -> list[tuple[str, str | None, str]]:
    """(name, room, "offen" or "gekippt") for every open window a WindowMonitor lists."""
    control = house.miniserver.structure.controls.get(monitor.uuid)
    listed = (control.details.get("windows") if control else None) or []
    raw: Any = house.miniserver.state(monitor.uuid, "windowStates")
    states = raw.split(",") if isinstance(raw, str) else raw if isinstance(raw, list) else []
    rooms = getattr(house.miniserver.structure, "rooms", {})
    found = []
    for window, value in zip(listed, states):
        try:
            bits = int(float(value))
        except (TypeError, ValueError):
            continue
        if isinstance(window, dict) and bits & (_OPEN | _TILTED):
            name = str(window.get("name") or "Fenster").strip()
            found.append((name, rooms.get(window.get("room")), "offen" if bits & _OPEN else "gekippt"))
    return found


def _placed(name: str, room: str | None) -> str:
    outside = (room or "").casefold() in {"außen", "aussen", "draußen"}
    if not room or outside or room.casefold() in name.casefold():
        return name
    return f"{name} {saying.room_phrase(room)}"


def _spoken(entry: "Entry") -> str:
    """ "das Dachfenster im Bad"."""
    outside = (entry.room or "").casefold() in {"außen", "aussen", "draußen"}
    name = saying.thing(entry, "nom")
    return name if outside or not entry.room or entry.room.casefold() in name.casefold() else f"{name} {saying.room_phrase(entry.room)}"


def open_things(house: "House", rooms: list[str] | None = None, *, gates: bool = True) -> tuple[list[str], int, bool]:
    """(names of what is open, further open ones without a name, whether anything reports at all)."""
    names: list[str] = []
    unnamed, known = 0, False
    entries = house.catalog.entries(only_allowed=True)
    for entry in entries:
        if entry.type == "WindowMonitor":
            if rooms is not None and entry.room and entry.room not in rooms:
                continue
            counts = [house.miniserver.state(entry.uuid, key) for key in ("numOpen", "numTilted")]
            listed = [w for w in windows_of(house, entry) if rooms is None or w[1] in rooms]
            known = known or bool(listed) or any(isinstance(c, (int, float)) for c in counts)
            names += [_placed(name, room) + (" (gekippt)" if how == "gekippt" else "") for name, room, how in listed]
            if not listed and rooms is None:
                unnamed += sum(int(c) for c in counts if isinstance(c, (int, float)))
            continue
        if entry.type not in ("Window", "InfoOnlyDigital") and not (gates and entry.type == "Gate"):
            continue
        if rooms is not None and entry.room not in rooms:
            continue
        if entry.type == "InfoOnlyDigital" and not _contact(house, entry):
            continue
        opened = holds(house, entry, "open")
        known = known or opened is not None
        if opened:
            names.append(_spoken(entry))
    plain = lambda name: re.sub(r"^(?:der|die|das) | \(gekippt\)$", "", name.casefold())  # noqa: E731
    unique: list[str] = []
    for name in names:
        # Motorised windows are usually listed by the monitor as well.
        if not any(plain(name) in plain(other) or plain(other) in plain(name) for other in unique):
            unique.append(name)
    return unique, max(0, unnamed - sum(1 for e in entries if e.type == "Window" and holds(house, e, "open"))), known


def _contact(house: "House", entry: "Entry") -> bool:
    """A door or window contact, told by the texts it has in Loxone Config."""
    control = house.miniserver.structure.controls.get(entry.uuid)
    texts = (control.details.get("text") if control else None) or {}
    words = " ".join(str(t) for t in texts.values()).casefold() if isinstance(texts, dict) else ""
    return any(word in words for word in ("offen", "geöffnet", "open"))


def lit_rooms(house: "House") -> tuple[list[str], bool]:
    """(rooms or lights that are on, whether any light reports)."""
    lights = [e for e in house.catalog.entries(only_allowed=True) if e.group == "light"]
    states = {e.uuid: holds(house, e, "on") for e in lights}
    lit, known = [], False
    for entry in lights:
        if states[entry.uuid] is None or (entry.parent and states.get(entry.parent) is not None):
            continue
        known = True
        if states[entry.uuid]:
            lit.append(saying.room_phrase(entry.room) if entry.room else entry.name)
    return list(dict.fromkeys(lit)), known


def joined(names: list[str], limit: int = 5) -> str:
    shown = [n.replace(" (gekippt)", ", gekippt") if len(names) == 1 else n.replace(" (gekippt)", "") for n in names]
    if len(shown) > limit:
        return ", ".join(shown[:limit]) + f" und {len(shown) - limit} weitere"
    return " und ".join(filter(None, [", ".join(shown[:-1]), shown[-1]])) if shown else ""


def closed_reply(house: "House", *, doors: bool = True, lights: bool = False) -> str | None:
    """Whether everything is closed (and dark), with names where it is not. None when nothing can tell."""
    said, fine, known = [], [], False
    if doors:
        names, unnamed, reports = open_things(house)
        known = known or reports
        if names:
            if unnamed:
                names = names + ["ein weiteres Fenster" if unnamed == 1 else f"{unnamed} weitere Fenster oder Türen"]
            said.append(f"Offen {'ist' if len(names) == 1 else 'sind'} noch {joined(names)}.")
        elif unnamed:
            said.append(f"{'Ein Fenster oder eine Tür ist' if unnamed == 1 else f'{unnamed} Fenster oder Türen sind'} noch offen.")
        elif reports:
            fine.append("alles ist zu")
    if lights:
        lit, reports = lit_rooms(house)
        known = known or reports
        if lit:
            said.append(f"Licht brennt noch {joined(lit)}.")
        elif reports:
            fine.append("alle Lichter sind aus")
    if not known:
        return None
    if not said:
        return ("Ja, " + " und ".join(fine) + ".") if fine else None
    return "Noch nicht ganz. " + " ".join(said) + (f" Aber {fine[0]}." if fine else "")
