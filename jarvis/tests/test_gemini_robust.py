"""Gemini answers reach the speaker once, completely, and a busy or limited model never leaves Jarvis silent."""
import asyncio

from google.genai import types

from jarvis.voice.coordinator import Run
from jarvis.voice.stt import Transcript
from jarvis.voice.vad import Endpointer
from .test_brain_flow import FakeClient, text
from .test_room_mics import board


def _room_turn(house, question, chunks):
    """One spoken question in a room; Gemini streams `chunks`. Returns what the speaker heard."""
    heard = []

    async def scenario():
        client = FakeClient([])
        house.brain._genai = lambda: client
        house.secrets.set("gemini.api_key", "test")

        async def generate_content_stream(**request):
            async def stream():
                for chunk in chunks:
                    yield chunk
                yield types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP")])
            return stream()

        client.models.generate_content_stream = generate_content_stream

        async def transcribe(audio, area_id=None):
            return audio, Transcript(question, "de", 0.0, 0.0)

        async def say(sentence, lang, areas):
            heard.append(sentence)
            return True

        area = house.areas.create("Test")
        mic = board(house, area.id)
        house.coordinator._transcribe = transcribe
        house.speech.say = say
        house.piper.prerender = lambda *args: None
        house.coordinator.session(area.id).woke()
        await house.coordinator._process(Run(mic, area.id, "command", Endpointer(), gen=0), bytes(4000))

    asyncio.run(scenario())
    return heard


def test_a_long_answer_is_cut_to_three_sentences_and_never_spoken_twice(house):
    heard = _room_turn(house, "Wie weit ist der Mond entfernt?", [
        text("[Antwort] Etwa 384000 Kilometer. "), text("Das schwankt etwas. "),
        text("Licht braucht gut eine Sekunde. "), text("Ein vierter Satz bleibt weg. "),
    ])
    assert heard == ["Etwa 384000 Kilometer.", "Das schwankt etwas.", "Licht braucht gut eine Sekunde."]


def test_an_offer_after_a_streamed_answer_is_the_only_thing_added(house):
    from jarvis.voice.sentence_output import SentenceOutput

    output = SentenceOutput(lambda s: None, lambda: True)
    output.limit = 2
    output.sentences = ["Erster Satz.", "Zweiter Satz."]
    output.dropped = ["Dritter Satz."]
    assert output.remainder("Erster Satz. Zweiter Satz.") == ""
    assert output.remainder("Erster Satz. Zweiter Satz. Dritter Satz.") == ""
    assert output.remainder("Erster Satz. Zweiter Satz. Soll ich die Rollos schließen?") == "Soll ich die Rollos schließen?"
    assert output.remainder("Ganz anders.") == "Ganz anders."
    assert SentenceOutput(lambda s: None, lambda: True).remainder("Alles neu.") == "Alles neu."
