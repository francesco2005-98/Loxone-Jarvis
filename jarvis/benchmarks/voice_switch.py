"""Run from jarvis/ with python -m benchmarks.voice_switch. No house connection needed."""

import argparse
import asyncio
import json
import os
import statistics
import tempfile
from unittest.mock import patch

from aiohttp import ClientSession, web

from jarvis.config import Config
from jarvis.house import House
from jarvis.loxone.structure import parse
from jarvis.voice.arbitration import AreaSession
from jarvis.voice.timing import measure_switch, voice_trace


async def measure(idle_seconds):
    house = House(Config.from_env())
    runner = None
    reader = None
    client = ClientSession()
    try:
        server = house.miniserver
        server.structure = parse({
            "rooms": {"room": {"name": "Wohnzimmer"}},
            "controls": {"light": {"uuidAction": "light", "name": "Deckenlicht",
                                   "type": "Dimmer", "room": "room", "states": {"position": "level"}}}
        })
        house.catalog.sync(server.structure)
        light, = house.catalog.entries()
        house.catalog.update(light.short_id, allowed=True)
        area = house.areas.create("Wohnbereich")
        area = house.areas.update(area.id, rooms=["Wohnzimmer"], main_light=light.short_id)
        house.piper.prerender = lambda *_: None
        server.status = "verbunden"
        writes = []

        async def miniserver(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            async for packet in ws:
                writes.append(packet.data)
                await ws.send_str('{"LL":{"Code":"200","value":"1"}}')
            return ws

        app = web.Application()
        app.router.add_get("/ws", miniserver)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        server._ws = await client.ws_connect(f"http://127.0.0.1:{port}/ws")
        reader = asyncio.create_task(server._reader(server._ws))
        session = AreaSession(area.id)
        samples = []
        acknowledgements = []
        for index in range(50):
            if index == 25:
                await asyncio.sleep(idle_seconds)
            on = index % 2 == 0
            text = "Mach das Licht im Wohnzimmer " + ("an" if on else "aus")
            session.woke()
            journal = house.coordinator.new_trace("esp", area.id, "test")
            token = voice_trace.set(journal)
            try:
                with measure_switch() as trace:
                    reply, done = await house.coordinator.handle_text(session, area, text, "de", None)
                assert [s["stage"] for s in journal.stages] == ["target", "ws_write", "ack"]
            finally:
                voice_trace.reset(token)
            assert len(writes) == index + 1 and writes[-1] == "jdev/sps/io/light/" + ("on" if on else "off")
            assert reply and done and trace.writes == trace.acknowledgements == 1
            samples.append(trace.measurements()["dispatch_ms"])
            acknowledgements.append(trace.measurements()["ack_ms"])
            session.wait_for_name(60)
        return {"commands": len(samples), "confirmed_once": len(writes), "under_2_ms": sum(v < 2 for v in samples),
                "first_after_pause_ms": round(samples[25], 3), "max_ack_ms": round(max(acknowledgements), 3),
                "first_ms": round(samples[0], 3), "second_ms": round(samples[1], 3),
                "median_ms": round(statistics.median(samples), 3), "max_ms": round(max(samples), 3)}
    finally:
        await client.close()
        if reader:
            await reader
        if runner:
            await runner.cleanup()
        house.feedback.close()
        house.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle-seconds", type=float, default=1, help="Pause vor dem 26. Befehl")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
        "JARVIS_SECRET_KEY": "disposable-benchmark-key-0123456789", "JARVIS_DATA_DIR": temp, "JARVIS_MODELS_DIR": temp
    }):
        print(json.dumps(asyncio.run(measure(args.idle_seconds)), indent=2))
