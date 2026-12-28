"""The board took a word from the television for "Jarvis": he stays quiet instead of commenting on the programme."""

import asyncio

import pytest
from google.genai import types

from jarvis.brain import story
from jarvis.voice.coordinator import _SAID_TO_HIM, _chatter
from jarvis.voice.stt import Transcript

from .test_brain_flow import FakeClient, setup, text  # noqa: F401
from .test_room_mics import board, record_events, tone

NEWS = "Die Sterblichkeitsrate ist im letzten Jahr um drei Prozent gesunken."


def hear(house, area, sentence, answers):
    """What the house says and sends to Gemini after a wake word reported by the board."""
    mic = board(house, area.id)
    record_events(house)
    house.settings.update({"voice.conversation_s": 60})
    spoken, client = [], FakeClient(list(answers))
    house.brain._genai = lambda: client

    async def generate_content_stream(**request):
        whole = await client.models.generate_content(**request)

        async def stream():
            yield whole
            yield types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP")])

        return stream()

    client.models.generate_content_stream = generate_content_stream

    async def say(line, lang, areas, **kwargs):
        spoken.append(line)
        return True

    async def transcribe(audio, area_id=None):
        return audio, Transcript(sentence, "de", -0.1, 0.0)

    async def listen(m):
        return True

    house.speech.say, house.mics.listen, house.coordinator._transcribe = say, listen, transcribe

    async def go():
        assert await house.coordinator.on_start(mic, "conv", "jarvis") == 0
        house.coordinator.on_audio(mic, tone(0.2, 30))
        house.coordinator.on_audio(mic, tone(1.6, 9000))
        house.coordinator.on_audio(mic, tone(1.4, 20))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if house.coordinator.session(area.id).phase.value == "idle" and mic.id not in house.coordinator.runs:
                break

    asyncio.run(go())
    said = [c["contents"][-1].parts[0].text for c in client.models.calls]
    return spoken, said


def test_a_sentence_from_the_television_is_not_answered(setup):  # noqa: F811
    house, area, _, _, sent = setup
    spoken, asked = hear(house, area, NEWS, [text("[still]")])
    assert asked == [f"[Unsicher] {NEWS}"] and spoken == [] and not sent
    session = house.coordinator.session(area.id)
    assert not session.history and not session.doubtful, "nothing of it stays in the conversation"
    entry = house.voicelog.list(10, "drop")[0]
    assert "Weckwort wohl falsch erkannt" in entry["notes"][0] and entry["text"] == NEWS, "the Logs page shows it"


def test_a_remark_to_jarvis_is_still_answered(setup):  # noqa: F811
    house, area, *_ = setup
    spoken, asked = hear(house, area, "Ich bin heute furchtbar müde.", [text("Dann empfehle ich das Sofa.")])
    assert asked[0].startswith("[Unsicher]") and spoken == ["Dann empfehle ich das Sofa."]


@pytest.mark.parametrize("sentence", ["Wie hoch ist der Eiffelturm?", "Jarvis, die Sterblichkeitsrate ist gesunken."])
def test_a_question_or_the_name_is_never_in_doubt(setup, sentence):  # noqa: F811
    house, area, *_ = setup
    spoken, asked = hear(house, area, sentence, [text("Gern."), text("Gern.")])
    assert "[Unsicher]" not in asked[0] and spoken


def test_an_order_is_carried_out_as_ever(setup):  # noqa: F811
    house, area, _, _, sent = setup
    spoken, asked = hear(house, area, "Licht an", [])
    assert sent and spoken and not asked


@pytest.mark.parametrize("sentence, to_him", [
    ("Erzähl mir eine Geschichte", True), ("Danke dir", True), ("Kannst du mir helfen", True), ("Ja, mach das", True), ("Das weißt du doch?", True),
    (NEWS, False), ("Der Dollar sieht heute etwas schwächer aus", False), ("Und nun das Wetter für morgen", False),
])
def test_who_is_spoken_to(sentence, to_him):
    assert bool(_SAID_TO_HIM.search(sentence)) is to_him


def test_only_a_complaint_about_the_story_counts_without_the_name():
    assert story.about_it("Das ist zu gruselig") and story.about_it("Nein, was Lustiges") and not story.about_it("Das war nicht unser Ziel")


def test_what_people_say_to_each_other_never_reaches_gemini(setup):  # noqa: F811
    house, area, *_ = setup
    spoken, asked = hear(house, area, "Ja, ehrlich.", [])
    assert not spoken and not asked
    assert "Weckwort wohl falsch erkannt" in house.voicelog.list(10, "drop")[0]["notes"][0]


def test_only_interjections_are_chatter():
    assert all(_chatter(t) for t in ("Ja, ehrlich.", "Na klar", "Ach so", "Echt?")) and not any(_chatter(t) for t in ("Ja, Licht an", "Danke", "Ehrlich gesagt ist mir kalt", ""))
