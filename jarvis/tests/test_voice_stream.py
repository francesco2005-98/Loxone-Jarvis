"""Feed actual Gemini SSE frames through the pinned SDK and the two voice entry points."""
import asyncio
import json

import pytest
from aiohttp import web
from google import genai
from google.genai import types

from jarvis.voice.coordinator import Run
from jarvis.voice.live import LiveSession
from jarvis.voice.stt import Transcript
from jarvis.voice.vad import Endpointer
from .test_room_mics import board


@pytest.mark.parametrize("channel", ["room", "browser"])
@pytest.mark.parametrize("length", [1, 3, 8])
def test_voice_delivery_over_gemini_sse(house, channel, length):
    sentences = ["Das ist z. B. ein Stern.", "Er ist 4,3 Lichtjahre entfernt.",
                 "Das Licht braucht Zeit.", "Im Teleskop erscheint er hell.",
                 "Die Erde dreht sich.", "Wir sehen ihn nachts.", "Sein Licht ist rot.",
                 "Möchtest du mehr erfahren?"][:length]

    async def scenario():
        started = asyncio.Event()
        frames = []
        received = []
        area = house.areas.create("Test")
        transcript = Transcript("Erkläre mir Sterne", "de", 0.0, 0.0)

        async def serve(request):
            frames.append(request.path)
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)

            async def write(candidate):
                data = json.dumps({"candidates": [candidate]})
                await response.write(f"data: {data}\n\n".encode())

            async def part(**fields):
                await write({"content": {"role": "model", "parts": [fields]}})

            await part(text="Interne Überlegung.", thought=True)
            await part(text="[Ant")
            await part(text="wort] ")
            for index, sentence in enumerate(sentences):
                await part(text=sentence[:5])
                await part(text=sentence[5:] + " ")
                if index == 0:
                    # Even a short answer must start before the model closes its response.
                    await asyncio.wait_for(started.wait(), 3)
            await write({"finishReason": "STOP"})
            return response

        app = web.Application()
        app.router.add_post("/{tail:.*}", serve)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        client = genai.Client(api_key="local-placeholder", http_options=types.HttpOptions(
            base_url=f"http://127.0.0.1:{runner.addresses[0][1]}",
            aiohttp_client=house.brain._http_session(), client_args={"trust_env": False},
            async_client_args={"trust_env": False},
        ))
        house.brain._genai = lambda: client
        house.piper.prerender = lambda *args: None

        async def transcribe(audio, area_id=None):
            return audio, transcript

        async def say(sentence, lang, areas, **kwargs):
            received.append(sentence)
            started.set()
            return True

        async def send(message):
            if message["type"] == "reply":
                received.append(message["text"])
                started.set()
                await live.command({"type": "playback_started", "turn": message["turn"]})
                await live.command({"type": "played", "turn": message["turn"], "heard": True})

        async def render(sentence, lang):
            return "audio", 0.01

        try:
            if channel == "room":
                house.coordinator.session(area.id).woke()
                mic = board(house, area.id)
                house.coordinator._transcribe = transcribe
                house.speech.say = say
                await house.coordinator._process(Run(mic, area.id, "command", Endpointer(), gen=0), bytes(4000))
                session = house.coordinator.session(area.id)
            else:
                live = LiveSession(house, send)
                live.session.woke()
                live.area = area
                live._render = render
                await live._handle(transcript.text, "de", bytes(4000))
                session = live.session
            assert len(frames) == 1 and frames[0].endswith(":streamGenerateContent")
            if channel == "room":
                # The first sentence starts at once; what arrives while it plays follows as one announcement.
                assert received == sentences[:1] + ([" ".join(sentences[1:])] if length > 1 else [])
            else:
                assert received == sentences
            assert session.history[-1].parts[0].text == " ".join(sentences)
            assert session.last_spoken == " ".join(sentences)
        finally:
            await client.aio.aclose()
            client.close()
            await house.brain.close()
            await runner.cleanup()

    asyncio.run(scenario())


