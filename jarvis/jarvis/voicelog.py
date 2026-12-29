"""One short line per spoken sentence, with where the time went.

The log answers "why did that take so long?". It is bounded twice: by a fixed number of rows and by the
retention of the activity log, so it cannot grow. Rejected wake-ups are kept in a smaller ring of their own
and never push real sentences out.
"""

from __future__ import annotations

import logging
import re
import time
from difflib import SequenceMatcher
from typing import Any

from . import persona
from .db import Database, dumps, loads

log = logging.getLogger(__name__)

MAX_TURNS = 1000
MAX_DROPS = 200
SLOW_MS = 3000
# Said again this soon in the same room, after nothing was done: the first time did not work.
AGAIN_S = 30
ALIKE = 0.6
MAX_TROUBLE = 12
_FILLER = {"bitte", "mal", "doch", "jarvis", "friday", "die", "das", "der", "den", "dem", "kannst", "könntest", "du", "mir", "uns", "noch"}
STEPS = (
    ("pause", "Warten auf das Satzende"),
    ("stt", "Spracherkennung"),
    ("gemini", "Gemini"),
    ("local", "Jarvis intern"),
    ("tts", "Stimme erzeugen"),
    ("upload", "Übertragung zum Audioserver"),
    ("server", "Start am Lautsprecher"),
)
PATHS = {
    "local": "Lokal",
    "gemini": "Gemini",
    "search": "Gemini mit Websuche",
    "offline": "Gemini nicht erreichbar",
    "drop": "Ohne Ergebnis",
}


def build(*, source: str, area: str, text: str, reply: str, actions: list[str], pause_ms: float, stt_ms: float,
          to_audio_ms: float | None, answer_ms: float, voice: dict | None, stats: dict | None, switching: dict | None = None,
          route: dict | None = None) -> dict:
    """The stored entry for one answered sentence. All times in milliseconds."""
    stats = stats or {}
    voice = {k: max(0, int(v or 0)) for k, v in (voice or {}).items() if k in ("tts", "upload", "server")}
    spoken = to_audio_ms is not None
    wait = max(0.0, float(to_audio_ms if spoken else answer_ms))
    voiced = sum(voice.values()) if spoken else 0
    gemini = min(max(0.0, float(stats.get("gemini_wait_ms") or 0.0)), max(0.0, wait - voiced))
    steps = {"pause": pause_ms, "stt": stt_ms, "gemini": gemini, "local": max(0.0, wait - voiced - gemini)}
    if spoken:
        steps.update(voice)
    steps = {key: int(round(value)) for key, value in steps.items() if value and value >= 1}
    calls = int(stats.get("gemini_calls") or 0)
    path = "offline" if stats.get("gemini_error") and not reply_from_gemini(stats) else "search" if stats.get("search") else "gemini" if calls else "local"
    notes = []
    route = {k: v for k, v in (route or {}).items() if k in ("stage", "reason", "intent", "normalized", "confidence")}
    if route.get("stage"):
        notes.append(f"Weg: {'Gemini' if route['stage'] == 'gemini' else 'lokal'}, weil {route.get('reason') or 'ohne Angabe'}")
    if route.get("normalized") and route["normalized"] != (text or "").casefold():
        notes.append(f"Normalisiert: „{str(route['normalized'])[:160]}“")
    if route.get("intent"):
        notes.append("Erkannt: " + ", ".join(f"{k} {v}" for k, v in route["intent"].items()))
    if calls > 1:
        notes.append(f"{calls} Anfragen an Gemini in diesem Satz")
    if stats.get("search"):
        notes.append("Websuche über Gemini")
    if stats.get("gemini_error"):
        notes.append(f"Gemini-Fehler: {str(stats['gemini_error'])[:120]}")
    if stats.get("early"):
        notes.append("Gemini schon in der Sprechpause gefragt")
    if stats.get("gemini_retry"):
        notes.append(f"Zweiter Versuch: {str(stats['gemini_retry'])[:160]}")
    if stats.get("input_tokens"):
        notes.append(f"Größte Anfrage an Gemini: {int(stats['input_tokens']):,} Tokens".replace(",", "."))
    if stats.get("model") and calls:
        notes.append(f"Modell {stats['model']}" + (f", Nachdenken {stats['thinking']}" if stats.get("thinking") else ""))
    if spoken and voice.get("tts", 0) > 250:
        notes.append("Stimme neu erzeugt, der Satz lag nicht im Zwischenspeicher")
    if not spoken and reply:
        notes.append("Kein Wiedergabestart gemeldet")
    if switching and switching.get("ack_ms") is not None:
        writes = int(switching.get("writes") or 0)
        many = f", langsamster von {writes} Befehlen" if writes > 1 else ""
        notes.append(f"Miniserver-Quittung nach {int(round(switching['ack_ms']))} ms{many}")
    total = int(round(sum(steps.values())))
    slowest = max(steps, key=steps.get) if steps else ""
    return {
        "kind": "turn", "ts": time.time(), "source": source, "area": area, "text": (text or "")[:200], "reply": (reply or "")[:300],
        "actions": [str(a)[:80] for a in (actions or [])[:8]], "path": path, "total_ms": total, "steps": steps,
        "slowest": slowest, "notes": notes, "route": route,
    }


def reply_from_gemini(stats: dict) -> bool:
    return bool(stats.get("gemini_ok"))


