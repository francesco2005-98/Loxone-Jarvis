"""What a room hears, and when, while Gemini fails in every way we could think of. No key, no Google: a local server
speaks the same protocol (v1beta, server-sent events, tool calls, errors), the library and Jarvis are the real ones.

python -m benchmarks.gemini_faults [name ...]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field

from aiohttp import web

MAIN, SPARE = "gemini-3.8-flash", "gemini-flash-lite-latest"


# ------------------------------------------------------------------ the far end
def words(text: str, finish: str | None = None) -> dict:
    candidate: dict = {"content": {"role": "model", "parts": [{"text": text}]}}
    if finish:
        candidate["finishReason"] = finish
    return {"candidates": [candidate]}


def end(finish: str = "STOP") -> dict:
    return {"candidates": [{"finishReason": finish}]}


def tool(*calls, finish: str = "STOP", text: str = "") -> dict:
    parts = [{"text": text}] if text else []
    parts += [{"functionCall": {"name": name, "args": args}} for name, args in calls]
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": finish}]}


def error(code: int, status: str, message: str, details: list | None = None):
    return ("error", code, {"error": {"code": code, "status": status, "message": message, "details": details or []}})


def limit(period: str, delay: str | None = None):
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [{"quotaId": f"GenerateRequestsPer{period}PerProjectPerModel-FreeTier", "quotaValue": "20"}]}]
    if delay:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})
    return error(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.", details)


RESET = "reset"
OVERLOADED = error(503, "UNAVAILABLE", "The model is overloaded. Please try again later.")
BROKEN = error(500, "INTERNAL", "An internal error has occurred.")
GOOD = [words("[Antwort] Etwa 384.000 Kilometer. "), words("Licht braucht dafür gut eine Sekunde."), end()]


class FakeGemini:
    """Each request takes the next script of its model: chunks (dict), pauses (float), RESET, or an error."""

    def __init__(self, **scripts):
        self.scripts = {"main": [], "spare": [], **scripts}
        self.requests: list[dict] = []
        self._runner = None

    async def __aenter__(self):
        app = web.Application(client_max_size=2**24)
        app.router.add_route("*", "/{tail:.*}", self._answer)
        self._runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        self.url = f"http://127.0.0.1:{self._runner.addresses[0][1]}"
        return self

    async def __aexit__(self, *_):
        await self._runner.cleanup()

    def bind(self, house) -> None:
        """The client is built by Jarvis himself; only the address is another one."""
        before = os.environ.get("GOOGLE_GEMINI_BASE_URL")
        os.environ["GOOGLE_GEMINI_BASE_URL"] = self.url
        try:
            house.brain._genai()  # Drops an earlier client together with its session, if there was one.
        finally:
            if before is None:
                os.environ.pop("GOOGLE_GEMINI_BASE_URL")
            else:
                os.environ["GOOGLE_GEMINI_BASE_URL"] = before

    async def _answer(self, request):
        if request.method == "GET":
            return web.json_response({"name": f"models/{MAIN}"})
        model, _, method = request.path.rsplit("/", 1)[1].partition(":")
        asked = {"at": time.monotonic(), "model": model, "path": request.path, "query": dict(request.query),
                 "headers": dict(request.headers), "body": await request.json(), "peer": request.transport.get_extra_info("peername")}
        self.requests.append(asked)
        queue = self.scripts["main" if model == MAIN else "spare"]
        script = (queue.pop(0) if len(queue) > 1 else queue[0]) if queue else OVERLOADED
        if callable(script):
            script = script(asked)
        if isinstance(script, tuple):
            return web.json_response(script[2], status=script[1])
        if "stream" not in method:
            whole: dict = {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "STOP"}]}
            for step in script:
                if isinstance(step, (int, float)):
                    await asyncio.sleep(step)
                elif step == RESET:
                    request.transport.abort()
                    return web.Response()
                elif isinstance(step, dict):
                    for candidate in step.get("candidates", []):
                        whole["candidates"][0]["content"]["parts"] += candidate.get("content", {}).get("parts", [])
                        whole["candidates"][0]["finishReason"] = candidate.get("finishReason", "STOP")
            return web.json_response(whole)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        started = False
        for step in script:
            if isinstance(step, (int, float)):
                await asyncio.sleep(step)
                continue
            if not started:
                await response.prepare(request)
                started = True
            if step == RESET:
                request.transport.abort()
                return response
            await response.write(step.encode() if isinstance(step, str) else f"data: {json.dumps(step)}\n\n".encode())
        if not started:
            await response.prepare(request)
        await response.write_eof()
        return response


# ------------------------------------------------------------------ a room
@dataclass
class Heard:
    lines: list[tuple[float, str]] = field(default_factory=list)
    phase: str = ""
    sent: list = field(default_factory=list)
    requests: list[dict] = field(default_factory=list)
    pending: bool = False
    reply_ms: float = 0.0

    asked: float = 0.0  # When the first request arrived, like the lines in seconds after the question.

    @property
    def last(self) -> float:
        """The wait for the last line, from the first request on."""
        return self.lines[-1][0] - self.asked

    @property
    def said(self) -> str:
        return " ".join(line for _, line in self.lines)


SPEAKING_RATE = 15.0  # characters per second


async def in_room(house, area, question: str, fake: FakeGemini, *, sent=None, during=None, history=None,
                  speaking: float = SPEAKING_RATE) -> Heard:
    """One spoken question through the real voice turn; `during(coordinator, mic)` may interfere while it runs."""
    from jarvis.voice.coordinator import Run
    from jarvis.voice.mics import Mic
    from jarvis.voice.stt import Transcript
    from jarvis.voice.vad import Endpointer

    house.secrets.set("gemini.api_key", "local-placeholder")
    fake.bind(house)
    mic = Mic("m1", "jarvis-mic-m1", "Mikrofon", "aa:bb:cc:dd:ee:ff", None, area.id, None, None)
    house.mics.mics[mic.id] = mic
    house.mics.send = lambda *args, **kwargs: None
    house.piper.prerender = lambda *args: None
    heard = Heard(sent=sent if sent is not None else [])
    coordinator = house.coordinator

    async def transcribe(audio, area_id=None):
        return audio, Transcript(question, "de", 0.0, 0.0)

    async def say(sentence, lang, areas, **kwargs):
        heard.lines.append((time.monotonic() - started, sentence))
        await asyncio.sleep(len(sentence) / speaking if speaking else 0)
        return True

    coordinator._transcribe = transcribe
    house.speech.say = say
    house.speech.prepare = lambda *args, **kwargs: None
    session = coordinator.session(area.id)
    session.woke()
    session.history = list(history or [])
    started = time.monotonic()
    other = asyncio.create_task(during(coordinator, mic)) if during else None
    try:
        await coordinator._process(Run(mic, area.id, "command", Endpointer(), gen=coordinator._generation(area.id)), bytes(4000))
    except asyncio.CancelledError:
        pass  # A newer sentence took over.
    if other:
        await other
    heard.reply_ms = (time.monotonic() - started) * 1000
    heard.phase = session.phase.name
    heard.pending = session.pending is not None
    heard.requests = fake.requests
    if fake.requests:
        heard.asked = fake.requests[0]["at"] - started
    return heard


# ------------------------------------------------------------------ the table
MOON = "Wie weit ist der Mond entfernt?"
COSY = "Kannst du bitte dafür sorgen, dass es hier etwas gemütlicher wird"
CHANCELLOR = "Wie heißt eigentlich der aktuelle Bundeskanzler von Österreich?"
LAMP = "Lichtsteuerung Wohnzimmer"


def cases(ids: dict[str, str]) -> dict[str, tuple[str, dict]]:
    lamp = ids[LAMP]
    dim = ("control", {"actions": [{"device": lamp, "action": "dim", "value": "30"}], "reply": "Ich dimme auf 30 Prozent."})
    bare = ("control", {"actions": [{"device": lamp, "action": "dim", "value": "30"}]})
    spare = {"spare": [GOOD]}
    return {
        "gut": (MOON, {"main": [[0.6, *GOOD]]}),
        "ohne Kennwort": (MOON, {"main": [[0.6, words("Etwa 384.000 Kilometer. "), 1.5, words("Licht braucht eine Sekunde."), end()]]}),
        "429 Minute": (MOON, {"main": [limit("Minute", "12s")], **spare}),
        "429 ohne Angabe": (MOON, {"main": [error(429, "RESOURCE_EXHAUSTED", "Resource exhausted")], **spare}),
        "429 überall": (MOON, {"main": [limit("Minute", "12s")], "spare": [limit("Minute", "3s")]}),
        "429 Tag überall": (MOON, {"main": [limit("Day")], "spare": [limit("Day")]}),
        "500 einmal": (MOON, {"main": [BROKEN, GOOD], **spare}),
        "500 immer": (MOON, {"main": [BROKEN], **spare}),
        "500 überall": (MOON, {"main": [BROKEN], "spare": [BROKEN]}),
        "503": (MOON, {"main": [OVERLOADED], **spare}),
        "503 überall": (MOON, {"main": [OVERLOADED], "spare": [OVERLOADED]}),
        "erstes Wort nach 4 s": (MOON, {"main": [[4.0, *GOOD]], **spare}),
        "erstes Wort nie": (MOON, {"main": [[60.0]], **spare}),
        "erstes Wort nie, überall": (MOON, {"main": [[60.0]], "spare": [[60.0]]}),
        "Stillstand vor dem ersten Satz": (MOON, {"main": [[words("[Antwort] Etwa 384"), 60.0]], **spare}),
        "Stillstand nach dem ersten Satz": (MOON, {"main": [[GOOD[0], 60.0]], **spare}),
        "Abbruch vor dem ersten Wort": (MOON, {"main": [[RESET], GOOD], **spare}),
        "Abbruch nach dem ersten Satz": (MOON, {"main": [[GOOD[0], 0.6, RESET]], **spare}),
        "Ende ohne Abschluss": (MOON, {"main": [GOOD[:1]], **spare}),
        "kaputtes JSON": (MOON, {"main": [["data: {\"candidates\": [\n\n"], GOOD], **spare}),
        "Fehler im Strom": (MOON, {"main": [[f"data: {json.dumps(OVERLOADED[2])}\n\n"]], **spare}),
        "leer": (MOON, {"main": [[end()], GOOD], **spare}),
        "leer überall": (MOON, {"main": [[end()]], "spare": [[end()]]}),
        "MAX_TOKENS ohne Wort": (MOON, {"main": [[end("MAX_TOKENS")]], **spare}),
        "MAX_TOKENS mitten im Satz": (MOON, {"main": [[GOOD[0], words("Licht braucht dafür gut", "MAX_TOKENS")]]}),
        "SAFETY vorab": (MOON, {"main": [[{"promptFeedback": {"blockReason": "SAFETY"}}]], **spare}),
        "SAFETY mitten im Satz": (MOON, {"main": [[words("[Antwort] Etwa"), end("SAFETY")]], **spare}),
        "SAFETY nach einem Satz": (MOON, {"main": [[GOOD[0], 0.6, end("SAFETY")]], **spare}),
        "kaputter Werkzeugaufruf": (COSY, {"main": [[end("MALFORMED_FUNCTION_CALL")], [tool(dim)]], **spare}),
        "kaputter Werkzeugaufruf immer": (COSY, {"main": [[end("MALFORMED_FUNCTION_CALL")]], "spare": [[tool(dim)]]}),
        "Schaltung": (COSY, {"main": [[tool(dim)]]}),
        "Schaltung, zweite Runde fällt aus": (COSY, {"main": [[tool(bare, ("lists", {"action": "show"}))], OVERLOADED], "spare": [OVERLOADED]}),
        "Schaltung, zweite Runde hängt": (COSY, {"main": [[tool(bare, ("lists", {"action": "show"}))], [60.0]], "spare": [[60.0]]}),
        "Aufruf wiederholt sich": (COSY, {"main": [[tool(bare, ("lists", {"action": "show"}))]]}),
        "nur Nachsehen, endlos": (COSY, {"main": [[0.5, tool(("lists", {"action": "show"}))]]}),
        "erfundenes Werkzeug": (COSY, {"main": [[tool(("set_mood", {"mood": "cosy"}))], [words("Dafür fehlt mir ein passendes Gerät."), end()]]}),
        "erfundenes Werkzeug immer": (COSY, {"main": [[tool(("set_mood", {"mood": "cosy"}))]]}),
        "unbekanntes Gerät": (COSY, {"main": [[tool(("control", {"actions": [{"device": "L99", "action": "on"}], "reply": "Ich schalte ein."}))],
                                              [words("Dafür ist nichts freigegeben."), end()]]}),
        "unbekanntes Gerät immer": (COSY, {"main": [[tool(("control", {"actions": [{"device": "L99", "action": "on"}], "reply": "Ich schalte ein."}))]]}),
        "Behauptung ohne Werkzeug": (COSY, {"main": [[words("[Antwort] Ich dimme das Licht."), end()]]}),
        "Liste mit Markdown": ("Welche Planeten sind die größten?", {"main": [[words(
            "[Antwort] **Die größten Planeten:**\n\n1. *Jupiter* (Gasriese)\n2. **Saturn**\n"), words("3. Uranus 🪐\n- Quelle: https://example.org/a\n"), end()]]}),
        "falsche Sprache": (MOON, {"main": [[words("[Antwort] The moon is about 384,000 kilometres away. "), end()], [words("Etwa 384.000 Kilometer."), end()]]}),
        "Suche": (CHANCELLOR, {"main": [[0.5, tool(("web_search", {"query": "Bundeskanzler Österreich"}))], [
            2.0, words("Das ist Bruno Beispiel. "), words("Er ist seit dem Frühjahr im Amt."), end()]]}),
        "Suche ohne Umweg": ("Wie wird das Wetter morgen in Linz?", {"main": [lambda asked: [
            0.5, tool(("web_search", {"query": "Wetter Linz"}))] if "functionDeclarations" in json.dumps(asked["body"]) else [
            2.0, words("Morgen wird es sonnig. "), words("Am Abend ziehen Wolken auf."), end()]]}),
        "Suche fällt aus": (CHANCELLOR, {"main": [[0.5, tool(("web_search", {"query": "Bundeskanzler Österreich"}))], BROKEN], "spare": [BROKEN]}),
        "Suche hängt": (CHANCELLOR, {"main": [[0.5, tool(("web_search", {"query": "Bundeskanzler Österreich"}))], [60.0]], "spare": [[60.0]]}),
        "leere Suche": (CHANCELLOR, {"main": [[0.5, tool(("web_search", {"query": "Bundeskanzler Österreich"}))], [end()]], "spare": [[end()]]}),
        "Schlüssel abgelehnt": (MOON, {"main": [error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.")], **spare}),
        "Schlüssel gesperrt": (MOON, {"main": [error(403, "PERMISSION_DENIED", "Your API key was reported as leaked.")], **spare}),
        "Modell weg": (MOON, {"main": [error(404, "NOT_FOUND", "models/x is not found for API version v1beta")], **spare}),
        "Anfrage abgelehnt": (MOON, {"main": [error(400, "INVALID_ARGUMENT", "Request contains an invalid argument.")], **spare}),
    }


async def main(names: list[str]) -> None:
    from .eval_house import build

    logging.disable(logging.CRITICAL)
    house, area, sent = build()
    ids = {entry.name: entry.short_id for entry in house.catalog.entries()}
    table = cases(ids)
    await house.brain.close()
    for name in names or table:
        question, scripts = table[name]
        sent.clear()
        house.brain.quota.reset()
        house.coordinator.sessions.clear()
        async with FakeGemini(**scripts) as fake:
            house.brain._client = None
            result = await in_room(house, area, question, fake, sent=sent)
            await house.brain.close()
        print(f"\n{name}: {len(result.requests)} Anfragen, {len(sent)} geschaltet, danach {result.phase}{', Frage offen' if result.pending else ''}")
        for at, line in result.lines:
            print(f"   {at:5.1f} s  {line}")
        if not result.lines:
            print(f"   STUMM nach {result.reply_ms / 1000:.1f} s")
    house.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*")
    asyncio.run(main(parser.parse_args().names))
