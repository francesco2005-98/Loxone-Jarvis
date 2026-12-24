"""What Jarvis would make of a typed sentence, without doing any of it.

The sentence runs through the very same code as a spoken one, but in a copy of the house that lives in a temporary
directory for the length of one request: settings, rooms, devices, lists and rules are copied, the stored passwords
and keys are not. The copy has no connection. Its Miniserver only writes down what it would have sent, its voice says
nothing, and what would go to Gemini is only reported as such.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import shutil
import sqlite3
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .areas import Area
from .db import Database
from .loxone.protocol import Reply
from .security import PASSWORD_KEY
from .voice.arbitration import AreaSession
from .voice.stt import polish

if TYPE_CHECKING:
    from .house import House

# What a sentence can refer to. The state history is capped, everything else is small.
TABLES = ("bereiche", "timers", "controls", "scene_names", "routines", "rules", "list_items")
HISTORY_ROWS = 20_000
# Without these the copy could not reach anything even if it tried.
LEFT_OUT = (PASSWORD_KEY, "loxone.host", "loxone.user", "audioserver.host", "mcp.url")
PERSON = "probe"
_WAKE = re.compile(r"^\s*(?:hey|hallo|he|ok|okay)?[ ,]*(?:jarvis|friday)\b[ ,.!:]*", re.I)
_busy = asyncio.Lock()


async def understand(house: "House", text: str, area: Area | None) -> dict[str, Any]:
    """One at a time: a copy costs a tenth of a second of processor time that the recognition may need."""
    async with _busy:
        folder = Path(tempfile.mkdtemp(prefix="jarvis-probe-"))
        try:
            shadow = await asyncio.to_thread(_copy, house, folder)
            try:
                return await _ask(house, shadow, text, area)
            finally:
                await shadow.brain.close()
                shadow.feedback.close()
                shadow.db.close()
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, True)


def _copy(house: "House", folder: Path) -> "House":
    from .house import House

    config = replace(house.config, data_dir=folder, models_dir=folder / "none", secret_key=secrets.token_hex(24), piper_url="",
                     initial_password=None)
    Database(config.db_path).close()  # The empty tables.
    conn = sqlite3.connect(config.db_path, uri=True, isolation_level=None)
    try:
        conn.execute("ATTACH ? AS live", (f"file:{quote(str(house.config.db_path))}?mode=ro",))
        for table in TABLES:
            conn.execute(f"INSERT INTO main.{table} SELECT * FROM live.{table}")
        conn.execute(f"INSERT INTO main.settings SELECT * FROM live.settings WHERE key NOT IN ({', '.join('?' * len(LEFT_OUT))})", LEFT_OUT)
        conn.execute("INSERT INTO main.state_log SELECT * FROM live.state_log ORDER BY ts DESC LIMIT ?", (HISTORY_ROWS,))
    finally:
        conn.close()
    for name in ("aliases.yaml", "phrases.json", "phrases-friday.json"):
        if (house.config.data_dir / name).exists():
            shutil.copyfile(house.config.data_dir / name, folder / name)
    return House(config)


def rehearse(house: "House", shadow: "House") -> tuple[list[tuple[str, str]], list[str]]:
    """Cut the copy off from everything outside. (what it would have sent, what it would have asked Gemini)"""
    sent: list[tuple[str, str]] = []
    gemini: list[str] = []

    async def command(uuid: str, cmd: str) -> Reply:
        sent.append((uuid, cmd))
        return Reply("ok", "1", 200)

    async def answer(turn, history):
        gemini.append(turn.text)
        return "", history

    async def scene_reaction(turn, hint):
        gemini.append(turn.text)
        return ""

    async def speak(turn, history, instruction):
        gemini.append(turn.text)
        return ""

    async def nothing(*_: Any, **__: Any) -> None:
        return None

    async def play_query(zone, query):
        sent.append((zone.uuid, "search"))
        return f"„{query}“"

    def background(coro, name):
        coro.close()
        return None

    def no_client():
        raise RuntimeError("the copy never asks Gemini")

    shadow.miniserver.command = command
    refresh(house, shadow)
    shadow.catalog.sync(house.miniserver.structure)
    # With a key, so that a sentence takes the same way as in the real house. Nothing can use it: there is no client.
    shadow.secrets.set("gemini.api_key", "probe")
    shadow.brain._genai = no_client
    shadow.brain.answer, shadow.brain.scene_reaction, shadow.brain.speak = answer, scene_reaction, speak
    shadow.brain.suggest = nothing
    shadow.background = background
    shadow.speech.say = shadow.speech.prepare = nothing
    shadow.audioserver.ready_for = lambda *_: False
    shadow._favorites = dict(house._favorites)
    shadow._load_favorites = nothing
    shadow.play_query = play_query
    return sent, gemini


def refresh(house: "House", shadow: "House") -> None:
    """The copy sees the house as it is now."""
    live, copy = house.miniserver, shadow.miniserver
    copy.structure, copy.values, copy.texts = live.structure, dict(live.values), dict(live.texts)
    copy.status, copy.last_sync = "verbunden", live.last_sync


async def _ask(house: "House", shadow: "House", text: str, area: Area | None) -> dict[str, Any]:
    sent, gemini = rehearse(house, shadow)
    session = AreaSession("probe")
    place = area or Area("probe", "Probe", None, None, [])
    said = polish(_WAKE.sub("", text)) or text
    reply, done = await shadow.coordinator.handle_text(session, place, said, "de", PERSON)
    asks = session.pending is not None
    if gemini:
        path = "gemini"
    elif not reply and not done:
        path = "still"
    else:
        path = "lokal"
    names = {entry.uuid: entry for entry in shadow.catalog.entries()}
    devices = []
    for uuid, _cmd in sent:
        entry = names.get(uuid) or names.get(uuid.split("/")[0])
        label = " · ".join(filter(None, (entry.name, entry.room))) if entry else ""
        if label and label not in devices:
            devices.append(label)
    return {
        "text": said,
        "path": path,
        "reply": "" if gemini else reply,
        "done": list(done),
        "devices": devices,
        "asks": asks,
        "reason": str(session.route.get("reason", "")),
        "gemini_ready": house.secrets.has("gemini.api_key"),
        "connected": house.miniserver.connected,
    }
