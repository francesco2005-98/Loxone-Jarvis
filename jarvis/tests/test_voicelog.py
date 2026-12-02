"""The Logs page: where the time of one sentence went, kept small."""

import time

from jarvis import voicelog
from jarvis.voice.arbitration import AreaSession
from jarvis.voice.timing import turn_stats

from .test_api import H, client, login  # noqa: F401
from .test_brain_flow import FakeClient, call, run, setup, text  # noqa: F401


def entry(**changes):
    values = dict(source="Mikrofon", area="Wohnbereich", text="Licht an", reply="Sehr wohl, Sir.", actions=["Deckenlicht: on"],
                  pause_ms=700, stt_ms=110, to_audio_ms=420, answer_ms=180, voice={"tts": 4, "upload": 30, "server": 210}, stats={})
    values.update(changes)
    return voicelog.build(**values)


def test_a_local_command_shows_where_the_time_went():
    log = entry()
    assert log["path"] == "local" and log["kind"] == "turn"
    assert log["steps"] == {"pause": 700, "stt": 110, "local": 176, "tts": 4, "upload": 30, "server": 210}
    assert log["total_ms"] == 1230 and log["slowest"] == "pause"


def test_gemini_time_counts_only_until_the_first_word():
    stats = {"gemini_calls": 2, "gemini_wait_ms": 5700, "search": True, "gemini_ok": True, "model": "gemini-3.8-flash", "thinking": "minimal"}
    log = entry(text="Wie wird das Wetter?", to_audio_ms=6900, voice={"tts": 610, "upload": 90, "server": 240}, stats=stats)
    assert log["path"] == "search" and log["slowest"] == "gemini" and log["steps"]["gemini"] == 5700
    assert log["steps"]["local"] == 6900 - 5700 - 940
    assert any("Websuche" in note for note in log["notes"]) and any("2 Anfragen" in note for note in log["notes"])
    assert any("nicht im Zwischenspeicher" in note for note in log["notes"])
    # A wait that cannot fit into the measured time never produces a negative remainder.
    squeezed = entry(to_audio_ms=1000, stats={"gemini_calls": 1, "gemini_wait_ms": 9000, "gemini_ok": True})
    assert squeezed["steps"]["gemini"] == 756 and "local" not in squeezed["steps"]
    failed = entry(stats={"gemini_calls": 1, "gemini_wait_ms": 300, "gemini_error": "TimeoutError"})
    assert failed["path"] == "offline" and any("Gemini-Fehler" in note for note in failed["notes"])


def test_an_answer_without_sound_is_still_measured():
    log = entry(reply="", to_audio_ms=None, answer_ms=90, voice=None)
    assert log["steps"] == {"pause": 700, "stt": 110, "local": 90}
    assert len(entry(text="x" * 900, reply="y" * 900)["text"]) == 200


def test_the_log_cannot_grow(house, monkeypatch):
    monkeypatch.setattr(voicelog, "MAX_TURNS", 20)
    monkeypatch.setattr(voicelog, "MAX_DROPS", 5)
    log = house.voicelog
    for i in range(60):
        item = entry(text=f"Satz {i}")
        item["ts"] = time.time() - 60 + i
        log.add(item)
        log.add(voicelog.dropped(source="Mikrofon", area="Wohnbereich", reason="Kein Satz", pause_ms=700))
    assert len(log.list(1000, "turn")) == 20 and len(log.list(1000, "drop")) == 5, "rejected wake-ups never push sentences out"
    assert log.list(1, "turn")[0]["text"] == "Satz 59", "the newest stay"
    summary = log.summary()
    assert summary["count"] == 20 and summary["rows"] == 25 and summary["median_ms"] == 1230
    old = entry(text="alt")
    old["ts"] = time.time() - 10 * 86400
    log.add(old)
    house.events.prune(3)
    assert all(item["text"] != "alt" for item in log.list(1000))
    assert log.clear() == 24 and log.list() == [], "the old line took a place and was then removed by the retention"


def test_gemini_calls_of_a_sentence_are_counted(setup):
    house, area, dimmer, gate, sent = setup
    client = FakeClient([call("web_search", query="Wetter"), text("Morgen wird es sonnig.")])
    house.brain._genai = lambda: client
    stats = {}
    token = turn_stats.set(stats)
    try:
        run(house.coordinator.handle_text(AreaSession(area.id), area, "Wie wird das Wetter morgen?", "de", None))
    finally:
        turn_stats.reset(token)
    assert stats["gemini_calls"] == 2 and stats["search"] is True and stats["gemini_ok"] is True
    assert stats["gemini_wait_ms"] >= 0 and stats["model"] == house.brain.model
    stats = {}
    token = turn_stats.set(stats)
    try:
        house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
        run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht an", "de", None))
    finally:
        turn_stats.reset(token)
    assert "gemini_calls" not in stats, "a local command costs nothing at Gemini"


