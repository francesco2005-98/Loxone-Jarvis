"""A question leaves for Gemini while the speaker's pause is still running. Taken over only for the same question."""

import asyncio
import time

import pytest
from google.genai import errors, types

from jarvis.voice.stt import Transcript

from .test_brain_flow import FakeClient, call, setup, text  # noqa: F401
from .test_room_mics import board, record_events, tone

ASKED = "Wie hoch ist der Eiffelturm?"


def speak(house, area, *, first=ASKED, final=None, answers=None, second_look=0.0, gemini=0.0, goes_on=False, speculative=True):
    """One sentence in real time through the board. Returns what was said, when after the last word, and the requests."""
    mic = board(house, area.id)
    record_events(house)
    house.settings.update({"voice.speculative": speculative})
    house.secrets.set("gemini.api_key", "test")
    requests, dropped, spoken = [], [], []
    client = FakeClient([])
    house.brain._genai = lambda: client
    answers = list(answers or [[text("[Antwort] Er ist 330 Meter hoch. "), text("Er steht in Paris.")]] * 3)

    async def generate_content_stream(**request):
        requests.append((time.monotonic(), request))
        script = answers.pop(0)

        async def stream():
            done = False
            try:
                await asyncio.sleep(gemini)
                for chunk in script:
                    if isinstance(chunk, Exception):
                        raise chunk
                    yield chunk
                yield types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP")])
                done = True
            finally:
                if not done:
                    dropped.append(request)

        return stream()

    client.models.generate_content_stream = generate_content_stream

    async def say(line, lang, areas, **kwargs):
        spoken.append((time.monotonic(), line))
        return True

    async def transcribe(audio, area_id=None):
        from jarvis.voice.coordinator import _heard_early

        if (early := _heard_early.get()) is not None:
            early(Transcript(first, "de", -0.1, 0.0))
        await asyncio.sleep(second_look)
        return audio, Transcript(final or first, "de", -0.1, 0.0)

    async def listen(m):
        return True

    house.speech.say, house.mics.listen, house.coordinator._transcribe = say, listen, transcribe
    house.piper.prerender = lambda *a: None

    async def go():
        coordinator = house.coordinator
        assert await coordinator.on_start(mic, "conv", "jarvis") == 0
        coordinator.on_audio(mic, tone(0.2, 30))
        coordinator.on_audio(mic, tone(1.6, 9000))
        end = time.monotonic()
        for step in range(60):
            if goes_on and step == 20:
                coordinator.on_audio(mic, tone(0.8, 9000))
                end = time.monotonic()
            coordinator.on_audio(mic, tone(0.02, 20))
            await asyncio.sleep(0.02)
        for _ in range(100):
            if spoken and mic.id not in coordinator.runs:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)
        return end

    end = asyncio.run(go())
    return [line for _, line in spoken], (spoken[0][0] - end if spoken else None), requests, dropped, end


def test_the_question_leaves_in_the_pause_and_is_asked_once(setup):  # noqa: F811
    house, area, _, _, sent = setup
    said, _, requests, dropped, end = speak(house, area, second_look=0.3, gemini=0.3)
    assert " ".join(said) == "Er ist 330 Meter hoch. Er steht in Paris." and len(requests) == 1 and not dropped and not sent
    assert requests[0][0] - end < 0.65, "before the pause of 700 ms is over"
    assert "Sprechpause" in " ".join(house.voicelog.list(5)[0]["notes"])
    assert sum(house.brain.quota.requests_today().values()) == 1


def test_it_is_heard_sooner(setup):  # noqa: F811
    house, area, *_ = setup
    _, with_start, *_ = speak(house, area, second_look=0.3, gemini=0.5)
    _, without, *_ = speak(house, area, second_look=0.3, gemini=0.5, speculative=False)
    assert without - with_start > 0.25, (with_start, without)


def test_a_corrected_sentence_is_asked_anew(setup):  # noqa: F811
    house, area, *_ = setup
    answers = [[text("[Antwort] Falsch verstanden.")], [text("[Antwort] Er ist 368 Meter hoch.")]]
    said, _, requests, _, _ = speak(house, area, first="Wie hoch ist der Eifelturm in Bern?", final="Wie hoch ist der Fernsehturm in Berlin?", answers=answers, second_look=0.2)
    assert said == ["Er ist 368 Meter hoch."] and "Fernsehturm" in requests[-1][1]["contents"][-1].parts[0].text


def test_a_question_mark_makes_no_difference(setup):  # noqa: F811
    house, area, *_ = setup
    said, _, requests, _, _ = speak(house, area, first="wie hoch ist der Eiffelturm", final=ASKED, second_look=0.2)
    assert len(requests) == 1 and said


def test_an_order_and_what_the_house_knows_are_never_asked_early(setup):  # noqa: F811
    house, area, _, _, sent = setup
    said, _, requests, _, _ = speak(house, area, first="Licht an")
    assert sent and said and not requests


def test_nothing_is_carried_out_before_the_sentence_is_over(setup):  # noqa: F811
    house, area, dimmer, _, sent = setup
    ran = []
    real = house.brain.runner.run

    async def run_tool(name, args, turn):
        ran.append(time.monotonic())
        return await real(name, args, turn)

    house.brain.runner.run = run_tool
    answers = [[call("history", question="x")], [text("[Antwort] Das weiß ich nicht.")]]
    _, _, requests, _, end = speak(house, area, answers=answers, second_look=0.5)
    assert requests[0][0] - end < 0.65 and ran and min(ran) - end > 0.65 and not sent


def test_the_speaker_goes_on(setup):  # noqa: F811
    house, area, *_ = setup
    said, _, requests, dropped, _ = speak(house, area, gemini=0.5, goes_on=True)
    assert dropped and len(said) >= 1 and len(requests) == 2, "the first request is ended, the whole sentence is answered"


def test_a_used_up_budget_goes_to_the_other_model(setup):  # noqa: F811
    house, area, *_ = setup
    full = errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}})
    said, _, requests, _, _ = speak(house, area, answers=[[full], [text("[Antwort] Er ist 330 Meter hoch.")]])
    assert said == ["Er ist 330 Meter hoch."] and requests[0][1]["model"] != requests[1][1]["model"]


@pytest.mark.parametrize("sentence", ["Erzähl mir eine Geschichte", "Ich bin müde", "Wie wäre es mit mach das Licht an"])
def test_only_plain_questions_leave_early(setup, sentence):  # noqa: F811
    from jarvis.brain.tools import Turn
    from jarvis.voice.arbitration import AreaSession

    house, area, *_ = setup
    assert not house.brain.ask_early(Turn(area=area, lang="de", text=sentence, session=AreaSession(area.id)), [])
