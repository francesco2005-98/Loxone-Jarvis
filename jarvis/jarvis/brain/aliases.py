"""Words of the household: room aliases, floors, device aliases and device type words.

Read from jarvis/config/aliases.yaml in the repository and from aliases.yaml in the data volume; the
second one wins. Both are re-read when they change, so an edit in the volume applies at once.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "config" / "aliases.yaml"


def key(text: str) -> str:
    """How words are compared: lower case, no punctuation, single spaces."""
    return re.sub(r"\s+", " ", re.sub(r"[^\wäöüß ]+", " ", (text or "").lower())).strip()


@dataclass
class Words:
    rooms: dict[str, list[str]] = field(default_factory=dict)      # Loxone room -> spoken names
    floors: dict[str, list[str]] = field(default_factory=dict)     # spoken word -> Loxone rooms
    devices: dict[str, list[str]] = field(default_factory=dict)    # Loxone device name -> spoken names
    types: dict[str, list[str]] = field(default_factory=dict)      # light/shading/... -> words


LEARNED = "stockwerke.yaml"  # Floors taught by voice. The household's own aliases.yaml is never rewritten.


def _merge(base: Words, data: Any) -> Words:
    if not isinstance(data, dict):
        return base
    for section in ("rooms", "floors", "devices", "types"):
        values = data.get(section)
        if not isinstance(values, dict):
            continue
        target = getattr(base, section)
        for name, spoken in values.items():
            if not name:
                continue
            words = [str(w) for w in (spoken if isinstance(spoken, list) else [spoken]) if w not in (None, "")]
            target[str(name)] = list(dict.fromkeys([*target.get(str(name), []), *words]))
    return base


class Aliases:
    def __init__(self, data_dir: Path | None = None):
        self.files = [DEFAULT_FILE] + ([Path(data_dir) / "aliases.yaml"] if data_dir else [])
        self.learned = Path(data_dir) / LEARNED if data_dir else None
        if self.learned:
            self.files.insert(1, self.learned)
        self._stamp: tuple = ()
        self._rooms_of: tuple | None = None
        self._words = Words()

    def _current(self) -> tuple:
        stamp = []
        for path in self.files:
            try:
                stamp.append((str(path), path.stat().st_mtime_ns))
            except OSError:
                stamp.append((str(path), None))
        return tuple(stamp)

    @property
    def words(self) -> Words:
        stamp = self._current()
        if stamp != self._stamp:
            self._stamp = stamp
            self._words = self._load()
        return self._words

    def _load(self) -> Words:
        import yaml

        words = Words()
        for path in self.files:
            if not path.exists():
                continue
            try:
                words = _merge(words, yaml.safe_load(path.read_text("utf-8")) or {})
            except Exception as exc:  # noqa: BLE001  a typo in the file must not stop the assistant
                log.warning("aliases in %s not read: %s", path, exc)
        return words

    # ------------------------------------------------------------------ lookups
    def room_names(self, known_rooms: list[str]) -> dict[str, str]:
        """Spoken name -> Loxone room, for the rooms that exist. A room is always its own name."""
        words, asked = self.words, tuple(known_rooms)
        if self._rooms_of is not None and self._rooms_of[0] is words and self._rooms_of[1] == asked:
            return dict(self._rooms_of[2])  # Asked ten times for one sentence, and the rooms hardly ever change.
        known = {key(room): room for room in known_rooms if room}
        out = dict(known)
        for room, spoken in words.rooms.items():
            target = known.get(key(room))
            if target is None:
                continue
            for word in spoken:
                out.setdefault(key(word), target)
        self._rooms_of = (words, asked, dict(out))
        return out

    def floor(self, word: str) -> list[str] | None:
        """The rooms of a floor word ("unten"), or None when the household has not set it."""
        for name, rooms in self.words.floors.items():
            if key(name) == key(word):
                return [str(r) for r in rooms or []]
        return None

    def learn_floor(self, word: str, rooms: list[str]) -> bool:
        """Remember which rooms "oben" means. What aliases.yaml says about the same word is added to it."""
        import yaml

        if self.learned is None:
            return False
        try:
            known = (yaml.safe_load(self.learned.read_text("utf-8")) or {}).get("floors") or {} if self.learned.exists() else {}
        except Exception:  # noqa: BLE001  an unreadable file is written anew
            known = {}
        known[key(word)] = list(rooms)
        self.learned.write_text(yaml.safe_dump({"floors": known}, allow_unicode=True), "utf-8")
        self._stamp = ()
        return True

    def device_aliases(self, name: str) -> list[str]:
        for device, spoken in self.words.devices.items():
            if key(device) == key(name):
                return spoken
        return []

    def type_words(self, group: str) -> set[str]:
        return {key(w) for w in self.words.types.get(group, [])}