def test_stream_decisions(house):
    from jarvis.voice.arbitration import AreaSession
    from jarvis.voice.sentence_output import SentenceOutput
    from .test_brain_flow import FakeClient, call, text

    area = house.areas.create("Test")
    observed = []

    async def play(sentence):
        observed.append(sentence)
        return True

    async def respond(script, followup=False):
        client = FakeClient([])
        house.brain._genai = lambda: client

        async def generate_content_stream(**request):
            chunks = script.pop(0)

            async def stream():
                for chunk in chunks:
                    if isinstance(chunk, Exception):
                        raise chunk
                    yield chunk
                yield types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP")])

            return stream()

        client.models.generate_content_stream = generate_content_stream
        session = AreaSession(area.id)
        observed.clear()
        async with SentenceOutput(play, lambda: True):
            reply, done = await house.coordinator.handle_text(session, area, "Was hat sie gesagt?", "de",
                                                             None, followup=followup)
        assert not done
        return reply, session

    async def scenario():
        reply, session = await respond([[text("[sti"), text("ll]")]], followup=True)
        assert not reply and not observed and not session.history

        reply, _ = await respond([[text("[Antwort] Erster Satz. "), OSError("abgebrochen")]])
        assert observed == ["Erster Satz.", "Die Antwort wurde unterbrochen."]
        assert reply == " ".join(observed)

        async def unexpected_tool(*args):
            pytest.fail("A mixed response must not execute a late action")

        house.brain.runner.run = unexpected_tool
        reply, _ = await respond([[text("[Antwort] Erster Satz. "), call("control", actions=[])]])
        assert observed == ["Erster Satz.", "Die Antwort wurde unterbrochen."]
        assert reply == " ".join(observed)

        reply, _ = await respond([[call("web_search", query="Sterne")],
                                  [text("Die Suche ist beendet. "), text("Hier ist das Ergebnis.")]])
        assert observed == ["Die Suche ist beendet.", "Hier ist das Ergebnis."]
        assert reply == " ".join(observed)

    asyncio.run(scenario())


def test_new_wake_discards_queued_sentences():
    from jarvis.voice.sentence_output import SentenceOutput

    async def scenario():
        current = True
        spoken = []
        first = asyncio.Event()
        end = asyncio.Event()

        async def play(sentence):
            spoken.append(sentence)
            first.set()
            await end.wait()
            return True

        with pytest.raises(asyncio.CancelledError):
            async with SentenceOutput(play, lambda: current) as output:
                output.put("Erster Satz.")
                output.put("Schon vorbereitet.")
                await first.wait()
                current = False
                end.set()
        assert spoken == ["Erster Satz."]

    asyncio.run(scenario())


def test_room_interrupt_closes_a_stalled_gemini_stream(house):
    from .test_brain_flow import FakeClient, text

    async def scenario():
        started = asyncio.Event()
        closed = asyncio.Event()
        never = asyncio.Event()
        client = FakeClient([])
        house.brain._genai = lambda: client

        async def generate_content_stream(**request):
            async def stream():
                try:
                    yield text("[Antwort] Ein erster Satz. ")
                    await never.wait()
                finally:
                    closed.set()
            return stream()

        async def transcribe(audio, area_id=None):
            return audio, Transcript("Erkläre Sterne.", "de", 0.0, 0.0)

        async def say(*args, **kwargs):
            started.set()
            return True

        area = house.areas.create("Test")
        mic = board(house, area.id)
        house.coordinator._transcribe = transcribe
        house.speech.say = say
        client.models.generate_content_stream = generate_content_stream
        task = asyncio.create_task(house.coordinator._process(
            Run(mic, area.id, "command", Endpointer(), gen=0), bytes(4000)))
        await asyncio.wait_for(started.wait(), 2)
        house.coordinator.interrupt(area.id)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        assert closed.is_set()
        assert not house.coordinator.session(area.id).history

    asyncio.run(scenario())
