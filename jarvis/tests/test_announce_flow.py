"""A streamed answer on a simulated Audioserver: few announcements, the next one uploaded while one plays."""
import asyncio
import io
import time
import wave

import numpy as np
from google.genai import types

from jarvis.audio.audioserver import AudioserverClient
from jarvis.voice.coordinator import Run
from jarvis.voice.stt import Transcript
from jarvis.voice.vad import Endpointer
from .test_brain_flow import FakeClient, text
from .test_room_mics import board


def _voice(sentence: str) -> bytes:
    """A stand-in for Piper: 22.05 kHz, longer for longer sentences, the same bytes for the same words."""
    samples = (np.sin(np.arange(int(22050 * 0.01 * len(sentence))) * (len(sentence) % 7 + 1) / 10) * 3000).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(22050)
        out.writeframes(samples.tobytes())
    return buffer.getvalue()


class Events:
    def log(self, *a, **k):
        pass


def test_a_streamed_answer_plays_in_two_announcements_with_the_second_uploaded_ahead(house):
    log = []
    voiced = []
    first_play = asyncio.Event

    async def scenario():
        playing = asyncio.Event()
        client = AudioserverClient("10.0.0.9", house.miniserver, Events(), name="Audioserver")
        client._ready.set()

        async def put(filename, data):
            log.append(("upload start", filename, time.monotonic()))
            await asyncio.sleep(0.05)
            log.append(("upload done", filename, time.monotonic()))

        async def command(cmd, key, timeout=8.0):
            if key == "getplayersdetails_result":
                return []
            assert key == "playuploadedfile_result"
            filename = cmd.split("/")[3]
            log.append(("play", filename, time.monotonic()))

            async def run():
                await asyncio.sleep(0.01)
                client._on_events([{"playerid": 5, "mode": "play", "eventype": 7,
                                    "audiopath": f"file:///home/public/Event_Sounds/audioupload/{filename}"}])
                playing.set()
                await asyncio.sleep(0.4)
                client._on_events([{"playerid": 5, "mode": "stop"}])

            asyncio.ensure_future(run())
            return True

        client._put = put
        client._command = command
        house.audioserver.clients = {client.address: client}

        class Zone:
            uuid = "zone-kueche"
            name = "Küche"
            room = "Küche"
            details = {"playerid": 5}

        house.zone_of = lambda area: Zone()

        async def synthesize(sentence, lang, voice=None):
            voiced.append(sentence)
            return _voice(sentence)

        house.piper.synthesize = synthesize
        house.piper.prerender = lambda sentence, lang: asyncio.ensure_future(synthesize(sentence, lang))
        house.piper.has = lambda sentence, lang: sentence in voiced

        gemini = FakeClient([])
        house.brain._genai = lambda: gemini
        house.secrets.set("gemini.api_key", "test")

        async def generate_content_stream(**request):
            async def stream():
                yield text("[Antwort] Der Mond ist weit weg. ")
                await asyncio.wait_for(playing.wait(), 3)
                yield text("Etwa 384000 Kilometer. ")
                yield text("Licht braucht gut eine Sekunde. ")
                yield types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP")])
            return stream()

        gemini.models.generate_content_stream = generate_content_stream

        async def transcribe(audio, area_id=None):
            return audio, Transcript("Wie weit ist der Mond entfernt?", "de", 0.0, 0.0)

        area = house.areas.create("Küche")
        mic = board(house, area.id)
        house.coordinator._transcribe = transcribe
        house.coordinator.session(area.id).woke()
        await house.coordinator._process(Run(mic, area.id, "command", Endpointer(), gen=0), bytes(4000))
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    plays = [entry for entry in log if entry[0] == "play"]
    uploads = [entry for entry in log if entry[0] == "upload start"]
    assert len(plays) == 2, "first sentence alone, the rest as one announcement"
    assert len(uploads) == 2, "each piece is uploaded once"
    second = plays[1][1]
    second_upload = next(entry for entry in log if entry[0] == "upload done" and entry[1] == second)
    assert second_upload[2] < plays[0][2] + 0.4, "the second piece was uploaded while the first was playing"
    assert sorted(set(voiced)) == sorted(["Der Mond ist weit weg.", "Etwa 384000 Kilometer.",
                                          "Licht braucht gut eine Sekunde."]), "voiced sentence by sentence"


def test_a_start_event_with_an_encoded_or_shortened_path_still_counts():
    from jarvis.audio.audioserver import Announcement

    client = AudioserverClient("10.0.0.9", None, Events())
    first = Announcement("jarvis-abc123.wav", {3})
    client._announcements[first.filename] = first
    client._on_events([{"playerid": 3, "mode": "play", "eventype": 7, "audiopath": "file:///x/jarvis%2Dabc123.wav"}])
    assert first.began.is_set()
    second = Announcement("jarvis-def456.wav", {4})
    client._announcements[second.filename] = second
    client._on_events([{"playerid": 4, "mode": "play", "eventype": 7, "audiopath": "/audioupload/jarvis-def456"}])
    assert second.began.is_set()
    other = Announcement("jarvis-0000.wav", {6})
    client._announcements[other.filename] = other
    client._on_events([{"playerid": 6, "mode": "play", "eventype": 7, "audiopath": "file:///x/jarvis-9999.wav"}])
    assert not other.began.is_set(), "another Jarvis file is another announcement"


def test_a_playing_zone_without_a_named_start_is_not_played_twice(house, monkeypatch):
    from jarvis.audio import speech as speech_mod
    from jarvis.audio import wav
    from jarvis.audio.audioserver import Announcement

    monkeypatch.setattr(speech_mod, "BEGIN_TIMEOUT", 0.05)
    area = house.areas.create("Wohnen")
    calls = []

    class Zone:
        details = {"playerid": 5}

    async def render(text, lang, lead_ms=None):
        return wav.Pcm(np.zeros(2400, dtype=np.int16), 24000)

    async def announce(targets, data):
        calls.append(targets)
        found = Announcement("jarvis-x.wav", {5})
        asyncio.get_running_loop().call_later(0.2, found.finished.set)
        return found

    async def player_for(zone):
        return 5, None

    house.zone_of = lambda a: Zone()
    house.speech.render = render
    house.audioserver.announce = announce
    house.audioserver.player_for = player_for
    house.audioserver.event_active = lambda player: True
    assert asyncio.run(house.speech.say("Sehr wohl.", "de", [area])) is True
    assert len(calls) == 1


def test_a_warmed_whole_confirmation_is_taken_as_it_is(house, tmp_path):
    from jarvis.audio.tts import Piper

    piper = Piper("http://piper.invalid", house.settings, cache_dir=tmp_path)
    asked = []

    async def post(payload):
        asked.append(payload["text"])
        return _voice(payload["text"])

    piper._post = post
    house.piper = piper
    line = "Sehr wohl, Sir. Ich schalte das Licht im Esszimmer ein."

    async def scenario():
        await piper.synthesize(line, "de")
        asked.clear()
        await house.speech.render(line, "de")
        assert asked == [], "the warmed line comes from the cache"
        await piper.synthesize("Erster Satz.", "de")
        await piper.synthesize("Zweiter Satz.", "de")
        asked.clear()
        await house.speech.render("Erster Satz. Zweiter Satz.", "de")
        assert asked == [], "streamed sentences prepared one by one are joined from the cache"
        await house.speech.render("Ganz neu. Auch neu.", "de")
        assert asked == ["Ganz neu. Auch neu."], "an unprepared reply is one Piper call"

    asyncio.run(scenario())
