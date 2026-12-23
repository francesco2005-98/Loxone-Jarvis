"""Faults that only show after days of running: stuck conversations, blocked timers, late plans, slow groups."""

import asyncio
import time

from jarvis.db import Database
from jarvis.settings import Settings
from jarvis.timers import TimerService
from jarvis.voice.arbitration import Phase
from tests.test_room_mics import board, record_events


def _service(tmp_path):
    db = Database(tmp_path / "t.db")
    return db, TimerService(db, Settings(db))


async def _until(check, seconds=2.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        await asyncio.sleep(0.01)
    return False


def test_a_long_announcement_does_not_hold_up_the_next_timer(tmp_path):
    async def go():
        _, timers = _service(tmp_path)
        fired = []
        release = asyncio.Event()

        async def fire(timer):
            fired.append(timer["label"])
            if timer["label"] == "Eier":
                await release.wait()

        timers.add(kind="timer", due_at=time.time() + 0.05, label="Eier", text="", bereich_id="a", lang="de")
        timers.add(kind="timer", due_at=time.time() + 0.15, label="Nudeln", text="", bereich_id="b", lang="de")
        timers.start(fire)
        try:
            assert await _until(lambda: fired == ["Eier", "Nudeln"])
        finally:
            release.set()
            await timers.stop()
    asyncio.run(go())


def test_a_database_error_does_not_end_all_timers(tmp_path):
    async def go():
        db, timers = _service(tmp_path)
        fired = []
        real, broken = db.all, [2]

        def flaky(sql, params=()):
            if "due_at <=" in sql and broken[0]:
                broken[0] -= 1
                raise RuntimeError("disk I/O error")
            return real(sql, params)

        db.all = flaky
        timers.RETRY_S = 0.02

        async def fire(timer):
            fired.append(timer["label"])

        timers.add(kind="timer", due_at=time.time() + 0.03, label="Tee", text="", bereich_id="a", lang="de")
        timers.start(fire)
        assert await _until(lambda: fired == ["Tee"])
        await timers.stop()
    asyncio.run(go())


def test_a_planned_switch_missed_while_the_server_was_off_is_not_made_up_hours_later(tmp_path):
    async def go():
        db, timers = _service(tmp_path)
        for kind, label in (("action", "Rollos hoch"), ("reminder", "Wäsche"), ("timer", "Tee")):
            timer = timers.add(kind=kind, due_at=time.time() + 60, label=label, text=label, bereich_id="a", lang="de")
            db.execute("UPDATE timers SET due_at = ? WHERE id = ?", (time.time() - 3 * 3600, timer["id"]))
        fired, missed = [], []

        async def fire(timer):
            fired.append((timer["label"], timer.get("late_s", 0) > 3000))

        timers.start(fire, lambda timer: missed.append(timer["label"]))
        assert await _until(lambda: fired and missed)
        await asyncio.sleep(0.05)
        await timers.stop()
        assert fired == [("Wäsche", True)], "a reminder still matters, a switch or an egg timer from hours ago does not"
        assert sorted(missed) == ["Rollos hoch", "Tee"]
    asyncio.run(go())


def test_writes_do_not_wait_for_the_disk(tmp_path):
    db = Database(tmp_path / "t.db")
    assert db.one("PRAGMA synchronous")["synchronous"] == 1
    assert db.one("PRAGMA journal_mode")["journal_mode"] == "wal"


def test_a_question_jarvis_did_not_understand_closes_again_by_itself(house):
    """The room stayed in "Nachfrage" for good, and the voice cache never warmed up again."""
    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    record_events(house)
    house.settings.update({"voice.followup_s": 1})

    async def say(*args, **kwargs):
        return True

    async def listen(_mic):
        return True

    house.speech.say = say
    house.mics.listen = listen

    async def go():
        from jarvis.voice.coordinator import Run
        from jarvis.voice.vad import Endpointer
        for step in ("line", "command"):
            run = Run(mic, area.id, "command", Endpointer(), gen=0)
            if step == "line":
                await house.coordinator._say_line(area, run, "Verzeihung?", "de", "", 1, time.monotonic())
            else:
                await house.coordinator._listen_for_command(area, run)
            assert house.coordinator.session(area.id).phase == Phase.FOLLOWUP
            await asyncio.sleep(1.7)
            assert house.coordinator.session(area.id).phase == Phase.IDLE
            assert house.coordinator.quiet_for() > 0
    asyncio.run(go())


def test_a_whole_group_is_switched_together_and_one_failure_stays_one_failure(dry_house):
    house, area, _sent = dry_house
    running = [0, 0]
    order = []

    async def command(uuid, cmd):
        from jarvis.loxone.protocol import Reply
        order.append(uuid)
        running[0] += 1
        running[1] = max(running)
        await asyncio.sleep(0.05)
        running[0] -= 1
        return Reply("x", "", 500 if uuid == "lc-bad" else 200)

    house.miniserver.command = command

    async def go():
        from jarvis.brain.tools import Turn
        turn = Turn(area=area, lang="de", text="alle lichter im ganzen haus aus")
        lights = [e for e in house.catalog.entries(only_allowed=True) if e.type == "LightControllerV2"]
        started = time.monotonic()
        results = await house.brain.runner.execute_all([(e, "off", None, None) for e in lights + lights[:1]], turn)
        took = time.monotonic() - started
        assert order == [e.uuid for e in lights], "sent in sequence, the repeated order only once"
        assert took < 0.05 * len(lights) and running[1] > 1
        assert [r.get("ok", False) for r in results] == [e.uuid != "lc-bad" for e in lights + lights[:1]]
        assert len(turn.actions) == len(lights) - 1
    asyncio.run(go())
