import asyncio
import time
from types import SimpleNamespace

import numpy as np
import pytest

from jarvis.audio.wav import decode
from jarvis.loxone.feedback import DeviceFeedback
from jarvis.voice.sample import DiagnosticSample
from jarvis.voice.timing import VoiceTrace, voice_trace
from jarvis.voice.vad import Endpointer, FRAME_BYTES


@pytest.mark.parametrize("kind", ["hum", "fan", "white"])
def test_endpoint_preserves_quiet_final_syllable(kind):
    for seed in range(8):
        t = np.arange(48000) / 16000
        voice = np.sin(2 * np.pi * 220 * t) * (
            6000 * ((t > .5) & (t < 1.15)) + 1700 * ((t > 1.42) & (t < 1.70)))
        noise = np.random.default_rng(seed).normal(size=len(t))
        if kind == "hum":
            noise = np.sin(2 * np.pi * 100 * t + seed)
        elif kind == "fan":
            noise = np.convolve(noise, np.ones(24) / 24, mode="same")
        pcm = (voice + noise * 240 / np.sqrt(np.mean(noise**2))).astype("<i2").tobytes()
        ep = Endpointer()
        end = next((off / 32000 for off in range(0, len(pcm), FRAME_BYTES)
                    if ep.feed(pcm[off:off+FRAME_BYTES]) == "end"), None)
        assert end is not None and 2.34 <= end < 3, (kind, seed, end)


def test_diagnostic_sample_requires_explicit_source_and_is_single_use():
    async def check():
        sample = DiagnosticSample()
        pcm = b"\x01\x00" * 16000
        sample.capture("a", "esp", pcm, None)
        assert sample.audio is None
        sample.arm("a", "esp")
        sample.capture("a", "browser", pcm, None)
        sample.capture("b", "esp", pcm, None)
        assert sample.audio is None
        sample.capture("a", "esp", pcm, None)
        sample.capture("a", "esp", pcm * 2, None)
        assert decode(sample.audio).duration == 1
        sample.expires = time.time() - 1
        assert not sample.status()["available"] and sample.audio is None
    asyncio.run(check())


@pytest.mark.parametrize("kind,action,value,command,key,state", [
    ("CarCharger", "on", None, "charge/on", "charging", 1),
    ("LightControllerV2", "off", None, "changeTo/778", "activeMoods", "[778]"),
    ("LightControllerV2", "scene", "Abend", "changeTo/4", "activeMoods", "[4]"),
    ("Custom", "bound", "starten", "start", "finished", 42),
])
def test_feedback_requires_matching_event_after_send(kind, action, value, command, key, state):
    async def check():
        device = SimpleNamespace(states={key: "x"})
        entry = SimpleNamespace(type=kind, uuid="b", name="Baustein", voice_commands={"starten": "start"},
                                voice_feedback={"starten": {"state": key, "target": 42, "command": "start"}})
        server = SimpleNamespace(on_states=lambda cb: None, state=lambda *args: state, connected=True,
                                 received_at={"x": 1}, structure=SimpleNamespace(controls={"b": device}))
        feedback = DeviceFeedback(server, SimpleNamespace(log=lambda *args: None))
        trace = VoiceTrace("esp", "a", "m")
        token = voice_trace.set(trace)
        try:
            feedback.accepted(entry, action, value, 2, command)
        finally:
            voice_trace.reset(token)
        assert feedback.pending and not trace.stages
        server.received_at["x"] = 3
        feedback.changed({"x"})
        assert not feedback.pending and trace.stages[-1]["stage"] == "feedback"
    asyncio.run(check())


def test_traces_and_configuration_can_be_restored_to_an_isolated_copy(house, tmp_path):
    import json
    import sqlite3
    import shutil
    from jarvis.crypto import SecretStore
    from jarvis.db import Database
    from jarvis.settings import Settings

    trace = house.coordinator.new_trace("esp", "a", "m")
    trace.mark("timeout")
    house.settings.update({"house.notice_areas": "Testbereich"})
    house._trace_stop = asyncio.Event()
    house._trace_stop.set()
    asyncio.run(house._save_traces())
    house.secrets.set("demo.access", "isolated-test-value")
    filename = tmp_path / "restored.sqlite"
    shutil.copyfile(house.config.data_dir / "secret.salt", tmp_path / "secret.salt")
    with sqlite3.connect(house.db.path) as source, sqlite3.connect(filename) as target:
        source.backup(target)
    restored = Database(filename)
    try:
        assert SecretStore(restored, house.config.secret_key, tmp_path).get("demo.access") == "isolated-test-value"
        assert Settings(restored).get("house.notice_areas") == "Testbereich"
        saved = json.loads(restored.one("SELECT data FROM voice_traces WHERE id=?", (trace.id,))["data"])
        assert saved["stages"][0]["stage"] == "timeout"
    finally:
        restored.close()


@pytest.mark.parametrize("kind", ["hum", "fan", "white"])
def test_room_noise_without_voice_times_out(kind):
    for seed in range(8):
        t = np.arange(86400) / 16000
        noise = np.random.default_rng(seed).normal(size=len(t))
        if kind == "hum":
            noise = np.sin(2 * np.pi * 100 * t + seed)
        elif kind == "fan":
            noise = np.convolve(noise, np.ones(24) / 24, mode="same")
        pcm = (noise * 400 / np.std(noise)).astype("<i2").tobytes()
        ep = Endpointer()
        assert ep.feed(pcm) == "timeout" and not ep.speech_started
