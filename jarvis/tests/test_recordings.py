"""Sound of misheard sentences: off by default, bounded, really deleted, and never anything that was not for Jarvis."""

import asyncio
import io
import json
import time
import zipfile

import pytest

from jarvis import recordings as module
from jarvis.recordings import Recordings
from jarvis.voice.stt import Transcript

from .test_api import H, client, login  # noqa: F401
from .test_brain_flow import setup  # noqa: F401
from .test_room_mics import board, record_events, tone

SOUND = tone(1.0, 9000)


def hold(house, text="Licht an", done=True, area="a1"):
    return house.recordings.hold(source="Mikrofon", area_id=area, area="Wohnen", pcm=SOUND, heard=text, done=done)


def switch_on(house):
    house.settings.update({"voice.keep_recordings": True})


def files(house):
    folder = house.config.data_dir / "aufnahmen"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_nothing_is_held_until_it_is_switched_on(house):
    assert hold(house) is None and house.recordings.status()["recent"] == [] and files(house) == []
    switch_on(house)
    key = hold(house)
    assert house.recordings.status()["recent"] == [key] and files(house) == [], "understood sentences stay in memory"
    house.settings.update({"voice.keep_recordings": False})
    assert house.recordings.status()["recent"] == [] and not house.recordings.keep(key, "x"), "switching off forgets at once"


def test_kept_ones_survive_a_restart_and_deleting_leaves_nothing(house):
    switch_on(house)
    key = hold(house)
    assert house.recordings.keep(key, "Nicht verstanden") and files(house) == [f"{key}.json", f"{key}.wav"]
    assert (house.config.data_dir / "aufnahmen" / f"{key}.wav").stat().st_mode & 0o077 == 0
    assert house.recordings.expect(key, " Licht aus ")
    again = Recordings(house)
    assert [(i["heard"], i["expected"]) for i in again.list()] == [("Licht an", "Licht aus")]
    assert again.audio(key)[:4] == b"RIFF" and again.audio("../secret.salt") is None
    assert again.clear() == 1 and files(house) == []


def test_the_store_cannot_grow(house, monkeypatch):
    monkeypatch.setattr(module, "MAX_SAVED", 3)
    monkeypatch.setattr(module, "MAX_RECENT", 4)
    switch_on(house)
    for _ in range(6):
        house.recordings.keep(hold(house), "x")
    for _ in range(9):
        hold(house)
    assert len(house.recordings.list()) == 3 and len(files(house)) == 6 and len(house.recordings.status()["recent"]) == 4
    house.recordings.list()[0]["ts"] = time.time() - 31 * 86400
    house.recordings.prune()
    assert len(house.recordings.list()) == 2
    long = house.recordings.hold(source="", area_id="", area="", pcm=SOUND * 40, heard="")
    house.recordings.keep(long, "x")
    assert house.recordings.list()[0]["seconds"] == 15


@pytest.mark.parametrize("text, kept", [("Rückgängig", True), ("Nein, das war falsch", True), ("Mach das wieder rückgängig", True),
                                        ("Nein", False), ("Nein danke", False), ("Licht aus", False)])
def test_taking_back_keeps_the_sentence_before(house, text, kept):
    switch_on(house)
    hold(house)
    house.recordings.taken_back("a2", text)
    assert house.recordings.list() == [], "another room"
    house.recordings.taken_back("a1", text)
    assert bool(house.recordings.list()) is kept


def test_an_answer_that_switched_nothing_is_not_taken_back(house):
    switch_on(house)
    hold(house, "Wie spät ist es", done=False)
    house.recordings.taken_back("a1", "Rückgängig")
    assert house.recordings.list() == []


def speak(house, transcript, person=None, **settings):
    """One sentence after "Jarvis" through the real path of the board."""
    if settings:
        house.settings.update({key.replace("__", "."): value for key, value in settings.items()})
    area = house.areas.create("Wohnen")
    mic = board(house, area.id)
    record_events(house)
    coordinator = house.coordinator

    async def transcribe(audio, area_id=None):
        return audio, transcript

    async def who(pcm):
        return person

    async def say(*a, **k):
        return True

    async def handle_text(*a, **k):
        return "Sehr wohl.", ["Licht: an"]

    coordinator._transcribe, coordinator.who, coordinator.handle_text, house.speech.say = transcribe, who, handle_text, say

    async def go():
        await coordinator.on_start(mic, "conv", "jarvis")
        coordinator.on_audio(mic, tone(0.3, 30))
        coordinator.on_audio(mic, tone(0.8, 9000))
        coordinator.on_audio(mic, tone(1.0, 20))
        await asyncio.sleep(0.3)

    asyncio.run(go())
    return house.voicelog.list(10)


UNCLEAR = Transcript("", "de", 1.0, -3.0)
CLEAR = Transcript("Licht an", "de", 0.0, 0.0)


