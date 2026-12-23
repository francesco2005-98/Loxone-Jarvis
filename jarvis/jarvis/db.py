"""SQLite storage. One file on the data volume, accessed under a lock."""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

SCHEMA = [
    # version 1
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE secrets (
        key TEXT PRIMARY KEY,
        nonce BLOB NOT NULL,
        ciphertext BLOB NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        ip TEXT
    );
    CREATE TABLE bereiche (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        zone_uuid TEXT,
        main_light TEXT,
        rooms TEXT NOT NULL DEFAULT '[]',
        sort INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE mics (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        mac TEXT NOT NULL UNIQUE,
        host TEXT,
        bereich_id TEXT,
        firmware TEXT,
        last_seen REAL,
        created_at REAL NOT NULL
    );
    CREATE TABLE controls (
        uuid TEXT PRIMARY KEY,
        short_id TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        type TEXT NOT NULL,
        room TEXT,
        category TEXT,
        parent TEXT,
        allowed INTEGER NOT NULL DEFAULT 0,
        critical INTEGER NOT NULL DEFAULT 0,
        aliases TEXT NOT NULL DEFAULT '[]',
        present INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE people (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        anrede TEXT NOT NULL DEFAULT 'name',
        notes TEXT NOT NULL DEFAULT '',
        embedding BLOB,
        created_at REAL NOT NULL
    );
    CREATE TABLE timers (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL DEFAULT '',
        due_at REAL NOT NULL,
        bereich_id TEXT,
        lang TEXT NOT NULL DEFAULT 'de',
        created_at REAL NOT NULL
    );
    CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX events_ts ON events(ts);
    CREATE TABLE usage (
        month TEXT PRIMARY KEY,
        requests INTEGER NOT NULL DEFAULT 0,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        search_queries INTEGER NOT NULL DEFAULT 0
    );
    """,
    # version 2: timers set from the Live page ring on that browser
    """
    ALTER TABLE timers ADD COLUMN origin TEXT NOT NULL DEFAULT '';
    """,
    # version 3: direct or indirect light, set by hand where the name does not tell
    """
    ALTER TABLE controls ADD COLUMN light_kind TEXT NOT NULL DEFAULT 'auto';
    """,
    """
    CREATE TABLE scene_names(
        area TEXT NOT NULL, name TEXT NOT NULL, uuid TEXT NOT NULL, scene TEXT NOT NULL,
        PRIMARY KEY(area, name)
    );
    CREATE TABLE rain_notices(sensor TEXT, area TEXT, PRIMARY KEY(sensor,area));
    """,
    """ALTER TABLE controls ADD COLUMN voice_commands TEXT NOT NULL DEFAULT '{}';""",
    """ALTER TABLE controls ADD COLUMN voice_feedback TEXT NOT NULL DEFAULT '{}';""",
    """CREATE TABLE voice_traces(id TEXT PRIMARY KEY, ts REAL NOT NULL, data TEXT NOT NULL);
       CREATE INDEX voice_traces_time ON voice_traces(ts);""",
    # sentences of the household that stand for a few plain commands
    """CREATE TABLE routines(area TEXT NOT NULL, name TEXT NOT NULL, commands TEXT NOT NULL, PRIMARY KEY(area, name));""",
    # one short line per spoken sentence with where the time went; bounded in voicelog.py
    """CREATE TABLE voice_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL,
                              total_ms INTEGER NOT NULL, data TEXT NOT NULL);
       CREATE INDEX voice_log_time ON voice_log(ts);
       CREATE INDEX voice_log_kind ON voice_log(kind, id);""",
    # standing orders of the household (agenda.py), its lists (notes.py) and what the house reported (history.py)
    """CREATE TABLE rules(id TEXT PRIMARY KEY, area TEXT, title TEXT NOT NULL, spec TEXT NOT NULL, actions TEXT NOT NULL DEFAULT '[]',
                          say TEXT NOT NULL DEFAULT '', once INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
                          origin TEXT NOT NULL DEFAULT '', lang TEXT NOT NULL DEFAULT 'de', created_at REAL NOT NULL, fired_at REAL,
                          holding INTEGER NOT NULL DEFAULT 0);
       CREATE TABLE list_items(id INTEGER PRIMARY KEY AUTOINCREMENT, list TEXT NOT NULL, text TEXT NOT NULL, added_at REAL NOT NULL);
       CREATE INDEX list_items_list ON list_items(list, id);
       CREATE TABLE state_log(uuid TEXT NOT NULL, ts REAL NOT NULL, value TEXT NOT NULL, number REAL);
       CREATE INDEX state_log_uuid ON state_log(uuid, ts);
       CREATE INDEX state_log_time ON state_log(ts);""",
    # 0: imported before push buttons named after a gate or a front door asked first (catalog.py checks it once)
    """ALTER TABLE controls ADD COLUMN access_checked INTEGER NOT NULL DEFAULT 0;""",
]


BROKEN = ("SQLITE_CORRUPT", "SQLITE_NOTADB")


def open_database(path: Path) -> "Database":
    """The database of the house. A damaged file is set aside and replaced by the last daily copy; without one, and
    when the volume cannot be written, Jarvis says what to do instead of ending in a stack trace."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not (healthy(path) and (path.stat().st_size or not backup_path(path).exists())):
            _restore(path)
        return Database(path)
    except (OSError, sqlite3.OperationalError) as exc:
        raise SystemExit(
            f"Die Datenbank {path} lässt sich nicht öffnen oder beschreiben ({exc}). "
            "Das Datenverzeichnis muss dem Benutzer 10001 gehören, beschreibbar sein und freien Platz haben."
        ) from exc


def healthy(path: Path) -> bool:
    try:
        conn = sqlite3.connect(path)
        try:
            return conn.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        if (getattr(exc, "sqlite_errorname", "") or "").startswith(BROKEN):
            return False
        raise


def backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".sicherung")


def _restore(path: Path) -> None:
    copy = backup_path(path)
    if not copy.exists() or not healthy(copy):
        raise SystemExit(
            f"Die Datenbank {path} ist beschädigt und es gibt keine brauchbare Sicherung. "
            "Eine eigene Sicherung des Datenvolumes zurückspielen, oder die Datei umbenennen und Jarvis neu einrichten."
        )
    aside = path.with_name(f"{path.name}.defekt-{time.strftime('%Y%m%d-%H%M%S')}")
    fresh = path.with_name(path.name + ".neu")
    shutil.copyfile(copy, fresh)
    conn = sqlite3.connect(fresh)
    conn.execute("DELETE FROM sessions")  # Someone who was logged out since then stays logged out.
    conn.commit()
    conn.close()
    os.replace(path, aside)
    for tail in ("-wal", "-shm"):  # They belong to the damaged file and would spoil the copy.
        path.with_name(path.name + tail).unlink(missing_ok=True)
    os.replace(fresh, path)
    log.error("Die Datenbank war beschädigt (jetzt %s). Jarvis läuft mit der Sicherung vom %s weiter.",
              aside.name, time.strftime("%d.%m.%Y %H:%M", time.localtime(copy.stat().st_mtime)))


def back_up(path: Path) -> None:
    """The daily copy, over a connection of its own so that nobody waits for it. A damaged state never replaces a good copy."""
    copy = backup_path(path)
    fresh = copy.with_name(copy.name + ".neu")
    fresh.unlink(missing_ok=True)
    source, target = sqlite3.connect(path), sqlite3.connect(fresh)
    try:
        try:
            source.backup(target)
        finally:
            source.close()
            target.close()
        if not healthy(fresh):
            raise sqlite3.DatabaseError("die Sicherung wäre beschädigt")
        os.chmod(fresh, 0o600)
        os.replace(fresh, copy)
    finally:
        fresh.unlink(missing_ok=True)


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        # With WAL the file stays consistent without waiting for the disk after every single row. The default
        # held up the event loop, and with it a spoken command, for each log line.
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA secure_delete=ON")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
            for index, script in enumerate(SCHEMA[version:], start=version + 1):
                self._conn.executescript("BEGIN;" + script + f"PRAGMA user_version={index};COMMIT;")

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, tuple(params))

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.executemany(sql, [tuple(r) for r in rows])
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:  # On a full disk SQLite has rolled back itself, and a second try hid the reason.
                    self._conn.execute("ROLLBACK")
                raise

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def loads(value: str | None, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except ValueError:
        return default
