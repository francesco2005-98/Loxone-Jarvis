"""A board that vanishes, a failing callback, a noisy kitchen: the microphones must keep listening."""

import asyncio
import time
from types import SimpleNamespace

import numpy as np
import pytest

from jarvis.voice import coordinator as coordinator_module
from jarvis.voice import mics as mics_module
from jarvis.voice.arbitration import Phase
from jarvis.voice.correct import _KEEP, _fold
from jarvis.voice.live import LiveSession
from jarvis.voice.stt import Transcript
from jarvis.voice.vad import Endpointer, VadConfig
from tests.test_room_mics import board, record_events, tone


def test_a_board_that_stops_sending_frees_its_area(house, monkeypatch):
    monkeypatch.setattr(coordinator_module, "STALL_S", 0.15)
    area = house.areas.create("Wohnen")
    first, second = board(house, area.id, "m1"), board(house, area.id, "m2")
    events = record_events(house)
    coordinator = house.coordinator

    async def go():
        assert await coordinator.on_start(first, "c", "jarvis") == 0
        await asyncio.sleep(0.4)  # not one byte of audio
        assert coordinator.session(area.id).phase == Phase.IDLE and "RUN_END" in events
        assert await coordinator.on_start(second, "c", "jarvis") == 0

    asyncio.run(go())


def test_audio_that_keeps_coming_is_not_cut_off(house, monkeypatch):
    monkeypatch.setattr(coordinator_module, "STALL_S", 0.15)
    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    record_events(house)

    async def go():
        await house.coordinator.on_start(mic, "c", "jarvis")
        for _ in range(10):
            house.coordinator.on_audio(mic, tone(0.05, 30))
            await asyncio.sleep(0.05)
        assert house.coordinator.session(area.id).phase == Phase.LISTENING

    asyncio.run(go())


def test_the_same_board_can_start_again(house):
    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    record_events(house)

    async def go():
        assert await house.coordinator.on_start(mic, "c", "jarvis") == 0
        old = house.coordinator.runs[mic.id]
        assert await house.coordinator.on_start(mic, "c", "jarvis") == 0
        assert house.coordinator.runs[mic.id] is not old and old.state == "done"

    asyncio.run(go())


def _paired(house, monkeypatch, client):
    """Connect one stored board with a fake API client; returns the reconnect callbacks."""
    import aioesphomeapi

    calls = {"dialled": 0, "seen": 0}

    class Logic:
        def __init__(self, *, client, on_connect, on_disconnect, name):
            calls.update(on_connect=on_connect, on_disconnect=on_disconnect)

        async def start(self):
            calls["dialled"] += 1

        async def stop(self):
            pass

        def notify_device_seen(self):
            calls["seen"] += 1

    monkeypatch.setattr(aioesphomeapi, "APIClient", lambda *a, **k: client)
    monkeypatch.setattr(aioesphomeapi, "ReconnectLogic", Logic)
    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    mic.host, mic.connected = "192.168.1.20", False
    house.secrets.set(mics_module.KEY_PREFIX + mic.id, "key")
    return mic, calls


class Client:
    def __init__(self):
        self.pings = 0

    async def device_info_and_list_entities(self):
        raise TimeoutError("no answer")

    async def disconnect(self, force=False):
        pass

    def send_keepalive_now(self):
        self.pings += 1


def test_a_failed_setup_is_dialled_again(house, monkeypatch):
    mic, calls = _paired(house, monkeypatch, Client())

    async def go():
        await house.mics._connect(mic)
        await calls["on_connect"]()
        await asyncio.sleep(0.05)

    asyncio.run(go())
    assert calls["dialled"] == 2


def test_an_error_while_disconnecting_does_not_reach_the_reconnect_logic(house, monkeypatch):
    mic, calls = _paired(house, monkeypatch, Client())

    async def broken(mic):
        raise OSError("disk full")

    async def go():
        await house.mics._connect(mic)
        house.coordinator.drop_mic = broken
        await calls["on_disconnect"](False)

    asyncio.run(go())


