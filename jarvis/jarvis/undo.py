"""Taking the last order back: what a device was like before, as an order that brings it there again."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from .agenda import _float
from .loxone.catalog import MOOD_OFF, _hsv, _white

if TYPE_CHECKING:
    from .house import House
    from .loxone.catalog import Entry

VALID_S = 900.0


@dataclass
class Undo:
    """Everything one sentence did."""

    turn: object
    at: float = field(default_factory=time.monotonic)
    # Kennung and Loxone UUID of a device -> its former state as (action, value, value2), None when that is not possible.
    devices: dict[tuple[str, str], tuple | None] = field(default_factory=dict)
    rules: list[str] = field(default_factory=list)
    timers: list[str] = field(default_factory=list)
    # Lists, notes and removed rules: each call takes one change back and says whether that worked.
    others: list[Callable[[], object]] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return time.monotonic() - self.at < VALID_S


def record(turn) -> Undo | None:
    """The note for this turn; the first order of a new sentence starts a new one."""
    session = getattr(turn, "session", None)
    if session is None:
        return None
    if session.undo is None or session.undo.turn is not turn:
        session.undo = Undo(turn)
    return session.undo


def also(turn, back: Callable[[], object]) -> None:
    if (last := record(turn)) is not None:
        last.others.append(back)


def former(house: "House", entry: "Entry", action: str) -> tuple | None:
    """The order that restores what the Miniserver reports right now. None for anything that cannot be restored safely."""
    if entry.critical or entry.group in ("gate", "alarm"):
        return None
    state = lambda key: house.miniserver.state(entry.uuid, key)  # noqa: E731
    kind = entry.type
    if kind == "Switch":
        active = _float(state("active"))
        return None if active is None else ("on" if active > 0 else "off", None, None)
    if kind in ("Dimmer", "EIBDimmer"):
        level = _float(state("position"))
        return None if level is None else ("dim", f"{level:.0f}", None) if level > 0 else ("off", None, None)
    if kind == "LightControllerV2":
        raw = state("activeMoods")
        try:
            moods = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return None
        if not isinstance(moods, list):
            return None
        if moods == [MOOD_OFF]:
            return ("off", None, None)
        master = house.miniserver.structure.child(entry.uuid, "/masterValue")
        level = _float(house.miniserver.state(master.uuid, "position")) if master else None
        if not moods:
            # No mood is active: dark, or set by hand to some level.
            return None if level is None else ("dim", f"{level:.0f}", None) if level > 0 else ("off", None, None)
        if action == "dim" and level:
            return ("dim", f"{level:.0f}", None)
        known = {m.get("id") for m in house.catalog.moods(entry.uuid, house.miniserver.state)}
        return ("scene", str(moods[0]), None) if len(moods) == 1 and moods[0] in known else None
    if kind == "ColorPickerV2":
        color = state("color")
        if white := _white(color):
            return ("white", str(white[1]), white[0]) if white[0] else ("off", None, None)
        if not str(color or "").startswith("hsv"):
            return None
        hue, saturation, level = _hsv(color)
        return ("color", f"hsv({hue},{saturation},{level})", level) if level else ("off", None, None)
    if kind in ("Jalousie", "Window"):
        if action == "slat":
            slat = _float(state("shadePosition"))
            return None if slat is None else ("slat", f"{slat * 100:.0f}", None)
        position = _float(state("position"))
        return None if position is None else ("position", f"{position * 100:.0f}", None)
    if kind == "IRoomControllerV2":
        value = _float(state("operatingMode" if action == "mode" else "tempTarget"))
        return None if value is None else (("mode", f"{value:.0f}", None) if action == "mode" else ("temperature", f"{value:g}", None))
    if kind in ("Slider", "ValueSelector", "UpDownAnalog"):
        value = _float(state("value"))
        return None if value is None else ("set", f"{value:g}", None)
    return None
