"""Measure JARVIS's Gemini connection test against a loopback server without a Google key."""

import asyncio
import json
import os
import secrets
import tempfile
import time
from unittest.mock import patch

from aiohttp import web
from google import genai
from google.genai import types

from jarvis.config import Config
from jarvis.house import House


async def measure():
    house = House(Config.from_env())
    arrivals = []
    disconnect = False

    async def model(request):
        nonlocal disconnect
        arrivals.append(time.monotonic())
        if disconnect:
            disconnect = False
            request.transport.abort()
            return web.Response()
        return web.json_response({"candidates": [{
            "content": {"role": "model", "parts": [{"text": "bereit"}]}, "finishReason": "STOP"
        }]})

    app = web.Application()
    app.router.add_post("/{tail:.*}", model)
    runner = web.AppRunner(app)
    client = None
    try:
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        client = genai.Client(api_key="local-placeholder", http_options=types.HttpOptions(
            base_url=f"http://127.0.0.1:{port}", timeout=25000,
            client_args={"trust_env": False}, async_client_args={"trust_env": False},
            aiohttp_client=house.brain._http_session(),
        ))
        house.brain._genai = lambda: client
        for case in ("first", "second", "disconnect"):
            arrivals.clear()
            disconnect = case == "disconnect"
            result = await house.brain.test()
            print(json.dumps({"case": case, "reported_ms": result["ms"], "requests": len(arrivals),
                              "first_to_last_request_ms": round((arrivals[-1] - arrivals[0]) * 1000)}))
    finally:
        if client:
            await client.aio.aclose()
            client.close()
        await house.brain.close()
        await runner.cleanup()
        house.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {
        "JARVIS_DATA_DIR": data, "JARVIS_SECRET_KEY": secrets.token_hex(32)
    }):
        asyncio.run(measure())