def test_hello_wakes_a_waiting_link_and_never_moves_a_live_one(house, monkeypatch):
    client = Client()
    mic, calls = _paired(house, monkeypatch, client)

    async def go():
        await house.mics._connect(mic)
        assert await house.mics.hello(mic.name, mic.host, None)
        assert calls["seen"] == 1
        mic.connected = True
        await house.mics.hello(mic.name, "192.168.1.99", None)
        assert mic.host == "192.168.1.20" and client.pings == 1

    asyncio.run(go())


def test_listen_is_repeated_when_no_stream_opens(house, monkeypatch):
    monkeypatch.setattr(mics_module, "LISTEN_CHECK_S", 0.05)
    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    mic.services = {"listen": object()}
    asked = []

    async def execute_service(service, data):
        asked.append(time.monotonic())

    mic.client.execute_service = execute_service

    async def go():
        await house.mics.listen(mic)
        await asyncio.sleep(0.15)
        assert len(asked) == 2
        await house.mics.listen(mic)
        mic.starts += 1
        await asyncio.sleep(0.15)
        assert len(asked) == 3

    asyncio.run(go())


def _pink(seconds, dbfs, seed):
    rng = np.random.default_rng(seed)
    n = int(16000 * seconds)
    spectrum = np.fft.rfft(rng.standard_normal(n))
    freq = np.maximum(np.fft.rfftfreq(n, 1 / 16000), 40)
    noise = np.fft.irfft(spectrum / np.sqrt(freq), n)
    return noise / np.sqrt(np.mean(noise**2)) * 32768 * 10 ** (dbfs / 20)


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("noise_db", [-55, -50])
def test_a_running_hood_does_not_hide_the_end_of_the_sentence(seed, noise_db):
    n = 16000 * 10
    signal = _pink(10, noise_db, seed)
    t = np.arange(16000 * 2) / 16000
    # Two seconds of syllables, starting at once.
    signal[: t.size] += np.sin(2 * np.pi * 180 * t) * (0.55 + 0.45 * np.sin(2 * np.pi * 4 * t)) * 32768 * 10 ** (-27 / 20)
    pcm = np.clip(signal[:n], -32768, 32767).astype("<i2").tobytes()
    ep = Endpointer(VadConfig())
    assert ep.feed(pcm) == "end"
    assert ep._elapsed_ms < 4000, "about a second after the last word, not at the limit"


def test_order_words_are_never_turned_into_rooms():
    assert {_fold(w) for w in ("heller", "alle", "ganz", "wärmer", "Wetter")} <= _KEEP


def _live(house):
    sent = []

    async def send(message):
        sent.append(message)

    return LiveSession(house, send), sent


def test_a_cough_during_recognition_does_not_replace_the_command(house):
    session, _ = _live(house)
    handled = []

    async def transcribe(pcm):
        await asyncio.sleep(0.2)
        return Transcript("Jarvis, Licht an" if len(pcm) > 30000 else "", "de", 0.0, 0.0)

    async def handle(text, *args, **kwargs):
        handled.append(text)

    session._transcribe, session._handle = transcribe, handle

    async def go():
        worker = asyncio.create_task(session.run())
        session.queue.put_nowait((b"\1\0" * 20000, (1, 0)))
        await asyncio.sleep(0.05)
        session.queue.put_nowait((b"\1\0" * 4000, (2, 0)))
        await asyncio.sleep(0.7)
        worker.cancel()

    house.wake_detector = SimpleNamespace(available=False)
    asyncio.run(go())
    assert handled == ["Licht an"]


def test_the_live_window_closes_by_itself(house):
    session, sent = _live(house)

    async def go():
        session.phase, session.until = "listening", time.monotonic() + 0.1
        worker = asyncio.create_task(session.run())
        await asyncio.sleep(0.6)
        worker.cancel()

    asyncio.run(go())
    assert session.phase == "idle" and sent[-1] == {"type": "state", "phase": "idle"}