def test_a_sentence_he_did_not_understand_is_kept(house):
    switch_on(house)
    entry = next(e for e in speak(house, UNCLEAR) if e.get("recording"))
    assert [i["id"] for i in house.recordings.list()] == [entry["recording"]]


def test_an_understood_one_waits_in_memory_for_the_logs_page(house):
    switch_on(house)
    entry = next(e for e in speak(house, CLEAR) if e["kind"] == "turn")
    assert house.recordings.status()["recent"] == [entry["recording"]] and files(house) == []


@pytest.mark.parametrize("transcript", [UNCLEAR, CLEAR])
def test_a_stranger_is_not_recorded_when_only_known_voices_count(house, transcript):
    switch_on(house)
    speak(house, transcript, voice__known_speakers_only=True)
    assert house.recordings.status()["recent"] == [] and files(house) == []


def test_nothing_is_recorded_while_off(house):
    assert all(not e.get("recording") for e in speak(house, UNCLEAR))
    assert files(house) == []


def test_the_check_measures_without_switching(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    switch_on(house)
    keys = {}
    for meant in ("Licht an", "Mach das Licht an", "Licht aus"):
        keys[meant] = hold(house, area=area.id)
        house.recordings.keep(keys[meant], "x")
        house.recordings.expect(keys[meant], meant)
    unknown = hold(house, area=area.id)
    house.recordings.keep(unknown, "x")

    async def transcribe(audio, area_id=None):
        assert area_id == area.id and len(audio) == len(SOUND)
        return audio, Transcript("Jarvis, Licht an", "de", 0.0, 0.0)

    house.coordinator._transcribe = transcribe
    house.coordinator._active_at = float("-inf")

    async def go():
        assert house.recordings.start_check() and not house.recordings.start_check()
        while house.recordings.check["running"]:
            await asyncio.sleep(0.01)

    asyncio.run(go())
    right = {i["expected"]: i.get("right") for i in house.recordings.list()}
    assert right == {"Licht an": True, "Mach das Licht an": True, "Licht aus": False, "": None}
    assert house.recordings.check == {"running": False, "done": 3, "total": 3} and sent == []
    house.recordings.expect(keys["Licht aus"], "Licht an")
    assert "right" not in house.recordings._saved[keys["Licht aus"]], "a new sentence needs a new check"


def test_the_interface_needs_a_login_and_can_mark_play_export_and_delete(client, house):  # noqa: F811
    for path in ("", "/export.zip", "/0123456789abcdef/audio"):
        assert client.get(f"/api/recordings{path}").status_code == 401
    login(client)
    switch_on(house)
    key = hold(house)
    assert client.put(f"/api/recordings/{key}", json={"expected": "x"}).status_code == 403, "changes need the interface header"
    assert client.put(f"/api/recordings/{key}", json={"expected": "Licht aus"}, headers=H).json()["saved"][0]["expected"] == "Licht aus"
    assert client.put("/api/recordings/ffffffffffffffff", json={"expected": "x"}, headers=H).status_code == 404
    assert client.get(f"/api/recordings/{key}/audio").content[:4] == b"RIFF"
    with zipfile.ZipFile(io.BytesIO(client.get("/api/recordings/export.zip").content)) as archive:
        assert sorted(archive.namelist()) == sorted([f"{key}.wav", "aufnahmen.json"])
        assert json.loads(archive.read("aufnahmen.json"))[0]["expected"] == "Licht aus"
    assert client.delete(f"/api/recordings/{key}", headers=H).json()["saved"] == [] and files(house) == []
    assert client.post("/api/recordings/check", headers=H).status_code == 400
    assert client.delete("/api/recordings", headers=H).json() == {"removed": 0}


def test_the_tablet_keeps_what_was_for_jarvis_and_nothing_else(house):
    from .test_live import _Fake, _session, _tone

    switch_on(house)
    fake = _Fake(house, ["Wir fahren morgen in den Urlaub", "Jarvis", "", "Jarvis, mach das Licht an"])
    live, _ = _session(house)

    async def go():
        await live._segment(_tone(1.0, 8000))
        assert house.recordings.status()["recent"] == [] and house.recordings.list() == [], "talk in the room"
        await live._segment(_tone(1.0, 8000))
        await live._segment(_tone(1.0, 8000))
        assert [i["reason"] for i in house.recordings.list()] == ["Nicht verstanden"]
        await live._segment(_tone(1.0, 8000))

    async def played(audio, duration):
        return True

    live._wait_played = played
    asyncio.run(go())
    assert fake.handled and len(house.recordings.status()["recent"]) == 1 and len(house.recordings.list()) == 1
    assert house.voicelog.list(1)[0]["recording"] == house.recordings.status()["recent"][0]
