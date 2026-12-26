"""The boards keep the moment before the wake word was recognised, so that "Jarvis Stehlampe an" keeps its first word."""

import asyncio
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from jarvis.voice import mics as mics_module
from jarvis.voice.vad import FRAME_BYTES, FRAME_MS, Endpointer, VadConfig

from .sim_boards import QUIET, VOICE, Sim
from .test_room_mics import board

HERE = Path(__file__).parent
FIRMWARE = HERE.parents[1] / "firmware"


@pytest.mark.skipif(shutil.which("g++") is None or not FIRMWARE.exists(), reason="needs g++ and the firmware sources")
def test_the_component_hands_over_without_a_gap(tmp_path):
    binary = tmp_path / "pre_roll"
    subprocess.run(["g++", "-std=c++20", "-Wall", "-Werror", "-fsanitize=address,undefined", f"-I{HERE / 'pre_roll'}",
                    f"-I{FIRMWARE / 'components' / 'pre_roll'}", str(HERE / "pre_roll" / "main.cpp"), "-o", str(binary)], check=True)
    # The buffer lives as long as the board does, so it counts as a leak here.
    done = subprocess.run([str(binary)], capture_output=True, text=True, env={"ASAN_OPTIONS": "detect_leaks=0"})
    assert done.returncode == 0, done.stdout + done.stderr


def feed(ep, sound):
    for at in range(0, len(sound), FRAME_BYTES):
        if (result := ep.feed(sound[at : at + FRAME_BYTES])) != "continue":
            return result
    return "continue"


def test_the_end_of_the_name_is_not_a_sentence():
    tail, pause = VOICE[: 200 * 32], QUIET * 12
    assert feed(Endpointer(VadConfig()), tail + pause) == "end"
    ep = Endpointer(VadConfig(before_ms=240))
    assert feed(ep, tail + pause) == "continue" and not ep.speech_started
    assert feed(ep, VOICE * 6 + QUIET * 12) == "end"
    assert ep.last_speech_ms == pytest.approx((len(tail + pause) + len(VOICE) * 6) / 32, abs=3 * FRAME_MS)


@pytest.mark.parametrize("before_ms", [0, 240])
def test_a_fan_from_the_first_moment_is_not_a_voice(before_ms):
    fan = np.random.default_rng(2).normal(0, 900, 16000 * 6).astype("<i2").tobytes()
    ep = Endpointer(VadConfig(before_ms=before_ms))
    assert feed(ep, fan) == "timeout" and not ep.speech_started


@pytest.mark.parametrize("version, before", [("1.0.4", 0), ("1.0.5", 240), ("1.0.12", 240), ("1.1.0", 240), ("2026.10.2", 240),
                                             ("dev", 0), (None, 0)])
def test_only_new_firmware_brings_the_moment_before(house, version, before):
    mic = board(house, house.areas.create("Wohnen").id)
    mic.firmware = version
    assert mic.before_ms == before


@pytest.mark.parametrize("firmware", ["1.0.4", "1.0.5"])
@pytest.mark.parametrize("pause", [0.0, 1.5])
def test_a_whole_sentence_with_either_firmware(house, monkeypatch, firmware, pause):
    sim = Sim(house, monkeypatch, 1, areas=(1,))
    sim.boards[0].firmware = firmware
    area = house.areas.list()[0].id

    async def go():
        await asyncio.sleep(5)
        assert sim.boards[0].mic.firmware == firmware
        sim.say(area, "Licht in der Küche aus", length=2.0, **({"pause": pause} if pause else {}))
        await sim.settle(60)

    sim.run(go)
    assert not sim.failures, sim.failures
    assert [text for _, text in sim.handled] == ["Licht in der Küche aus"]


def updating(house, monkeypatch, comes_back):
    """Three boards; `comes_back` are the ones that restart with the new version."""
    area = house.areas.create("Wohnen").id
    mics = [board(house, area, f"m{i}") for i in range(1, 4)]
    for mic in mics:
        mic.firmware = "1.0.4"
    asked, running = [], []
    monkeypatch.setattr(house, "firmware_info", lambda: {"version": "1.0.5", "ota_md5": "x"})

    async def update(mic_id):
        assert not running, "two boards at once"
        asked.append(mic_id)
        mic = house.mics.mics[mic_id]
        running.append(mic_id)
        mic.connected = False

        async def restart():
            await asyncio.sleep(0.02)
            running.remove(mic_id)
            if mic_id in comes_back:
                mic.firmware, mic.connected = "1.0.5", True

        asyncio.ensure_future(restart())

    monkeypatch.setattr(house.mics, "update_firmware", update)
    monkeypatch.setattr(mics_module, "UPDATE_S", 0.2)
    sleep = asyncio.sleep
    monkeypatch.setattr(mics_module.asyncio, "sleep", lambda s: sleep(min(s, 0.03)))

    async def go():
        count = await house.mics.update_all()
        with pytest.raises(RuntimeError):
            await house.mics.update_all()
        await house.mics._updating
        return count

    return asyncio.run(go()), asked


def test_all_boards_one_after_the_other(house, monkeypatch):
    assert updating(house, monkeypatch, {"m1", "m2", "m3"}) == (3, ["m1", "m2", "m3"])


def test_a_board_that_stays_away_stops_the_rest(house, monkeypatch):
    assert updating(house, monkeypatch, {"m1"}) == (3, ["m1", "m2"])


def test_nothing_to_update(house, monkeypatch):
    monkeypatch.setattr(house, "firmware_info", lambda: {"version": "1.0.5", "ota_md5": "x"})
    board(house, house.areas.create("Wohnen").id).firmware = "1.0.5"
    with pytest.raises(RuntimeError):
        asyncio.run(house.mics.update_all())
