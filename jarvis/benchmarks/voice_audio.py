"""Measure local light commands with Kroko and Piper and simulated Loxone endpoints."""

import argparse
import asyncio
import ctypes
import errno
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
import time
from unittest.mock import patch


def offline():
    """Disallow IP sockets before loading native models. Keep asyncio's Unix socket pair."""
    class Compare(ctypes.Structure):
        _fields_ = [("arg", ctypes.c_uint), ("op", ctypes.c_uint),
                    ("value", ctypes.c_uint64), ("mask", ctypes.c_uint64)]

    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add_array.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(Compare)
    ]
    lib.seccomp_load.argtypes = lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError("Cannot initialize the offline filter")
    try:
        call = lib.seccomp_syscall_resolve_name(b"socket")
        for family in (socket.AF_INET, socket.AF_INET6):
            condition = Compare(0, 4, family, 0)  # SCMP_CMP_EQ
            if lib.seccomp_rule_add_array(ctx, 0x50000 | errno.EPERM, call, 1, ctypes.byref(condition)):
                raise RuntimeError("Cannot block IP sockets")
        if lib.seccomp_load(ctx):
            raise RuntimeError("Cannot activate the offline filter")
    finally:
        lib.seccomp_release(ctx)


async def measure(model):
    import numpy as np
    import onnxruntime as ort
    from piper.voice import ESPEAK_DATA_DIR, PiperConfig, PiperVoice
    from scipy.signal import resample_poly

    from jarvis.audio import wav
    from jarvis.audio.audioserver import Announcement
    from jarvis.brain.phrases import fill
    from jarvis.brain.quick import format_receipt
    from jarvis.config import Config
    from jarvis.house import House
    from jarvis.loxone.protocol import Reply
    from jarvis.loxone.structure import parse
    from jarvis.voice.vad import FRAME_BYTES
    from tests.test_room_mics import board, record_events

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    voice = PiperVoice(
        config=PiperConfig.from_dict(json.loads(Path(str(model) + ".json").read_text())),
        session=ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"]),
        espeak_data_dir=Path(ESPEAK_DATA_DIR),
    )

    def synth(text):
        return np.concatenate([chunk.audio_int16_array for chunk in voice.synthesize(text)])

    house = House(Config.from_env())
    observations = {}
    last_word = 0.0

    async def announce(targets, data):
        start = time.monotonic()
        pcm = wav.decode(data)
        amplitude = abs(pcm.samples.astype(float))
        audible = np.flatnonzero(amplitude > .01 * amplitude.max())
        observations["file_ms"] = round((start - last_word) * 1000)
        if audible.size:
            observations["word_ms"] = round((start - last_word + audible[0] / pcm.rate) * 1000)
        result = Announcement("sample", {1})
        result.began.set()
        result.finished.set()
        return result

    async def send(uuid, command):
        observations["writes"].append({"device": uuid, "command": command,
                                       "ms": round((time.monotonic() - last_word) * 1000)})
        return Reply("ok", "1", 200)

    async def tts(payload):
        samples = await asyncio.to_thread(synth, payload["text"])
        return wav.encode(wav.Pcm(samples, voice.config.sample_rate))

    async def warm(zone):
        pass

    async def player(zone):
        return 1, None

    try:
        house.stt.preload("kroko")
        server = house.miniserver
        server.structure = parse({"rooms": {"r": {"name": "Wohnzimmer"}}, "controls": {
            "light": {"uuidAction": "light", "type": "Dimmer", "name": "Deckenlicht", "room": "r"},
            "zone": {"uuidAction": "zone", "type": "AudioZoneV2", "name": "Audio", "room": "r",
                     "details": {"playerid": 1}},
        }})
        house.catalog.sync(server.structure)
        light = house.catalog.by_uuid("light")
        house.catalog.update(light.short_id, allowed=True)
        area = house.areas.create("Test")
        area = house.areas.update(area.id, rooms=["Wohnzimmer"], zone_uuid="zone", main_light=light.short_id)
        mic = board(house, area.id)
        record_events(house)
        house.piper._post = tts
        house.audioserver.warm = warm
        house.audioserver.player_for = player
        house.audioserver.announce = announce
        server.command = send
        recordings = {}
        for command, word in (("on", "an"), ("off", "aus")):
            speech = resample_poly(synth(f"Mach das Licht im Wohnzimmer {word}.").astype(float),
                                   16000, voice.config.sample_rate)
            active = np.flatnonzero(abs(speech) > np.max(abs(speech)) * .01)
            recordings[command] = np.pad(speech[:active[-1]+1], (3200, 0)).clip(-32768, 32767).astype("<i2").tobytes()

        for i in range(10):
            if i == 2:
                for template in house.phrases.variants("switch_ack", "de"):
                    await house.piper.synthesize(format_receipt(fill(template, anrede="Sir"), ["im Wohnzimmer"]), "de")
            if i == 6:
                house.settings.update({"announce.silence_ms": 100})
                normal_render = house.speech.render

                async def trimmed(text, lang, lead_ms=None):
                    pcm = await normal_render(text, lang, lead_ms)
                    lead = int(.100 * pcm.rate)
                    active = np.flatnonzero(abs(pcm.samples[lead:].astype(float)) >= 12)
                    if active.size:
                        remove = max(0, int(active[0]) - round(.040 * pcm.rate))
                        return wav.Pcm(np.concatenate((pcm.samples[:lead], pcm.samples[lead+remove:])), pcm.rate)
                    return pcm

                house.speech.render = trimmed

            command = ("on", "off")[i % 2]
            pcm = recordings[command]
            observations = {"trial": i + 1, "expected": command, "prewarmed": i >= 2, "short_lead_trial": i >= 6,
                            "writes": []}
            await asyncio.sleep(.8)
            coordinator = house.coordinator
            if await coordinator.on_start(mic, "conv", "jarvis") != 0:
                raise RuntimeError("Test microphone was not accepted")
            start = time.monotonic()
            last_word = start + len(pcm) / 32000
            padded = pcm + bytes(64000)
            for offset in range(0, len(padded), FRAME_BYTES):
                await asyncio.sleep(max(0, start + (offset + FRAME_BYTES) / 32000 - time.monotonic()))
                coordinator.on_audio(mic, padded[offset:offset+FRAME_BYTES])
                run = coordinator.runs.get(mic.id)
                if run is None or run.state == "done":
                    break
            observations["vad_ms"] = round((time.monotonic() - last_word) * 1000)
            for _ in range(200):
                if "file_ms" in observations:
                    break
                await asyncio.sleep(.02)
            print(json.dumps(observations), flush=True)
            if "file_ms" not in observations:
                raise RuntimeError("No announcement received before timeout")
            await asyncio.sleep(.5)
    finally:
        await house.brain.close()
        house.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice", required=True, type=Path, help="Local German Piper .onnx with adjacent .onnx.json")
    parser.add_argument("--models-dir", required=True, type=Path, help="Directory containing the kroko model folder")
    args = parser.parse_args()
    offline()
    with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {
        "JARVIS_DATA_DIR": data, "JARVIS_SECRET_KEY": secrets.token_hex(32),
        "JARVIS_MODELS_DIR": str(args.models_dir.resolve()),
    }):
        asyncio.run(measure(args.voice))