def test_logs_are_served_to_the_interface_only_after_login(client, house):  # noqa: F811
    assert client.get("/api/logs").status_code == 401
    login(client)
    house.voicelog.add(entry())
    house.voicelog.add(voicelog.dropped(source="Mikrofon", area="Wohnbereich", reason="Kein Satz", pause_ms=700, stt_ms=90))
    data = client.get("/api/logs").json()
    assert [item["kind"] for item in data["entries"]] == ["drop", "turn"] or len(data["entries"]) == 2
    assert data["summary"]["count"] == 1 and data["summary"]["max_rows"] == voicelog.MAX_TURNS + voicelog.MAX_DROPS
    assert {step["key"] for step in data["summary"]["steps"]} >= {"pause", "stt", "gemini", "local", "tts", "server"}
    assert client.delete("/api/logs").status_code == 403, "deleting needs the interface header"
    assert client.delete("/api/logs", headers=H).json() == {"removed": 2}
    assert client.get("/api/logs").json()["entries"] == []


def test_a_broken_log_never_costs_the_sentence(house):
    house.db.execute("DROP TABLE voice_log")
    house.voicelog.add(entry())  # must not raise


def test_every_wake_that_leads_to_nothing_is_explained(house):
    import asyncio

    from jarvis.voice.stt import Transcript

    from .test_room_mics import board, record_events, tone

    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    lost = board(house, None, "m2")
    record_events(house)
    coordinator = house.coordinator
    reasons = lambda: [item["notes"][0] for item in house.voicelog.list(50, "drop")]  # noqa: E731

    async def go():
        assert await coordinator.on_start(lost, "conv", "jarvis") is None
        assert await coordinator.on_start(mic, "conv", "alexa") is None
        # Wake word, then silence: the board streams, but nobody speaks.
        assert await coordinator.on_start(mic, "conv", "jarvis") == 0
        coordinator.on_audio(mic, tone(0.5, 20))
        await coordinator.on_stop(mic, False)
        # A recognition that hangs is given up instead of waiting forever.
        async def stuck(audio, area_id=None):
            await asyncio.sleep(5)
            return audio, Transcript("Licht an", "de", 0.0, 0.0)

        async def say(*a, **k):
            return True

        coordinator._transcribe = stuck
        house.speech.say = say
        assert await coordinator.on_start(mic, "conv", "jarvis") == 0
        coordinator.on_audio(mic, tone(0.2, 30))
        coordinator.on_audio(mic, tone(0.6, 9000))
        coordinator.on_audio(mic, tone(1.0, 20))
        await asyncio.sleep(0.4)

    import jarvis.voice.coordinator as module

    old, module.STT_TIMEOUT = module.STT_TIMEOUT, 0.2
    try:
        asyncio.run(go())
    finally:
        module.STT_TIMEOUT = old
    found = reasons()
    assert any("keinem Bereich zugeordnet" in r for r in found)
    assert any("unbekanntes Weckwort" in r for r in found)
    assert any("keine Sprache erkannt" in r for r in found)
    assert any("Spracherkennung" in r and "nicht geantwortet" in r for r in found)
    silence = next(item for item in house.voicelog.list(50, "drop") if "keine Sprache" in item["notes"][0])
    assert "Ton vom Board empfangen" in silence["notes"][1]


def test_a_follow_up_still_works_after_saying_jarvis_again(setup):
    house, area, dimmer, gate, sent = setup
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    session = AreaSession(area.id)
    session.woke()
    run(house.coordinator.handle_text(session, area, "Licht an", "de", None))
    session.wait_for_name(60)  # The answer is over; the next sentence starts with "Jarvis" again.
    session.woke()
    reply, done = run(house.coordinator.handle_text(session, area, "Mach es wieder aus", "de", None))
    assert done and sent == [(dimmer.uuid, "on"), (dimmer.uuid, "off")]


def test_the_cache_warm_up_steps_aside_for_a_spoken_sentence(house, monkeypatch):
    import asyncio

    import jarvis.house as module

    synthesized, naps = [], []

    async def synthesize(line, lang):
        synthesized.append(line)
        return b""

    async def sleep(seconds):
        naps.append(seconds)
        house.coordinator._active_at = float("-inf")  # The conversation is over after the first wait.

    house.piper.synthesize = synthesize
    monkeypatch.setattr(asyncio, "sleep", sleep)
    import time

    house.coordinator._active_at = time.monotonic()  # Someone just spoke.
    asyncio.new_event_loop().run_until_complete(house._warm_line("Sehr wohl, Sir."))
    assert naps[0] == 1.0 and synthesized == ["Sehr wohl, Sir."], "it waits first and renders afterwards"
    assert module.WARMUP_QUIET_S >= 10
