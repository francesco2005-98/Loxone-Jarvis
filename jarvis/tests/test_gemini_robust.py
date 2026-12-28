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

        async def say(sentence, lang, areas, **kwargs):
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


def test_a_long_answer_is_cut_to_six_sentences_and_never_spoken_twice(house):
    heard = _room_turn(house, "Wie weit ist der Mond entfernt?", [
        text("[Antwort] Etwa 384000 Kilometer. "), text("Das schwankt etwas. "),
        text("Licht braucht gut eine Sekunde. "), text("Vier. Fünf. Sechs. "), text("Ein siebter Satz bleibt weg. "),
    ])
    # A short answer that arrives whole is one announcement, not three.
    assert heard == ["Etwa 384000 Kilometer. Das schwankt etwas. Licht braucht gut eine Sekunde. Vier. Fünf. Sechs."]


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


# ------------------------------------------------------------------ attempts, fallback model and budget
import time

import pytest
from google.genai import errors

from jarvis.brain import gemini as gemini_module
from jarvis.brain.quota import next_daily_reset, rate_limit
from jarvis.voice.arbitration import AreaSession

DAY_LIMIT = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota.",
                       "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
                           {"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                            "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "20"}]},
                           {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "41s"}]}}
MINUTE_LIMIT = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded.",
                          "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
                              {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "5"}]},
                              {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"}]}}
OVERLOADED = {"error": {"code": 503, "status": "UNAVAILABLE", "message": "The model is overloaded. Please try again later."}}


class Scripted:
    """generate_content answers from a script per model; an exception in the script is raised."""

    def __init__(self, script):
        self.script = script
        self.calls = []
        self.models = self
        self.aio = self

    async def generate_content(self, model, contents, config):
        self.calls.append((model, config))
        step = self.script[model].pop(0)
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return await step()
        return step


@pytest.fixture
def brain(house):
    house.secrets.set("gemini.api_key", "test")
    house.settings.update({"gemini.model": "gemini-3.8-flash", "gemini.fallback_model": "gemini-flash-lite-latest"})
    area = house.areas.create("Küche")
    return house, area


def ask(house, area, client, question="Wie hoch ist der Mount Everest?"):
    house.brain._genai = lambda: client
    session = AreaSession(area.id)
    return asyncio.run(house.coordinator.handle_text(session, area, question, "de", None))


def test_the_library_never_sleeps_between_attempts_on_its_own(house):
    house.secrets.set("gemini.api_key", "test")

    async def scenario():
        client = house.brain._genai()
        assert client._api_client._http_options.retry_options.attempts == 1
        await house.brain.close()

    asyncio.run(scenario())


def test_an_overloaded_model_hands_the_question_to_the_fallback(brain):
    house, area = brain
    client = Scripted({"gemini-3.8-flash": [errors.ServerError(503, OVERLOADED)],
                       "gemini-flash-lite-latest": [text("Knapp neuntausend Meter.")]})
    reply, _ = ask(house, area, client)
    assert reply == "Knapp neuntausend Meter."
    assert [model for model, _ in client.calls] == ["gemini-3.8-flash", "gemini-flash-lite-latest"]
    assert house.brain.quota.blocked("gemini-3.8-flash").reason == "overload"
    # The fallback gets its own thinking form: a 2.5-style budget, not the Gemini 3 level.
    assert client.calls[1][1].thinking_config.thinking_budget == 0


def test_an_exhausted_daily_budget_is_remembered_until_the_reset(brain, monkeypatch):
    from jarvis.brain import quota as quota_module

    monkeypatch.setattr(quota_module, "since_daily_reset", lambda now=None: 12 * 3600.0)
    house, area = brain
    client = Scripted({"gemini-3.8-flash": [errors.ClientError(429, DAY_LIMIT)],
                       "gemini-flash-lite-latest": [text("Erste Antwort."), text("Zweite Antwort.")]})
    assert ask(house, area, client)[0] == "Erste Antwort."
    block = house.brain.quota.blocked("gemini-3.8-flash")
    assert block.reason == "day" and abs(block.until - next_daily_reset()) < 5
    assert ask(house, area, client)[0] == "Zweite Antwort."
    assert [model for model, _ in client.calls] == ["gemini-3.8-flash", "gemini-flash-lite-latest", "gemini-flash-lite-latest"]


def test_no_budget_left_anywhere_is_said_with_the_time_it_returns(brain, monkeypatch):
    from jarvis.brain import quota as quota_module

    monkeypatch.setattr(quota_module, "since_daily_reset", lambda now=None: 12 * 3600.0)
    house, area = brain
    client = Scripted({"gemini-3.8-flash": [errors.ClientError(429, DAY_LIMIT)],
                       "gemini-flash-lite-latest": [errors.ClientError(429, DAY_LIMIT)]})
    reply, _ = ask(house, area, client)
    assert "Tageskontingent" in reply and "Uhr" in reply and "steuere ich weiterhin" in reply
    calls = len(client.calls)
    reply, _ = ask(house, area, client)
    assert "Tageskontingent" in reply
    assert len(client.calls) == calls, "a known empty budget is not asked again"


def test_a_minute_limit_without_fallback_says_to_wait_a_minute(brain):
    house, area = brain
    house.settings.update({"gemini.fallback_model": "off"})
    client = Scripted({"gemini-3.8-flash": [errors.ClientError(429, MINUTE_LIMIT)]})
    reply, _ = ask(house, area, client)
    assert "einer Minute" in reply
    assert 5 < house.brain.quota.blocked("gemini-3.8-flash").until - time.time() <= 13


def test_an_empty_answer_and_a_dropped_connection_are_tried_once_more(brain):
    house, area = brain
    empty = types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[]),
                                                                      finish_reason="STOP")])
    client = Scripted({"gemini-3.8-flash": [empty, text("Jetzt mit Inhalt.")], "gemini-flash-lite-latest": []})
    assert ask(house, area, client)[0] == "Jetzt mit Inhalt."
    client = Scripted({"gemini-3.8-flash": [ConnectionResetError("reset"), text("Wieder verbunden.")],
                       "gemini-flash-lite-latest": []})
    assert ask(house, area, client)[0] == "Wieder verbunden."
    assert house.brain.quota.blocked("gemini-3.8-flash") is None


