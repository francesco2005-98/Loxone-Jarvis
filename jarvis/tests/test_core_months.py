"""What months of operation bring: power cuts, full disks, a second start, certificates that run out."""

import asyncio
import contextlib
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from jarvis import db as storage
from jarvis.db import SCHEMA, Database, back_up, backup_path, open_database
from jarvis.events import OVERFLOW, EventBus
from jarvis.settings import Settings, SettingsError
from jarvis.timers import TimerService

ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def running(data: Path, **extra):
    port = extra.pop("port", None) or free_port()
    env = {**os.environ, "JARVIS_SECRET_KEY": "test-secret-key-0123456789abcdef", "JARVIS_DATA_DIR": str(data), "HF_HUB_OFFLINE": "1",
           "JARVIS_MODELS_DIR": str(data / "none"), "JARVIS_PIPER_URL": "http://127.0.0.1:9", "JARVIS_HTTP_PORT": str(port),
           "JARVIS_HTTPS_PORT": "0", "JARVIS_DEVICE_PORT": str(free_port()), **extra}
    process = subprocess.Popen([sys.executable, "-m", "jarvis"], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    process.port = port
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()


def wait_up(process) -> None:
    for _ in range(300):
        with contextlib.suppress(OSError):
            if urllib.request.urlopen(f"http://127.0.0.1:{process.port}/health", timeout=2).status == 200:
                return
        assert process.poll() is None, process.communicate()[0][-2000:]
        time.sleep(0.1)
    raise AssertionError("does not start")


def test_sigterm_ends_the_house_properly_and_a_second_start_stays_out(tmp_path):
    with running(tmp_path / "data") as first:
        wait_up(first)
        with running(tmp_path / "data", port=first.port) as second:
            said = second.communicate(timeout=30)[0]
            assert second.returncode == 1 and "Läuft Jarvis schon?" in said and "Traceback" not in said
        first.send_signal(signal.SIGTERM)
        output = first.communicate(timeout=20)[0]
        # Before, uvicorn raised the signal again and the process was gone before House.stop().
        assert first.returncode == 0 and "Jarvis ist beendet" in output, output[-2000:]
        assert not (tmp_path / "data" / "jarvis.sqlite3-wal").exists()


def test_one_jarvis_per_data_volume(tmp_path):
    from jarvis.main import _claim

    first = _claim(tmp_path)
    with pytest.raises(SystemExit, match="anderer Jarvis"):
        _claim(tmp_path, patience=0)
    first.close()
    _claim(tmp_path, patience=0).close()


@pytest.mark.parametrize("name, value", [("JARVIS_HTTP_PORT", "abc"), ("JARVIS_TRUSTED_NETWORKS", "10.0.0.0/99")])
def test_a_wrong_variable_is_named_without_a_stack_trace(tmp_path, name, value):
    with running(tmp_path / "data", **{name: value}) as process:
        said = process.communicate(timeout=30)[0]
        assert process.returncode == 1 and "Umgebungsvariable" in said and "Traceback" not in said


# ------------------------------------------------------------------ database
def filled(path: Path) -> None:
    db = Database(path)
    db.execute("INSERT INTO list_items(list, text, added_at) VALUES('Einkaufsliste', 'Milch', 1)")
    db.execute("INSERT INTO sessions(token_hash, created_at, expires_at, ip) VALUES('t', 1, 9e9, '')")
    db.close()


def test_a_damaged_database_is_replaced_by_the_daily_copy(tmp_path):
    path = tmp_path / "jarvis.sqlite3"
    filled(path)
    back_up(path)
    path.write_bytes(b"kaputt" * 2000)
    db = open_database(path)
    assert [r["text"] for r in db.all("SELECT text FROM list_items")] == ["Milch"]
    assert db.all("SELECT * FROM sessions") == []
    db.close()
    assert len(list(tmp_path.glob("jarvis.sqlite3.defekt-*"))) == 1  # Nothing is thrown away.


def test_a_damaged_database_without_a_copy_says_what_to_do(tmp_path):
    path = tmp_path / "jarvis.sqlite3"
    path.write_bytes(b"kaputt" * 2000)
    with pytest.raises(SystemExit, match="keine brauchbare Sicherung"):
        open_database(path)
    assert path.read_bytes().startswith(b"kaputt")


def test_a_damaged_database_never_replaces_a_good_copy(tmp_path):
    path = tmp_path / "jarvis.sqlite3"
    filled(path)
    back_up(path)
    before = backup_path(path).read_bytes()
    path.write_bytes(b"kaputt" * 2000)
    with pytest.raises(sqlite3.DatabaseError):
        back_up(path)
    assert backup_path(path).read_bytes() == before
    assert not list(tmp_path.glob("*.neu"))


def test_a_volume_that_cannot_be_written_is_explained(tmp_path):
    (tmp_path / "data").write_text("a file where the directory should be")
    with pytest.raises(SystemExit, match="beschreibbar"):
        open_database(tmp_path / "data" / "jarvis.sqlite3")


@pytest.mark.parametrize("version", range(len(SCHEMA)))
def test_every_earlier_database_is_taken_over(tmp_path, version):
    path = tmp_path / "jarvis.sqlite3"
    old = sqlite3.connect(path)
    for number, script in enumerate(SCHEMA[:version], start=1):
        old.executescript(f"BEGIN;{script}PRAGMA user_version={number};COMMIT;")
    if version:
        old.execute("INSERT INTO bereiche(id, name) VALUES('a', 'Küche')")
        old.execute("INSERT INTO timers(id, kind, due_at, created_at) VALUES('t', 'timer', 9e9, 1)")
        old.commit()
    old.close()
    db = open_database(path)
    assert db.one("PRAGMA user_version")["user_version"] == len(SCHEMA)
    if version:
        assert db.one("SELECT name FROM bereiche")["name"] == "Küche"
        assert db.one("SELECT id FROM timers")["id"] == "t"
    db.close()


def test_a_failed_batch_reports_the_real_reason(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    db._conn.execute("PRAGMA max_page_count = 1")  # The database behaves as on a full disk.
    with pytest.raises(sqlite3.OperationalError, match="full"):
        db.executemany("INSERT INTO events(ts, kind, title, detail) VALUES(1, 'x', 'y', ?)", [("z" * 5000,)] * 50)
    db.close()


def test_a_lost_salt_is_not_blamed_on_the_secret_key(tmp_path):
    from jarvis.crypto import SecretStore

    db = Database(tmp_path / "t.sqlite3")
    SecretStore(db, "test-secret-key-0123456789abcdef", tmp_path).set("gemini.api_key", "abc")
    for damage in (lambda f: f.write_bytes(b""), lambda f: f.unlink()):
        damage(tmp_path / "secret.salt")
        with pytest.raises(SystemExit, match="secret.salt"):
            SecretStore(db, "test-secret-key-0123456789abcdef", tmp_path)
    db.close()


# -------------------------------------------------------------------- events
class FullDisk:
    def execute(self, *_):
        raise sqlite3.OperationalError("database or disk is full")


def test_a_full_disk_does_not_break_the_command_that_is_logged():
    async def scene():
        bus = EventBus(FullDisk())
        queue = bus.subscribe()
        bus.log("voice", "Licht an")
        return queue.get_nowait()

    assert asyncio.run(scene())["event"]["title"] == "Licht an"


def test_a_browser_that_does_not_read_is_told_to_start_over(tmp_path):
    async def scene():
        bus = EventBus(Database(tmp_path / "t.sqlite3"))
        queue = bus.subscribe()
        for number in range(2000):
            bus.publish({"n": number})
        assert queue.qsize() == 1 and queue.get_nowait() is OVERFLOW
        assert not bus._subscribers

    asyncio.run(scene())


# -------------------------------------------------------------------- timers
def timer_row(db, **extra):
    row = {"id": "t1", "kind": "timer", "label": "Nudeln", "text": "", "due_at": time.time() - 1, "bereich_id": None, "lang": "de",
           "origin": "", "created_at": 1.0, **extra}
    db.execute(f"INSERT INTO timers({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))


@pytest.mark.parametrize("stage", ["waits for the Miniserver", "speaks"])
def test_a_timer_due_during_the_shutdown_rings_after_the_restart(house, stage, monkeypatch):
    async def scene():
        reached = asyncio.Event()

        async def hangs(*_, **__):
            reached.set()
            await asyncio.Event().wait()

        async def ready(*_):
            return True

        monkeypatch.setattr(house, "miniserver_ready", hangs if stage.startswith("waits") else ready)
        monkeypatch.setattr(house, "tell", hangs)
        timer_row(house.db)
        house.timers.start(house._timer_due, house._timer_missed)
        await asyncio.wait_for(reached.wait(), 3)
        assert house.timers.list() == []
        await house.timers.stop()

    asyncio.run(scene())
    assert [t["label"] for t in house.timers.list()] == ["Nudeln"]


def test_a_timer_rings_once_even_when_it_cannot_be_deleted(tmp_path, monkeypatch):
    async def scene():
        db = Database(tmp_path / "t.sqlite3")
        timer_row(db)
        service = TimerService(db, Settings(db))
        rang, real, full = [], db.execute, True

        def execute(sql, params=()):
            if full and sql.startswith("DELETE"):
                raise sqlite3.OperationalError("database or disk is full")
            return real(sql, params)

        async def fire(timer):
            rang.append(timer["id"])

        monkeypatch.setattr(db, "execute", execute)
        monkeypatch.setattr(db, "executemany", lambda sql, rows: [execute(sql, row) for row in rows])
        service._fire = fire
        service._ring_due()
        service._ring_due()
        await asyncio.sleep(0.05)
        assert rang == ["t1"]
        full = False
        service._ring_due()
        assert service.list() == [] and not service._rung
        db.close()

    asyncio.run(scene())


def test_times_across_the_change_of_the_clocks(tmp_path):
    db = Database(tmp_path / "t.sqlite3")
    service = TimerService(db, Settings(db))
    spring = service.parse_at("2027-03-28T07:00") - service.parse_at("2027-03-27T07:00")
    autumn = service.parse_at("2027-10-31T07:00") - service.parse_at("2027-10-30T07:00")
    assert (spring, autumn) == (23 * 3600, 25 * 3600)
    db.close()


# ------------------------------------------------------------------ the rest
def test_stop_reaches_the_database_whatever_fails_before(house, monkeypatch):
    async def scene():
        async def broken():
            raise RuntimeError("no answer")

        async def endless():
            await asyncio.Event().wait()

        monkeypatch.setattr("jarvis.house.STOP_S", 0.2)
        monkeypatch.setattr(house.mics, "stop", broken)
        monkeypatch.setattr(house.agenda, "stop", endless)
        await house.stop()

    asyncio.run(scene())
    with pytest.raises(sqlite3.ProgrammingError):
        house.db.one("SELECT 1")


def test_the_certificate_is_renewed_while_jarvis_runs(tmp_path, monkeypatch):
    from jarvis import tls

    certs = tls.Certificates(tmp_path / "tls")
    certs.ensure()
    told = []
    certs.on_change(lambda: told.append(1))
    assert certs.renew() is False
    monkeypatch.setattr(certs, "_leaf_outdated", lambda ca: True)
    before = certs.cert.read_bytes()
    assert certs.renew() is True and told == [1] and certs.cert.read_bytes() != before


@pytest.mark.parametrize("name", ["cert", "key", "ca_cert", "ca_key"])
def test_half_written_certificates_are_made_again(tmp_path, name):
    import ssl

    from jarvis import tls

    certs = tls.Certificates(tmp_path / "tls")
    certs.ensure()
    getattr(certs, name).write_bytes(b"")
    cert, key = tls.Certificates(tmp_path / "tls").ensure()
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert, key)


def test_settings_are_stored_completely_or_not_at_all(house):
    with pytest.raises(SettingsError):
        house.settings.update({"house.notes": "neu", "voice.speed": float("inf")})
    assert house.settings.get("house.notes") != "neu"

    def broken(_):
        raise RuntimeError("listener")

    house.settings.on_change(broken)
    house.settings.update({"house.notes": "neu"})
    assert house.settings.get("house.notes") == "neu"


def test_the_login_limit_counts_attempts_that_are_still_being_checked(house):
    """Twenty guesses at once used to be all checked, because each was only counted after the slow comparison."""
    import httpx

    from jarvis.main import create_app

    house.auth.set_password("langes-passwort")
    checked, real = [], house.auth.check_password
    house.auth.check_password = lambda word: checked.append(word) or real(word)

    async def scene():
        transport = httpx.ASGITransport(app=create_app(house), client=("127.0.0.1", 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://test", headers={"X-Jarvis": "1"}) as client:
            return await asyncio.gather(*(client.post("/api/login", json={"password": f"falsch{i}"}) for i in range(20)))

    codes = [r.status_code for r in asyncio.run(scene())]
    assert len(checked) == 5 and codes.count(429) == 15


def test_a_huge_request_is_refused(house):
    from starlette.testclient import TestClient

    from jarvis.main import create_app

    with TestClient(create_app(house), client=("127.0.0.1", 1), headers={"X-Jarvis": "1"}) as client:
        answer = client.post("/api/login", content=b"x" * (2 << 20))
        assert answer.status_code == 413 and "zu groß" in answer.json()["detail"]
