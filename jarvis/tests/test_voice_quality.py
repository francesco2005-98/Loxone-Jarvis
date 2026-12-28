"""The examples from the house: misheard words, a repeated switch, fragments, slow answers, silent drops."""

import asyncio
import time

import pytest

from jarvis.brain import quick, saying
from jarvis.brain.phrases import validate
from jarvis.voice.arbitration import AreaSession
from jarvis.voice.sentence_output import SentenceOutput, first_sentences, speakable
from jarvis.voice.stt import Transcript, polish
from jarvis.voice.timing import SwitchTiming

from .test_brain_flow import FakeClient, call, run, setup, text  # noqa: F401
from .test_room_mics import board, record_events, tone


def no_gemini(house):
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))


# ------------------------------------------------------------------ recognition
def test_misheard_licht_and_sag_hallo_are_mended():
    assert polish("Nicht im Wohnzimmer an") == "Licht im Wohnzimmer an"
    assert polish("Jarvis, nicht in der Küche aus.") == "Jarvis, licht in der Küche aus."
    assert polish("Mach das Nicht im Esszimmer an") == "Mach das Licht im Esszimmer an"
    assert polish("Sakhalo zu Jakob") == "Sag Hallo zu Jakob"
    # A real "nicht" stays: these are refusals or nothing to switch.
    for meant in ("Mach das Licht nicht an", "Mach nicht im Wohnzimmer an", "Nicht jetzt", "Ich will nicht im Wohnzimmer an"):
        assert polish(meant) == meant


def test_the_light_at_the_tv_in_the_living_room_is_switched_locally(setup):
    house, area, dimmer, gate, sent = setup
    no_gemini(house)
    tv = next(e for e in house.catalog.entries() if e.name == "Indirekte Beleuchtung TV")
    house.catalog.update(tv.short_id, allowed=True)
    command = quick.parse("macht das Licht am Fernseher im Wohnzimmer an.")
    assert (command.kind, command.room) == ("named", "wohnzimmer")
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "macht das Licht am Fernseher im Wohnzimmer an.", "de", None))
    assert sent == [(tv.uuid, "on")] and done == ["Indirekte Beleuchtung TV: on"]
    assert "Indirekte Beleuchtung TV" in reply and reply.count("TV") == 1
    assert quick.parse("Mach das Licht im Wohnzimmer am Fernseher an").device.endswith("fernseher")


def test_a_place_inside_a_room_name_is_not_one_room():
    command = quick.parse("Mach die Rollos am Fenster im Wohnzimmer runter")
    assert command is None or command.room != "fenster im wohnzimmer"


def test_compound_names_find_their_device():
    def best(said, names, rooms="Küche Wohnzimmer"):
        from types import SimpleNamespace as E

        devices = [E(name=n, aliases=[], kind="auto") for n in names]
        query = quick._tokens(said)
        ranked = sorted(devices, key=lambda d: quick._score(query, d), reverse=True)
        top = ranked[0]
        return top.name if quick._clear_match(query, top, set(quick._tokens(rooms))) else None

    names = ["Wandleuchte", "LED Streifen TV", "Stehlampe Ecke", "Spots Küche"]
    assert best("Wandlampe", names) == "Wandleuchte"
    assert best("LEDstreifen", names) == "LED Streifen TV"
    assert best("Fernsehlicht", names) == "LED Streifen TV"
    assert best("Stehlampe", names) == "Stehlampe Ecke"
    assert best("Spot", names) == "Spots Küche"
    assert best("Küche", names) is None, "a room word alone switches nothing"


def test_the_speaking_room_comes_first_in_the_vocabulary(setup):
    house, area, dimmer, gate, sent = setup
    house.miniserver.structure = house.catalog.structure
    prompt = house.coordinator._stt_prompt(area.id).split(", ")
    assert prompt[:3] == ["Jarvis", "Wohnbereich", "Wohnzimmer"]
    assert prompt.index("Deckenlicht") < prompt.index("Garage"), "devices of this room before the other rooms"
    assert "Schlafzimmer" in prompt, "every Loxone room, also without an area"


# ------------------------------------------------------------------ what is said
def test_confirmations_are_whole_sentences_without_codes():
    from types import SimpleNamespace as E

    entry = lambda name, group, room="Wohnzimmer": E(name=name, group=group, room=room, uuid=name, type="Switch", kind="auto")  # noqa: E731
    said = saying.confirmation([(entry("Fernseher", "light"), "on", None), (entry("M34", "light"), "on", None)] * 3,
                               lang="de", anrede="Sir", local_rooms=["Wohnzimmer"])
    assert "M34" not in said and said.count("Fernseher") == 1 and "Ich schalte das Licht Fernseher ein" in said
    said = saying.confirmation([(entry("Rollo Terrasse", "shading", "Esszimmer"), "down", None)], lang="de", anrede=None,
                               local_rooms=["Wohnzimmer"])
    assert "Das Rollo Terrasse im Esszimmer fährt herunter" in said
    assert saying.room_phrase("Küche") == "in der Küche" and saying.room_phrase("Terrasse") == "auf der Terrasse"


def test_a_written_phrase_book_cannot_bring_back_fragments():
    book = validate({"de": {"light_on": ["Ja, {raum}.", "Sehr wohl, {raum}.", "Auftrag übermittelt {raum}.",
                                         "Das Licht {raum} brennt{, anrede}.", "Licht {raum} ist an{, anrede}."]}})
    assert book["de"]["light_on"] == ["Das Licht {raum} brennt{, anrede}.", "Licht {raum} ist an{, anrede}."]


