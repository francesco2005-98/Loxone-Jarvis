"""Shopping list and other lists of the household, shared by all rooms."""

from __future__ import annotations

import re
import time

from .db import Database

SHOPPING, TODO = "Einkaufsliste", "To-do-Liste"
MAX_ITEMS = 200


def list_name(spoken: str) -> str:
    """The one name of a list, however it was said: "einkaufs liste", "Einkaufszettel", "todo liste"."""
    key = re.sub(r"[^a-zäöüß]", "", (spoken or "").casefold())
    if not key or key in {"liste", "einkaufsliste", "einkaufszettel", "einkauf", "shoppingliste"}:
        return SHOPPING
    if key in {"todoliste", "todo", "aufgabenliste", "aufgaben", "tudu", "tuduliste", "tudoliste", "erledigungsliste"}:
        return TODO
    return key[:40].capitalize()


class Lists:
    def __init__(self, db: Database):
        self._db = db

    def items(self, name: str) -> list[dict]:
        return self._db.all("SELECT id, text, added_at FROM list_items WHERE list = ? ORDER BY id", (name,))

    def names(self) -> list[str]:
        rows = self._db.all("SELECT list, MIN(id) AS first FROM list_items GROUP BY list ORDER BY first")
        return list(dict.fromkeys([SHOPPING, TODO, *(r["list"] for r in rows)]))

    def add(self, name: str, texts: list[str]) -> tuple[list[str], list[str]]:
        """(added, already there)."""
        there = {row["text"].casefold() for row in self.items(name)}
        added, known = [], []
        for text in (re.sub(r"\s+", " ", t).strip(" .,!?")[:100] for t in texts):
            if not text:
                continue
            if text.casefold() in there:
                known.append(text)
                continue
            if len(there) >= MAX_ITEMS:
                break
            there.add(text.casefold())
            added.append(text)
            self._db.execute("INSERT INTO list_items(list, text, added_at) VALUES(?,?,?)", (name, text, time.time()))
        return added, known

    def find(self, name: str, text: str) -> dict | None:
        """Exactly this entry, else the only one that contains the word ("Milch" for "zwei Liter Milch")."""
        wanted = text.casefold().strip()
        rows = self.items(name)
        exact = [r for r in rows if r["text"].casefold() == wanted]
        within = [r for r in rows if re.search(rf"\b{re.escape(wanted)}\b", r["text"].casefold())]
        return exact[0] if exact else within[0] if len(within) == 1 else None

    def remove(self, item_id: int) -> bool:
        return self._db.execute("DELETE FROM list_items WHERE id = ?", (item_id,)).rowcount > 0

    def clear(self, name: str) -> int:
        return self._db.execute("DELETE FROM list_items WHERE list = ?", (name,)).rowcount
