import asyncio

import pytest
from google.genai import types

from jarvis.brain.phrases import DEFAULT, fill
from jarvis.brain.tools import Turn
from jarvis.loxone.protocol import Reply
from jarvis.loxone.structure import parse
from jarvis.voice.arbitration import AreaSession

from .conftest import SAMPLE_STRUCTURE


class FakeModels:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    async def generate_content(self, model, contents, config):
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        step = self.script.pop(0)
        return step(contents) if callable(step) else step


class FakeClient:
    def __init__(self, script):
        self.models = FakeModels(script)
        self.aio = self


def call(name, **args):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name=name, args=args))]))]
    )


def text(value):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part.from_text(text=value)]))]
    )


@pytest.fixture
def setup(house):
    house.catalog.sync(parse(SAMPLE_STRUCTURE))
    dimmer = next(e for e in house.catalog.entries() if e.name == "Deckenlicht")
    gate = next(e for e in house.catalog.entries() if e.name == "Garagentor")
    house.catalog.update(dimmer.short_id, allowed=True)
    house.catalog.update(gate.short_id, allowed=True)
    area = house.areas.create("Wohnbereich")
    area = house.areas.update(area.id, main_light=dimmer.short_id, rooms=["Wohnzimmer"])
    sent = []

    async def command(uuid, cmd):
        sent.append((uuid, cmd))
        return Reply("ok", "1", 200)

    house.miniserver.command = command
    house.secrets.set("gemini.api_key", "test")
    return house, area, dimmer, gate, sent


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_talk_not_meant_for_jarvis_ends_the_conversation_quietly(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([text("[still]")])
    house.brain._genai = lambda: client
    session = AreaSession(area.id)
    session.history = ["earlier"]
    reply, done = run(house.coordinator.handle_text(session, area, "und dann hat sie gesagt, das geht nicht", "de", None, followup=True))
    assert (reply, done) == ("", [])
    assert session.history == ["earlier"], "nothing of it stays in the conversation"
    said = client.models.calls[0]["contents"][-1].parts[0].text
    assert said.startswith("[Nachfrage]") and "[Nachfrage]" in client.models.calls[0]["config"].system_instruction
    assert run(house.coordinator.handle_text(session, area, "Hm", "de", None, followup=True)) == ("", [])
    assert len(client.models.calls) == 1, "a stray word never reaches Gemini"


def test_a_real_follow_up_is_still_answered(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([text("Gern, Sir.[still]")])
    house.brain._genai = lambda: client
    session = AreaSession(area.id)
    reply, _ = run(house.coordinator.handle_text(session, area, "Und wie viel Grad hat es draußen?", "de", None, followup=True))
    assert reply == "Gern, Sir."
    reply, done = run(house.coordinator.handle_text(session, area, "Licht im Wohnzimmer aus", "de", None, followup=True))
    assert done and sent[-1][0] == dimmer.uuid, "instant commands work without the wake word"


def test_explanations_get_more_sentences_quick_questions_stay_short(setup):
    from jarvis.brain.gemini import wants_detail

    assert wants_detail("Erklär mir ausführlich, wie Quantenphysik funktioniert")
    assert wants_detail("Erzähl mir mehr darüber") and wants_detail("Kannst du das genauer erklären?")
    assert not wants_detail("Wie funktioniert Quantenphysik?") and not wants_detail("Mach das Licht an")

    house, area, dimmer, gate, sent = setup
    client = FakeClient([call("web_search", query="Quantenphysik"), text("Eine längere Erklärung.")])
    house.brain._genai = lambda: client
    session = AreaSession(area.id)
    reply, _ = run(house.coordinator.handle_text(session, area, "Erklär mir ausführlich, wie Quantenphysik funktioniert", "de", None))
    assert reply == "Eine längere Erklärung."
    first, search = client.models.calls
    assert first["contents"][-1].parts[0].text.startswith("[Ausführlich]")
    assert "etwa zehn" in search["config"].system_instruction
    assert search["config"].max_output_tokens == house.brain.reply_tokens(long=True) >= 2048

    client = FakeClient([call("web_search", query="Quantenphysik"), text("Kurz gesagt.")])
    house.brain._genai = lambda: client
    run(house.coordinator.handle_text(AreaSession(area.id), area, "Wie funktioniert Quantenphysik?", "de", None))
    first, search = client.models.calls
    assert "[Ausführlich]" not in first["contents"][-1].parts[0].text
    assert "höchstens sechs" in search["config"].system_instruction


def test_saying_hello_is_the_answer_itself(setup):
    from jarvis.brain.quick import parse

    assert parse("Sag Hallo zu Jakob") is None
    assert parse("Jarvis, sag Hallo zu Jakob") is None
    house, area, dimmer, gate, sent = setup
    area = house.areas.update(area.id, zone_uuid="z-wohn")
    spoken = []

    async def say(text, lang, areas, **kwargs):
        spoken.append(text)
        return True

    house.speech.say = say
    client = FakeClient([call("announce", text="Hallo Jakob.", areas=["Wohnbereich"], reply="Sehr wohl.")])
    house.brain._genai = lambda: client
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Sag Hallo zu Jakob", "de", None))
    assert reply == "Hallo Jakob."
    assert spoken == [], "the room already hears the answer, no second announcement"
    assert any(item.startswith("Durchsage") for item in done)


def test_free_sentence_switches_and_critical_waits_for_yes(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient(
        [
            call("control", actions=[{"device": dimmer.short_id, "action": "dim", "value": "40"}, {"device": gate.short_id, "action": "open"}]),
            text("Das Licht ist auf 40 Prozent. Soll ich das Garagentor öffnen?"),
        ]
    )
    house.brain._genai = lambda: client
    session = AreaSession(area.id)
    reply, done = run(house.coordinator.handle_text(session, area, "Bereite bitte alles für die Heimkehr mit dem Auto vor", "de", "test-person"))
    assert "Garagentor" in reply
    assert sent == [(dimmer.uuid, "40")]
    assert session.pending is not None and session.pending.kind == "control"
    system = client.models.calls[0]["config"].system_instruction
    assert dimmer.short_id in system and "Wohnbereich" in system
    assert gate.uuid not in system, "UUIDs never go to Gemini"

    reply, done = run(house.coordinator.handle_text(session, area, "Ja", "de", "test-person"))
    assert reply and done
    assert sent[-1] == (gate.uuid, "open")
    assert session.pending is None


def test_no_cancels_pending(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([call("control", actions=[{"device": gate.short_id, "action": "open"}]), text("Soll ich?")])
    house.brain._genai = lambda: client
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Garage auf", "de", "test-person"))
    reply, _ = run(house.coordinator.handle_text(session, area, "Nein", "de", "test-person"))
    assert reply == "Abgebrochen."
    assert sent == []


def test_unknown_device_is_refused(setup):
    house, area, dimmer, gate, sent = setup
    house.settings.update({"brain.quick": False})  # Exercise the Gemini tool path.
    replies = []

    def check(contents):
        replies.append(contents[-1].parts[0].function_response.response)
        return text("Das kann ich nicht.")

    client = FakeClient([call("control", actions=[{"device": "X99", "action": "on"}]), check])
    house.brain._genai = lambda: client
    run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach alles an", "de", None))
    assert sent == []
    assert "nicht freigegeben" in str(replies[0])


def test_search_answer_is_spoken_directly(setup):
    house, area, *_ = setup
    client = FakeClient([call("web_search", query="Wetter Berlin morgen"), text("Morgen wird es sonnig bei 12 Grad.")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Wie wird das Wetter morgen?", "de", None))
    assert reply == "Morgen wird es sonnig bei 12 Grad."
    search_config = client.models.calls[1]["config"]
    assert any(t.google_search is not None for t in search_config.tools)
    assert all(t.google_search is None for t in client.models.calls[0]["config"].tools), "house commands go without search"


def test_offline_light_uses_main_light(setup):
    house, area, dimmer, gate, sent = setup
    house.secrets.delete("gemini.api_key")
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Kannst du hier mal das Licht an machen", "de", None))
    assert "Ich schalte das Deckenlicht ein" in reply and "Sir" in reply
    assert sent == [(dimmer.uuid, "on")]
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Wer hat gestern gewonnen?", "de", None))
    assert "Licht und Rollos" in reply


def test_quiet_local_light_is_still_confirmed_for_remote_listeners(setup):
    house, area, dimmer, _gate, sent = setup
    house.settings.update({"brain.quiet_lights": True})
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht an", "de", None))
    assert done and not reply and sent == [(dimmer.uuid, "on")]
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht aus", "de", None, origin="live"))
    assert done and reply and sent[-1] == (dimmer.uuid, "off")


def test_play_query_starts_spotify_playlist(setup):
    house, *_ = setup
    structure = parse(SAMPLE_STRUCTURE)
    zone = structure.controls["10000000-0000-0008-ffff000000000001"]
    calls = []

    class Audio:
        def ready_for(self, player, host=None):
            return True

        async def favorites(self, player, host=None):
            return []

        async def services(self, player, host=None):
            calls.append(("services", player))
            return [{"service": "spotify", "user": "luca", "name": "Spotify"}]

        async def search_service(self, player, service, user, query, *, kind="playlist", limit=8, host=None):
            calls.append(("search", player, service, user, query, kind))
            return [{"name": "Jazz Classics", "path": "spotify:playlist:abc", "playlist": True, "user": ""}]

        async def play_service(self, player, service, user, path, host=None):
            calls.append(("play", player, service, user, path))

    house.audioserver = Audio()
    title = run(house.play_query(zone, "Jazz"))
    assert title == "Jazz Classics"
    assert calls == [
        ("services", 3),
        ("search", 3, "spotify", "luca", "Jazz", "playlist"),
        ("play", 3, "spotify", "luca", "spotify:playlist:abc"),
    ]


def test_jazz_search_starts_in_the_named_area(setup):
    house, area, *_ = setup
    structure = parse(SAMPLE_STRUCTURE)
    house.miniserver.structure = structure
    zone_uuid = "10000000-0000-0008-ffff000000000001"
    area = house.areas.update(area.id, zone_uuid=zone_uuid)
    played = {}

    async def play_query(zone, query):
        played["zone"] = zone.uuid
        played["query"] = query
        return "Jazz Classics"

    house.play_query = play_query
    turn = Turn(area=area, lang="de", text="spiel etwas Jazz im Wohnzimmer")
    result = run(house.brain.runner._tool_music({"action": "search", "value": "Jazz", "areas": ["Wohnbereich"]}, turn))
    assert played == {"zone": zone_uuid, "query": "Jazz"}
    assert result["results"] == [{"area": "Wohnbereich", "ok": True, "title": "Jazz Classics"}]
    assert turn.done == ["Musik Jazz Classics Wohnbereich"]


def test_thinking_fits_each_model_generation(setup):
    house, *_ = setup
    assert house.brain._thinking().thinking_level.name == "MINIMAL"
    # Gemini 2.5 Flash thinks without limit unless told otherwise, and that thinking eats the spoken budget.
    house.settings.update({"gemini.model": "gemini-2.5-flash"})
    assert house.brain._thinking().thinking_budget == 0
    assert house.brain.reply_tokens() == 500
    house.settings.update({"gemini.model": "gemini-2.5-pro"})
    assert house.brain._thinking().thinking_budget == 512
    assert house.brain.reply_tokens() == 500 + 612
    house.settings.update({"brain.thinking": "minimal"})
    assert house.brain._thinking().thinking_budget == 128, "Pro cannot switch thinking off"
    house.settings.update({"gemini.model": "gemini-2.0-flash"})
    assert house.brain._thinking() is None


def test_flash_keeps_voice_turns_on_minimal_thinking(setup):
    house, *_ = setup
    house.settings.update({"brain.thinking": "low", "gemini.model": "gemini-3.8-flash"})
    assert house.brain._thinking().thinking_level.name == "MINIMAL"
    house.settings.update({"brain.thinking": "high"})
    assert house.brain._thinking().thinking_level.name == "HIGH"


def test_gate_asks_locally_and_waits_for_yes(setup):
    house, area, dimmer, gate, sent = setup
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    session = AreaSession(area.id)
    reply, _ = run(house.coordinator.handle_text(session, area, "Mach das Garagentor auf", "de", "test-person"))
    assert sent == []
    assert session.pending is not None
    assert "Garagentor" in reply and "öffnen" in reply
    reply, _ = run(house.coordinator.handle_text(session, area, "Ja", "de", "test-person"))
    assert sent == [(gate.uuid, "open")]
    assert "Sir" in reply or reply


def test_a_state_question_is_read_locally(setup):
    house, area, *_ = setup
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    house.miniserver.structure = house.catalog.structure
    house.miniserver.values["s-0003"] = 0  # Only a reported zero means "off".
    replies = []
    for _ in range(12):
        reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Ist das Licht an?", "de", None))
        assert "Deckenlicht" in reply and "aus" in reply.lower()
        replies.append(reply)
    assert len(set(replies)) >= 4


def test_plain_light_command_switches_without_gemini(setup):
    house, area, dimmer, gate, sent = setup
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    session = AreaSession(area.id)
    reply, done = run(house.coordinator.handle_text(session, area, "Schalte das Licht im Wohnzimmer an.", "de", None))
    assert "Wohnzimmer" in reply and "Sir" in reply
    assert sent == [(dimmer.uuid, "on")]
    assert done and len(session.history) == 2
    house.settings.update({"house.default_anrede": ""})
    reply, _ = run(house.coordinator.handle_text(session, area, "Licht aus", "de", None))
    assert "Ich schalte das Deckenlicht aus" in reply and "Sir" not in reply
    assert sent[-1] == (dimmer.uuid, "off")


def test_unknown_room_stays_local(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([text("Ein Dachboden ist nicht eingerichtet.")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach das Licht im Dachboden an", "de", None))
    assert "dachboden" in reply.casefold() and not client.models.calls
    assert sent == []


def test_successful_action_needs_one_gemini_round(setup):
    house, area, dimmer, gate, sent = setup
    house.settings.update({"brain.quick": False})  # Exercise the Gemini tool path.
    client = FakeClient([call("control", actions=[{"device": dimmer.short_id, "action": "dim", "value": "30"}], reply="Gedimmt auf 30 Prozent.")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Dimm das Deckenlicht auf 30 Prozent", "de", None))
    assert "Ich dimme das Deckenlicht auf 30 Prozent" in reply, "Jarvis words the confirmation from what was sent"
    assert len(client.models.calls) == 1
    assert sent and sent[0][0] == dimmer.uuid


def test_failed_action_still_gets_a_second_round(setup):
    house, area, dimmer, gate, sent = setup
    house.settings.update({"brain.quick": False})  # Exercise the Gemini tool path.
    client = FakeClient(
        [
            call("control", actions=[{"device": "L99", "action": "on"}], reply="Erledigt."),
            text("Dieses Gerät kenne ich nicht."),
        ]
    )
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach L99 an", "de", None))
    assert reply == "Dieses Gerät kenne ich nicht."
    assert len(client.models.calls) == 2


def test_quick_parser_takes_only_plain_sentences():
    from jarvis.brain.quick import parse

    assert parse("Jarvis, schalte das Licht im Esszimmer an").room == "esszimmer"
    assert parse("Mach in der Küche das Licht aus").prep == "in der"
    assert parse("Licht an").room is None
    assert parse("turn on the lights in the kitchen").action == "on"
    assert parse("Mach das Licht im Esszimmer an und die Rollos runter") is None
    assert parse("Dimm das Licht im Esszimmer auf 30 Prozent").value == 30
    assert parse("Fahr die Rollos im Wohnzimmer runter").action == "down"
    assert parse("Rollos hoch").room is None
    assert parse("Wie spät ist es?").kind == "time"
    assert parse("Mach das Licht im Esszimmer gemütlich") is None
    assert parse("Dimm das Licht auf 300 Prozent") is None


ZONES = {
    "rooms": {"r-ess": {"name": "Esszimmer"}, "r-bad": {"name": "Bad OG"}},
    "mediaServer": {"as": {"type": 2, "host": "192.168.1.40"}},
    "controls": {
        "z-ess": {"name": "Esszimmer", "type": "AudioZoneV2", "uuidAction": "z-ess", "room": "r-ess", "details": {"playerid": 4, "server": "as"}},
        "z-bad": {"name": "Lautsprecher Bad", "type": "AudioZoneV2", "uuidAction": "z-bad", "room": "r-bad", "details": {"playerid": 5, "server": "as"}},
    },
}


def test_loxone_audio_zone_plays_without_a_bereich(setup):
    house, area, dimmer, gate, sent = setup
    house.miniserver.structure = parse(ZONES)
    turn = Turn(area=area, lang="de", text="mach das Radio im Esszimmer an")
    result = run(house.brain.runner._tool_music({"action": "play", "areas": ["Esszimmer"]}, turn))
    assert result["results"] == [{"area": "Esszimmer", "ok": True}]
    assert sent[-1] == ("z-ess", "play")
    run(house.brain.runner._tool_music({"action": "pause", "areas": ["im Bad OG"]}, turn))
    assert sent[-1] == ("z-bad", "pause"), "the room name finds the zone too"
    failed = run(house.brain.runner.run("music", {"action": "play", "areas": ["Dachboden"]}, turn))
    assert "Esszimmer" in failed["error"] and "Lautsprecher Bad" in failed["error"]
    targets = house.brain.runner._target_areas(["alle"], turn)
    assert {t.zone_uuid for t in targets} == {"z-ess", "z-bad"}


def test_bereich_with_zone_wins_and_gemini_sees_all_zones(setup):
    house, area, dimmer, gate, sent = setup
    house.miniserver.structure = parse(ZONES)
    dining = house.areas.create("Essbereich")
    dining = house.areas.update(dining.id, zone_uuid="z-ess")
    targets = house.brain.runner._target_areas(["Esszimmer", "Essbereich"], Turn(area=area, lang="de", text=""))
    assert [t.id for t in targets] == [dining.id], "same zone only once, as the Bereich"
    system = house.brain.system_for(Turn(area=area, lang="de", text=""), False)
    assert "AUDIO-ZONEN IN LOXONE" in system and "Esszimmer" in system and "Lautsprecher Bad (Raum Bad OG)" in system


def test_plain_persona_and_default_anrede(setup):
    house, area, *_ = setup
    system = house.brain.system_for(Turn(area=area, lang="de", text=""), False)
    assert "wie Gemini in einem normalen Chat" in system and "Keine Ironie" in system and "Understatement" not in system
    assert 'Sprich die Person mit "Sir" an' in system
    house.settings.update({"house.default_anrede": ""})
    assert "keine Anrede wie Sir" in house.brain.system_for(Turn(area=area, lang="de", text=""), False)


def test_old_default_persona_follows_the_new_one(house):
    from jarvis.settings import DEFAULT_PERSONA, LEGACY_PERSONAS, Settings

    house.settings.update({"gemini.system_prompt": LEGACY_PERSONAS[0]})
    assert "trockenem, feinem Humor" in LEGACY_PERSONAS[0]
    assert Settings(house.db).get("gemini.system_prompt") == DEFAULT_PERSONA
    house.settings.update({"gemini.system_prompt": "Eigener Text."})
    assert Settings(house.db).get("gemini.system_prompt") == "Eigener Text.", "own prompts stay untouched"


def test_blinds_dimming_and_time_without_gemini(setup):
    house, area, dimmer, gate, sent = setup
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    shade = next(e for e in house.catalog.entries() if e.name == "Rollo Terrasse")
    house.catalog.update(shade.short_id, allowed=True)
    house.settings.update({"house.default_anrede": ""})
    session = AreaSession(area.id)
    reply, _ = run(house.coordinator.handle_text(session, area, "Fahr die Rollos im Wohnzimmer runter", "de", None))
    assert "Das Rollo Terrasse im Wohnzimmer fährt herunter" in reply
    assert "(" not in reply, "a spoken receipt has no brackets"
    assert sent[-1][0] == shade.uuid
    reply, _ = run(house.coordinator.handle_text(session, area, "Dimm das Licht im Wohnzimmer auf 30 Prozent", "de", None))
    assert "30 Prozent" in reply and "Wohnzimmer" in reply
    assert sent[-1][0] == dimmer.uuid
    reply, _ = run(house.coordinator.handle_text(session, area, "Wie spät ist es?", "de", None))
    assert "Uhr" in reply


def test_a_slow_search_says_that_it_is_looking(house):
    from jarvis.areas import Area
    from jarvis.brain.tools import Turn

    held = []

    async def hold():
        held.append("hold")

    async def generate(contents, config):
        await asyncio.sleep(1.05)
        return text("Morgen wird es sonnig.")

    house.brain.generate = generate
    turn = Turn(area=Area("a", "Wohnen", None, None, []), lang="de", text="Wetter morgen", hold=hold)
    answer = run(house.brain.search("Wetter morgen", turn))
    assert held == ["hold"]
    assert "sonnig" in answer


def test_a_fast_search_stays_quiet(house):
    from jarvis.areas import Area
    from jarvis.brain.tools import Turn

    held = []

    async def generate(contents, config):
        return text("Es ist zwölf Grad.")

    house.brain.generate = generate
    turn = Turn(area=Area("a", "Wohnen", None, None, []), lang="de", text="Temperatur", hold=lambda: held.append("hold"))
    answer = run(house.brain.search("Temperatur", turn))
    assert held == []
    assert "zwölf" in answer


def test_old_lead_silence_follows_the_new_default(house):
    from jarvis.settings import Settings

    house.settings.update({"announce.silence_ms": 600})
    assert Settings(house.db).get("announce.silence_ms") == 300
    house.settings.update({"announce.silence_ms": 800})
    assert Settings(house.db).get("announce.silence_ms") == 800
    for old in (550, 400):
        house.settings.update({"voice.end_silence_ms": old})
        assert Settings(house.db).get("voice.end_silence_ms") == 700
    house.settings.update({"voice.end_silence_ms": 900})
    assert Settings(house.db).get("voice.end_silence_ms") == 900


def test_earlier_recognition_defaults_move_to_kroko_once(house):
    from jarvis.db import dumps
    from jarvis.settings import Settings

    def stored(model, upgraded):
        house.db.execute("DELETE FROM settings WHERE key IN ('stt.model', 'stt.upgraded')")
        house.db.execute("INSERT INTO settings(key, value) VALUES(?, ?)", ("stt.model", dumps(model)))
        if upgraded is not None:
            house.db.execute("INSERT INTO settings(key, value) VALUES(?, ?)", ("stt.upgraded", dumps(upgraded)))
        return Settings(house.db).get("stt.model")

    assert stored("small", None) == "kroko", "the old default"
    assert stored("german", True) == "kroko", "the slow German Whisper is gone"
    assert stored("small", True) == "small", "small chosen after the first upgrade stays"
    assert stored("base", None) == "base"
    upgraded = Settings(house.db)
    upgraded.update({"stt.model": "small"})
    assert Settings(house.db).get("stt.model") == "small", "a choice after this upgrade stays"


def test_direct_action_with_silent_model_reply_is_acknowledged_once(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([call("control", actions=[{"device": dimmer.short_id, "action": "on"}], reply="[still]")])
    house.brain._genai = lambda: client
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Beleuchte bitte meinen Arbeitsplatz", "de", None))
    assert done and reply and "[still]" not in reply
    assert len(sent) == 1


def test_direct_question_retries_unwanted_silence_without_tools(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([text("[still]"), text("Zu Ihren Diensten.")])
    house.brain._genai = lambda: client
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Was ist ein Quasar?", "de", None))
    assert reply == "Zu Ihren Diensten." and not done and not sent
    assert len(client.models.calls) == 2
    assert not client.models.calls[-1]["config"].tools


def test_revoked_pending_action_cannot_send(setup):
    house, area, _, gate, sent = setup
    session = AreaSession(area.id)
    def ask(text):
        return run(house.coordinator.handle_text(session, area, text, "de", "test-person"))
    assert not ask("Mach das Garagentor auf")[1] and session.pending
    house.catalog.update(gate.short_id, allowed=False)
    assert not ask("Ja")[1] and not sent


def test_local_clarification_uses_only_the_selected_light(setup):
    house, area, _, _, sent = setup
    from copy import deepcopy
    data = deepcopy(SAMPLE_STRUCTURE)
    room = data["controls"]["lc-wohn"]
    for index, name in enumerate(("Stehlampe", "Leselampe")):
        room["subControls"][f"test{index}"] = {
            "type": "Dimmer", "name": name, "uuidAction": f"test{index}", "states": {"position": f"s-test{index}"}
        }
    house.catalog.sync(parse(data))
    for entry in house.catalog.entries():
        house.catalog.update(entry.short_id, allowed=entry.name in {"Stehlampe", "Leselampe"})
    area = house.areas.update(area.id, main_light=None)
    session = AreaSession(area.id)
    def ask(text):
        return run(house.coordinator.handle_text(session, area, text, "de", None))
    reply, _ = ask("Licht an")
    assert "Stehlampe" in reply and "Leselampe" in reply and not sent
    assert not ask("Ja")[1] and not sent
    assert ask("Die Leselampe")[1] and sent == [("test1", "on")]


def test_speculative_target_does_not_switch_and_cannot_outlive_revocation(setup):
    house, area, dimmer, _, sent = setup
    text = "Licht im Wohnzimmer an"
    house.coordinator.prepare(text, area)
    assert not sent
    house.catalog.update(dimmer.short_id, allowed=False)
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, text, "de", None))
    assert not sent and not done and "freigegeben" in reply


def test_spoken_light_examples_route_to_the_right_circuits(setup):
    house, area, main, _, sent = setup
    from copy import deepcopy
    data = deepcopy(SAMPLE_STRUCTURE)
    data["controls"]["bedside"] = {"name": "Nachttisch", "type": "Switch", "uuidAction": "bedside",
                                   "room": "r-schlaf", "cat": "c-licht", "states": {"active": "s-bedside"}}
    house.catalog.sync(parse(data))
    bedside = next(e for e in house.catalog.entries() if e.uuid == "bedside")
    house.catalog.update(bedside.short_id, allowed=True)
    client = FakeClient([])
    house.brain._genai = lambda: client
    indirect = next(e for e in house.catalog.entries() if e.name == "Indirekte Beleuchtung TV")
    controller = next(e for e in house.catalog.entries() if e.type == "LightControllerV2")
    for e in [controller, indirect]:
        house.catalog.update(e.short_id, allowed=True)
    for words, expected in [
        ("Licht im Wohnzimmer aus.", controller),
        ("Mach das Licht im Wohnzimmer aus.", controller),
        ("Indirekte Beleuchtung im Wohnzimmer aus.", indirect),
        ("Hauptlicht im Wohnzimmer aus.", main),
        ("Schalte bitte das Hauptlicht im Wohnzimmer aus.", main),
        ("Würdest du bitte das Licht im Wohnzimmer abschalten.", controller),
        ("Wir gehen. Bitte mach alle Lichter aus.", controller),
    ]:
        sent.clear()
        reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Jarvis, " + words, "de", None, origin="live"))
        targets = [expected.uuid, bedside.uuid] if words.startswith("Wir gehen") else [expected.uuid]
        assert reply and sorted(uuid for uuid, _ in sent) == sorted(targets), words
    assert not client.models.calls


def test_switch_wording_combinations():
    from itertools import product
    from jarvis.brain.quick import parse as parse_command
    for start, device, place, end in product(
        ["", "Kannst du ", "Könntest du bitte ", "Würdest du bitte "],
        ["das Licht", "die indirekte Beleuchtung", "das Hauptlicht"],
        ["im Wohnzimmer", "im Bad", "in der Küche"],
        ["abschalten", "ausschalten", "ausmachen", "einschalten", "anmachen"],
    ):
        command = parse_command(f"Jarvis, {start}{device} {place} {end}?")
        assert command and command.room == place.split()[-1].lower()
        assert command.action == ("on" if end in ("einschalten", "anmachen") else "off")
    assert parse_command("Wir gehen.") is None
    assert parse_command("Wir gehen. Bitte nicht alle Lichter ausmachen.") is None
    assert parse_command("Alle Lichter aus").scope == "all"


def test_flexible_switch_orders_dispatch_the_expected_command(setup):
    from itertools import product

    house, area, main, _, sent = setup
    controller = next(e for e in house.catalog.entries() if e.type == "LightControllerV2")
    indirect = next(e for e in house.catalog.entries() if e.name == "Indirekte Beleuchtung TV")
    for entry in (controller, indirect):
        house.catalog.update(entry.short_id, allowed=True)
    house.brain._genai = lambda: pytest.fail("A local switch must not call Gemini")
    targets = {"das Hauptlicht": main, "die indirekte Beleuchtung": indirect, "das Licht": controller}

    async def check():
        for verb, filler, target, state, layout in product(
            ("Knips", "Mach", "Schalte", "Dreh"), ("", "bitte", "mal bitte"), targets, ("an", "aus"),
            ("{verb} {filler} {target} im Wohnzimmer {state}", "{verb} {filler} im Wohnzimmer {target} {state}",
             "{verb} {filler} {target} {state} im Wohnzimmer"),
        ):
            sentence = layout.format(verb=verb, filler=filler, target=target, state=state)
            sent.clear()
            await house.coordinator.handle_text(AreaSession(area.id), area, sentence, "de", None)
            entry = targets[target]
            action = "on" if state == "an" else "off"
            assert sent == house.catalog.commands(entry, action, None, None, house.miniserver.state), sentence

        for sentence in ("Im Wohnzimmer bitte das Hauptlicht ausschalten", "Das Hauptlicht im Wohnzimmer kann aus",
                         "Wärst du so nett und würdest das Hauptlicht im Wohnzimmer ausschalten?"):
            sent.clear()
            await house.coordinator.handle_text(AreaSession(area.id), area, sentence, "de", None)
            assert sent == [(main.uuid, "off")], sentence
        sent.clear()
        await house.coordinator.handle_text(AreaSession(area.id), area,
            "Schalte das Hauptlicht aus und die indirekte Beleuchtung an", "de", None)
        assert sent == [(main.uuid, "off"), (indirect.uuid, "on")]
        for sentence in ("Mach das Licht im Wohnzimmer nicht aus", "Mach alle Lichter außer dem Kronleuchter aus",
                         "Mach das Hauptlicht an und das Hauptlicht aus",
                         "Mach das Hauptlicht an und das Licht im nirgendwo aus", "Mach morgen das Hauptlicht aus",
                         "Mach das Hauptlicht oder die indirekte Beleuchtung an"):
            sent.clear()
            reply, done = await house.coordinator.handle_text(AreaSession(area.id), area, sentence, "de", None)
            assert reply and not sent and not done, sentence
    asyncio.run(check())


def test_group_exception_only_switches_independent_included_lights(setup):
    house, area, main, _, sent = setup
    side = next(e for e in house.catalog.entries() if e.name == "Indirekte Beleuchtung TV")
    house.catalog.update(side.short_id, allowed=True)
    house.brain._genai = lambda: pytest.fail("A scoped exception must remain local")
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Mach alle Lichter außer dem Hauptlicht aus", "de", None))
    assert sent == [(side.uuid, "off")]
    sent.clear()
    run(house.coordinator.handle_text(session, area, "Mach alle Lichter außer der unbekannten Lampe aus", "de", None))
    assert not sent
