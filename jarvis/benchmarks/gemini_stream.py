"""Measure short and long voice answers against Google with synthetic questions."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import tempfile
import time

from jarvis.brain.tools import Turn
from jarvis.config import Config
from jarvis.house import House
from jarvis.voice.sentence_output import SentenceOutput


async def measure(key, model, directory):
    house = House(Config(secret_key=secrets.token_hex(32), data_dir=directory))
    house.secrets.set("gemini.api_key", key)
    if model:
        house.settings.update({"gemini.model": model})
    area = house.areas.create("Test")
    try:
        for length in (1, 3, 8):
            times = []

            async def accept(sentence):
                times.append(time.monotonic())
                return True

            prompt = (f"Erkläre die Entstehung eines Regenbogens in genau {length} "
                      "vollständigen Sätzen, ohne Recherche.")
            start = time.monotonic()
            async with SentenceOutput(accept, lambda: True) as output:
                reply, _ = await house.brain.answer(Turn(area, "de", prompt, detailed=length > 1), [])
                finished = time.monotonic()
            streamed = output.covers(reply)
            print(json.dumps({
                "model": house.brain.model, "requested_sentences": length, "spoken_segments": len(times),
                "first_segment_ms": round((times[0] - start) * 1000) if times else None,
                "answer_complete_ms": round((finished - start) * 1000),
                "first_before_complete": bool(times and times[0] < finished), "streamed": streamed,
                "reply": reply,
            }, ensure_ascii=False), flush=True)
    finally:
        if house.brain._client:
            await house.brain._client.aio.aclose()
            house.brain._client.close()
        await house.brain.close()
        house.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Gemini model ID, defaults to the JARVIS model")
    args = parser.parse_args()
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        parser.error("GEMINI_API_KEY must be set")
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(measure(key, args.model, Path(directory)))