def test_answers_are_spoken_text_and_short():
    assert speakable("**Kurz:** Das *Wetter* wird gut. 🌞\n- Sonne\n- 12 Grad\nMehr unter https://wetter.de") == \
        "Kurz: Das Wetter wird gut. Sonne. 12 Grad. Mehr unter."
    assert speakable("Siehe [die Seite](https://example.org).") == "Siehe die Seite."
    assert first_sentences("Eins. Zwei. Drei. Vier. Fünf.", 3) == "Eins. Zwei. Drei."
    assert first_sentences("Nur einer.", 3) == "Nur einer."

    played = []

    async def go():
        async def play(sentence):
            played.append(sentence)
            return True

        async with SentenceOutput(play, lambda: True) as output:
            output.limit = 2
            for sentence in ("Eins.", "Zwei.", "Drei."):
                output.put(sentence)

    asyncio.run(go())
    assert played == ["Eins.", "Zwei."]


def test_a_long_gemini_answer_is_cut_to_six_sentences(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([text("Erstens das. Zweitens das. Drittens das. Viertens das. Fünftens das. Sechstens das. Siebtens das.")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Was ist Kondensation?", "de", None))
    assert reply == "Erstens das. Zweitens das. Drittens das. Viertens das. Fünftens das. Sechstens das."


# ------------------------------------------------------------------ waiting and silence
def test_a_slow_gemini_is_given_up_with_a_spoken_reason(setup, monkeypatch):
    import jarvis.brain.gemini as module

    house, area, dimmer, gate, sent = setup
    monkeypatch.setattr(module, "ANSWER_TIMEOUT", 0.2)

    class Slow:
        async def generate_content(self, model, contents, config):
            await asyncio.sleep(5)

    class Client:
        models = Slow()
        aio = None

    client = Client()
    client.aio = client
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Was ist Kondensation?", "de", None))
    assert "zu lange gebraucht" in reply


def test_heard_speech_that_was_not_understood_gets_an_answer(house):
    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    record_events(house)
    spoken = []

    async def say(line, lang, areas, **kwargs):
        spoken.append(line)
        return True

    async def transcribe(audio, area_id=None):
        return audio, Transcript("", "de", -9.0, 1.0)

    async def listen(m):
        return True

    house.speech.say = say
    house.mics.listen = listen
    coordinator = house.coordinator
    coordinator._transcribe = transcribe

    async def go():
        assert await coordinator.on_start(mic, "conv", "jarvis") == 0
        coordinator.on_audio(mic, tone(0.2, 30))
        coordinator.on_audio(mic, tone(1.0, 9000))
        coordinator.on_audio(mic, tone(1.0, 20))
        await asyncio.sleep(0.2)

    asyncio.run(go())
    assert spoken == ["Verzeihung, das habe ich nicht verstanden."]
    assert any("Nicht verstanden" in item["notes"][0] for item in house.voicelog.list(10, "drop"))
    assert mic.diag["wakes"] == 1 and mic.diag["audio_s"] > 1.5 and mic.diag["result"]


def test_a_complete_order_ends_after_a_short_pause(setup):
    house, area, dimmer, gate, sent = setup
    coordinator = house.coordinator
    session = AreaSession(area.id)
    assert coordinator._fast_order("Mach das Licht aus", session, area)
    assert coordinator._fast_order("Jarvis, dimm das Licht auf 30 Prozent", session, area)
    for unfinished in ("Mach das Licht aus und", "Mach das Licht im", "Mach das Garagentor auf", "Stell einen Timer auf 5 Minuten",
                       "Wie spät ist es"):
        assert not coordinator._fast_order(unfinished, session, area), unfinished
    house.settings.update({"voice.fast_end": False})
    assert not coordinator._fast_order("Mach das Licht aus", session, area)


def test_the_short_pause_really_ends_the_stream_early(house):
    from jarvis.voice.coordinator import FAST_END_MS

    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    events = record_events(house)
    coordinator = house.coordinator
    finished = {}
    coordinator._fast_order = lambda text, session, area_: True

    async def transcribe(audio, area_id=None):
        return audio, Transcript("Licht aus", "de", 0.0, 0.0)

    async def process(run, audio):
        finished["silence"] = run.endpointer.silence_ms

    coordinator._transcribe = transcribe
    coordinator._process = process

    async def go():
        await coordinator.on_start(mic, "conv", "jarvis")
        coordinator.on_audio(mic, tone(0.2, 30))
        coordinator.on_audio(mic, tone(0.6, 9000))
        for _ in range(30):  # 30 ms of silence at a time, with room for the prepared transcript to arrive
            coordinator.on_audio(mic, tone(0.03, 20))
            await asyncio.sleep(0.01)
            if "silence" in finished:
                break

    asyncio.run(go())
    assert FAST_END_MS <= finished["silence"] < 700, finished
    assert events.count("RUN_END") == 1


# ------------------------------------------------------------------ measuring
def test_the_miniserver_time_is_the_slowest_single_command():
    trace = SwitchTiming(transcript=0.0)
    trace.first_send, trace.writes, trace.acknowledgements = 0.1, 7, 7
    trace.last_ack = 3.3  # the last of seven commands, with model rounds in between
    trace.slowest_ack = 0.04
    assert trace.measurements()["ack_ms"] == pytest.approx(40)


def test_the_request_size_is_shown_in_the_log():
    from jarvis import voicelog

    entry = voicelog.build(source="Mikrofon", area="Wohnen", text="Frage", reply="Antwort.", actions=[], pause_ms=700,
                           stt_ms=40, to_audio_ms=900, answer_ms=700, voice={"tts": 100}, stats={
                               "gemini_calls": 1, "gemini_wait_ms": 600, "gemini_ok": True, "input_tokens": 12345})
    assert "Größte Anfrage an Gemini: 12.345 Tokens" in entry["notes"]