def test_a_hanging_request_leaves_time_for_the_fallback(brain, monkeypatch):
    house, area = brain
    monkeypatch.setattr(gemini_module, "ATTEMPT_TIMEOUT", 0.3)
    monkeypatch.setattr(gemini_module, "MIN_ATTEMPT", 0.2)

    async def hang():
        await asyncio.sleep(5)

    client = Scripted({"gemini-3.8-flash": [hang], "gemini-flash-lite-latest": [text("Rechtzeitig.")]})
    started = time.monotonic()
    assert ask(house, area, client)[0] == "Rechtzeitig."
    assert time.monotonic() - started < 2


def test_a_refused_thinking_setting_is_dropped_and_asked_again(brain):
    house, area = brain
    refused = errors.ClientError(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                 "message": "Thinking level is not supported for this model."}})
    client = Scripted({"gemini-3.8-flash": [refused, text("Ohne Nachdenken.")], "gemini-flash-lite-latest": []})
    assert ask(house, area, client)[0] == "Ohne Nachdenken."
    assert client.calls[0][1].thinking_config.thinking_level is not None
    assert client.calls[1][1].thinking_config.thinking_budget == 0


def test_a_refused_key_is_said_plainly(brain):
    house, area = brain
    refused = errors.ClientError(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                 "message": "API key not valid. Please pass a valid API key."}})
    client = Scripted({"gemini-3.8-flash": [refused], "gemini-flash-lite-latest": []})
    assert "Schlüssel" in ask(house, area, client)[0]
    assert len(client.calls) == 1


def test_rate_limit_details_tell_day_from_minute():
    assert rate_limit(DAY_LIMIT) == ("day", 41.0, "Limit 20 Anfragen pro Tag")
    assert rate_limit(MINUTE_LIMIT) == ("minute", 12.0, "Limit 5 Anfragen pro Minute")
    assert rate_limit({"error": {"message": "Resource exhausted"}})[0] == "minute"


def test_the_automatic_fallback_is_a_light_current_model(house):
    house.settings.update({"gemini.model": "gemini-3.8-flash", "gemini.fallback_model": "auto"})
    assert house.brain.fallback_model() == "gemini-flash-lite-latest"
    house.settings.update({"gemini.model": "gemini-flash-lite-latest"})
    assert house.brain.fallback_model() == "gemini-flash-latest"
    house.settings.update({"gemini.fallback_model": "off"})
    assert house.brain.fallback_model() is None


def test_the_connection_is_warmed_on_wake_but_not_around_the_clock(house):
    house.secrets.set("gemini.api_key", "test")
    reads = []

    class Models:
        async def get(self, model):
            reads.append(model)

    class Client:
        def __init__(self):
            self.aio = self
            self.models = Models()

    house.brain._genai = lambda: Client()

    async def scenario():
        await house.brain.warm()
        await house.brain.warm()
        assert reads == [house.brain.model], "a second warm-up right after the first is skipped"
        sleeps = []

        async def no_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) > 2:
                raise asyncio.CancelledError

        house.brain._used_at = float("-inf")
        house.brain._warmed_at = float("-inf")
        original = asyncio.sleep
        asyncio.sleep = no_sleep
        try:
            await house.brain.keep_warm()
        except asyncio.CancelledError:
            pass
        finally:
            asyncio.sleep = original
        assert len(reads) == 1, "no warm-up without a recent conversation"

    asyncio.run(scenario())


def test_a_daily_refusal_right_after_the_reset_blocks_only_briefly(monkeypatch):
    from jarvis.brain import quota as quota_module
    from jarvis.brain.quota import Quota

    monkeypatch.setattr(quota_module, "since_daily_reset", lambda now=None: 120.0)
    block = Quota().rate_limited("gemini-3.8-flash", DAY_LIMIT)
    assert block.reason == "day" and block.until - time.time() <= 301