def dropped(*, source: str, area: str, reason: str, text: str = "", pause_ms: float = 0, stt_ms: float = 0,
            notes: list[str] | None = None) -> dict:
    """A wake-up that led to nothing, with the reason first."""
    steps = {key: int(round(value)) for key, value in (("pause", pause_ms), ("stt", stt_ms)) if value and value >= 1}
    return {
        "kind": "drop", "ts": time.time(), "source": source, "area": area, "text": (text or "")[:200], "reply": "",
        "actions": [], "path": "drop", "total_ms": sum(steps.values()), "steps": steps,
        "slowest": max(steps, key=steps.get) if steps else "", "notes": [persona.named(reason)[:200], *[str(n)[:200] for n in (notes or [])[:4]]],
    }


def _words(text: str) -> list[str]:
    return [word for word in re.findall(r"[\wäöüß]+", (text or "").casefold()) if word not in _FILLER]


def trouble(entries: list[dict]) -> list[dict]:
    """Which sentences keep failing, most frequent first. Only from what the log holds anyway, nothing extra is stored.

    "again": nothing was done and much the same was said again at once. "detour": it was an order for the house, and
    Gemini had to carry it out, which takes seconds instead of a moment.
    """
    groups: dict[tuple, dict] = {}
    before: dict[tuple, dict] = {}
    for entry in sorted(entries, key=lambda e: e.get("ts") or 0):
        words = _words(entry.get("text", ""))
        if not words:
            continue
        if entry.get("actions") and entry.get("path") in ("gemini", "search"):
            _count(groups, "detour", words, entry, entry["actions"])
        place = (entry.get("area"), entry.get("source"))
        last = before.get(place)
        if last and not last.get("actions") and entry["ts"] - last["ts"] <= AGAIN_S + (entry.get("total_ms") or 0) / 1000:
            if SequenceMatcher(None, " ".join(_words(last["text"])), " ".join(words)).ratio() >= ALIKE:
                _count(groups, "again", _words(last["text"]), last, [], entry["text"])
        before[place] = entry
    return sorted(groups.values(), key=lambda g: (-g["count"], -g["ts"]))[:MAX_TROUBLE]


def _count(groups: dict, why: str, words: list[str], entry: dict, actions: list, then: str = "") -> None:
    group = groups.setdefault((why, frozenset(words)), {"why": why, "count": 0})
    group.update(count=group["count"] + 1, ts=entry["ts"], text=entry["text"], area=entry.get("area") or "", reply=entry.get("reply") or "",
                 actions=list(actions), then=then)


class VoiceLog:
    def __init__(self, db: Database, events=None):
        self._db = db
        self._events = events

    def add(self, entry: dict) -> None:
        """Never raises: a diagnostics line must not cost the sentence it describes."""
        try:
            kind = "drop" if entry.get("kind") == "drop" else "turn"
            self._db.execute("INSERT INTO voice_log(ts, kind, total_ms, data) VALUES(?,?,?,?)",
                             (entry["ts"], kind, int(entry.get("total_ms") or 0), dumps(entry)))
            keep = MAX_DROPS if kind == "drop" else MAX_TURNS
            self._db.execute(
                "DELETE FROM voice_log WHERE kind = ? AND id NOT IN (SELECT id FROM voice_log WHERE kind = ? ORDER BY id DESC LIMIT ?)",
                (kind, kind, keep),
            )
            if self._events is not None:
                self._events.publish({"type": "voicelog", "entry": entry})
        except Exception:  # noqa: BLE001
            log.warning("voice log entry not stored", exc_info=True)

    def list(self, limit: int = 200, kind: str | None = None) -> list[dict]:
        limit = max(1, min(MAX_TURNS + MAX_DROPS, int(limit)))
        if kind in ("turn", "drop"):
            rows = self._db.all("SELECT data FROM voice_log WHERE kind = ? ORDER BY ts DESC LIMIT ?", (kind, limit))
        else:
            rows = self._db.all("SELECT data FROM voice_log ORDER BY ts DESC LIMIT ?", (limit,))
        return [entry for row in rows if isinstance(entry := loads(row["data"]), dict)]

    def clear(self) -> int:
        return self._db.execute("DELETE FROM voice_log").rowcount

    def prune(self, retention_days: int) -> None:
        self._db.execute("DELETE FROM voice_log WHERE ts < ?", (time.time() - retention_days * 86400,))

    def summary(self) -> dict[str, Any]:
        rows = self._db.all("SELECT total_ms, data FROM voice_log WHERE kind = 'turn' ORDER BY ts DESC LIMIT ?", (MAX_TURNS,))
        totals = sorted(int(r["total_ms"]) for r in rows)
        entries = [loads(r["data"]) or {} for r in rows]
        count = len(totals)
        slowest: dict[str, int] = {}
        for entry in entries:
            if entry.get("total_ms", 0) >= SLOW_MS and entry.get("slowest"):
                slowest[entry["slowest"]] = slowest.get(entry["slowest"], 0) + 1
        stored = self._db.one("SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(data)), 0) AS bytes FROM voice_log") or {}
        return {
            "count": count,
            "median_ms": totals[count // 2] if count else None,
            "p90_ms": totals[min(count - 1, int(count * 0.9))] if count else None,
            "slow": sum(1 for t in totals if t >= SLOW_MS),
            "slow_ms": SLOW_MS,
            "gemini": sum(1 for e in entries if e.get("path") in ("gemini", "search", "offline")),
            "slow_because": slowest,
            "rows": int(stored.get("n") or 0),
            "bytes": int(stored.get("bytes") or 0),
            "max_rows": MAX_TURNS + MAX_DROPS,
            "steps": [{"key": key, "label": label} for key, label in STEPS],
            "paths": PATHS,
        }
